"""ZeroGPT, the site's own report.

The deliverable is the page ZeroGPT produces for this text, captured as a PDF,
with its own branding and its own wording. The JSON endpoint's number is only a
cross-check on our summary sheet, never the thing he is handed.

zerogpt.com caps a single check at about 15,000 characters, so longer text is
submitted in consecutive parts and each part's result page is captured.
"""
from __future__ import annotations

import base64
import os
import pathlib
import re
import time

from ..chunk import by_chars

SITE = "https://www.zerogpt.com/"
MAX_CHARS = 12000
PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
RESULT_SIGNALS = (
    "your text is",
    "ai gpt",
    "fake",
    "detected language",
)


class ZeroGPTError(RuntimeError):
    pass


class ZeroGPTSite:
    def __init__(self, headless: bool | None = None, log=print):
        if headless is None:
            headless = os.environ.get("PAPERCHECK_HEADLESS", "0") == "1"
        self.headless = headless
        self.log = log
        self._pw = None
        self._ctx = None

    def __enter__(self):
        from playwright.sync_api import sync_playwright

        self._pw = sync_playwright().start()
        args = ["--disable-blink-features=AutomationControlled", "--no-sandbox"]
        try:
            browser = self._pw.chromium.launch(headless=self.headless, args=args)
        except Exception as exc:
            # A headless-only box (server, container) has no display. ZeroGPT needs
            # no visible window, so retry headless before giving up.
            if "XServer" in str(exc) or "Missing X server" in str(exc):
                self.log("no display available, retrying ZeroGPT headless")
                try:
                    browser = self._pw.chromium.launch(headless=True, args=args)
                except Exception as exc2:
                    self.__exit__(None, None, None)
                    raise ZeroGPTError(
                        f"the browser could not start: {type(exc2).__name__}: {exc2}"
                    ) from exc2
            else:
                self.__exit__(None, None, None)
                raise ZeroGPTError(f"the browser could not start: {type(exc).__name__}: {exc}") from exc
        self._ctx = browser.new_context(viewport={"width": 1440, "height": 1000}, locale="en-US")
        self._ctx.set_default_timeout(45_000)
        return self

    def __exit__(self, *exc):
        try:
            if self._ctx:
                self._ctx.close()
        finally:
            self._ctx = None
            try:
                if self._pw:
                    self._pw.stop()
            except Exception:
                pass
            self._pw = None
        return False

    # ------------------------------------------------------------------ helpers
    def _dismiss(self, page) -> None:
        for name in (r"^accept", r"^agree", r"^close$", r"^got it$", r"^i agree$", r"^ok$"):
            locator = page.get_by_role("button", name=re.compile(name, re.I))
            for i in range(min(locator.count(), 3)):
                try:
                    if locator.nth(i).is_visible():
                        locator.nth(i).click(timeout=2500)
                        page.wait_for_timeout(400)
                except Exception:
                    continue

    def _print_pdf(self, page, target: pathlib.Path) -> str:
        cdp = page.context.new_cdp_session(page)
        cdp.send("Page.enable")
        params = {
            "printBackground": True,
            "paperWidth": 8.27,
            "paperHeight": 11.69,
            "marginTop": 0.35,
            "marginBottom": 0.35,
            "marginLeft": 0.35,
            "marginRight": 0.35,
        }
        data = cdp.send("Page.printToPDF", params)
        target.write_bytes(base64.b64decode(data["data"]))
        return str(target)

    def _result_ready(self, page) -> bool:
        try:
            text = page.inner_text("body").lower()
        except Exception:
            return False
        return any(signal in text for signal in RESULT_SIGNALS) and "%" in text

    def _click_detect(self, page) -> None:
        for name in (r"^detect text$", r"^detect$", r"^check for ai$", r"detect ai"):
            locator = page.get_by_role("button", name=re.compile(name, re.I))
            for i in range(min(locator.count(), 3)):
                try:
                    if locator.nth(i).is_visible():
                        locator.nth(i).click(timeout=8000)
                        return
                except Exception:
                    continue
        raise ZeroGPTError("could not find ZeroGPT's detect button")

    def _open_site(self, page) -> str:
        """Open ZeroGPT, trying both host forms before giving up with a clear reason."""
        problems = []
        for url in (SITE, "https://zerogpt.com/"):
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=60000)
                return url
            except Exception as exc:
                first = str(exc).splitlines()[0]
                problems.append(first)
                self.log(f"could not reach {url}: {first}")
        raise ZeroGPTError(
            "ZeroGPT's site could not be reached from this machine "
            f"({problems[-1] if problems else 'no reason given'}). Nothing was checked there."
        )

    def _submit(self, page, text: str, target: pathlib.Path) -> dict:
        self._open_site(page)
        page.wait_for_timeout(4000)
        self._dismiss(page)
        box = page.locator("textarea").first
        if box.count() == 0:
            raise ZeroGPTError("ZeroGPT's text box did not appear")
        box.click()
        box.fill("")
        # fill() dispatches real input events, which the site's counter listens to.
        box.fill(text)
        page.wait_for_timeout(1500)
        self._click_detect(page)

        deadline = time.time() + 180
        while time.time() < deadline:
            page.wait_for_timeout(4000)
            if self._result_ready(page):
                break
        page.wait_for_timeout(4000)

        body = ""
        try:
            body = page.inner_text("body")
        except Exception:
            pass
        score = None
        match = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:ai|of the text|fake)", body, re.I)
        if match:
            score = float(match.group(1))
        verdict = ""
        for line in body.splitlines():
            if re.search(r"(your text is|likely|human|ai/gpt)", line, re.I) and len(line) < 160:
                verdict = line.strip()
                break

        report_path = self._print_pdf(page, target)
        return {"score": score, "verdict": verdict, "report_path": report_path,
                "page_text": body[:2000]}

    # -------------------------------------------------------------------- public
    def report(self, text: str, out_dir: pathlib.Path, label: str = "zerogpt") -> dict:
        out_dir.mkdir(parents=True, exist_ok=True)
        page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        chunks = by_chars(text, MAX_CHARS)
        result = {"tool": "ZeroGPT", "site": SITE, "ok": False, "chunks": []}
        for index, chunk in enumerate(chunks, 1):
            name = f"{label}-part{index}.pdf" if len(chunks) > 1 else f"{label}.pdf"
            try:
                one = self._submit(page, chunk, out_dir / name)
            except Exception as exc:
                result["error"] = f"{type(exc).__name__}: {exc}"
                if not result["chunks"]:
                    return result
                break
            one["index"] = index
            one["chars"] = len(chunk)
            result["chunks"].append(one)

        if not result["chunks"]:
            return result
        result["ok"] = True
        first = result["chunks"][0]
        result["score"] = first["score"]
        result["verdict"] = first["verdict"]
        result["report_path"] = first["report_path"]
        if len(result["chunks"]) > 1:
            result["report_paths"] = [c["report_path"] for c in result["chunks"]]
            result["verdict"] = (result["verdict"] + f" (submitted in {len(result['chunks'])} parts,"
                                  " one captured report each)").strip()
        return result
