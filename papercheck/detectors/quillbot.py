"""QuillBot: plagiarism check, AI detection and paraphraser, on the user's own account.

QuillBot has no public API and sits behind Cloudflare, so this drives a real
Chromium window with Playwright and a persistent profile. Sign in once (the
first run opens a visible window), and later runs reuse the saved session.

Flow as QuillBot actually works today (checked against the live site):
- Signed in, /plagiarism-checker and /ai-content-detector both land in the Docs
  editor (/docs/new?mode=...), where a document is uploaded and the check runs.
- The editor mounts slowly. The word count going above zero is the signal that
  the document is loaded and the action buttons are live.
- A promo overlay can sit over the action buttons, so overlays are dismissed
  before every click, and a click that fails says which buttons it could see.
- The AI detector shows a score panel and a "Download report" button that opens
  QuillBot's own print view at /docs/d/<id>/print?report=ai-detector. We print
  that page to PDF over CDP, so the file is QuillBot's own report, not a copy.
- The plagiarism checker spends from a monthly word allowance and says
  "Word limit exceeded ... X / 25,000 words available until your monthly reset
  on <date>" when it is used up.
"""
from __future__ import annotations

import base64
import os
import pathlib
import re
import time

from .. import config

PLAGIARISM_URL = "https://quillbot.com/plagiarism-checker"
AI_DETECTOR_URL = "https://quillbot.com/ai-content-detector"
PARAPHRASER_URL = "https://quillbot.com/paraphrasing-tool"
LOGIN_URL = "https://quillbot.com/login"

AI_SCORE = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*of text is likely AI", re.I)
PLAG_SCORE = re.compile(r"(\d+(?:\.\d+)?)\s*%\s*(?:plagiari[sz]ed|similar)", re.I)
QUOTA = re.compile(
    r"word limit exceeded.*?(\d[\d,]*)\s*/\s*(\d[\d,]*)\s*words available.*?reset on\s*([A-Za-z]+ \d{1,2})",
    re.I | re.S,
)
MODEL = re.compile(r"model\s*v?([\d.]+)", re.I)
WORD_COUNT = re.compile(r"([\d,]{1,9})\s*\n?\s*words", re.I)


class QuillBotError(RuntimeError):
    pass


class QuotaExhausted(QuillBotError):
    """The account has no plagiarism words left this month."""


class BrowserUnavailable(QuillBotError):
    """Chromium itself would not start on this machine."""


class QuillBot:
    def __init__(self, headless: bool | None = None, timeout_ms: int = 45_000, log=print):
        if headless is None:
            headless = os.environ.get("PAPERCHECK_HEADLESS", "0") == "1"
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.log = log
        self._pw = None
        self._ctx = None

    # ---------------------------------------------------------------- lifecycle
    def __enter__(self):
        from playwright.sync_api import sync_playwright

        config.ensure_dirs()
        try:
            self._pw = sync_playwright().start()
            self._ctx = self._pw.chromium.launch_persistent_context(
                user_data_dir=str(config.PROFILE_DIR),
                headless=self.headless,
                viewport={"width": 1440, "height": 900},
                locale="en-US",
                args=["--disable-blink-features=AutomationControlled"],
                accept_downloads=True,
            )
        except Exception as exc:
            self._stop()
            raise BrowserUnavailable(f"{type(exc).__name__}: {exc}") from exc
        self._ctx.set_default_timeout(self.timeout_ms)
        return self

    def __exit__(self, *exc):
        self._stop()
        return False

    def _stop(self):
        try:
            if self._ctx:
                self._ctx.close()
        except Exception:
            pass
        finally:
            self._ctx = None
            try:
                if self._pw:
                    self._pw.stop()
            except Exception:
                pass
            self._pw = None

    @property
    def page(self):
        pages = self._ctx.pages
        return pages[0] if pages else self._ctx.new_page()

    # -------------------------------------------------------------------- login
    SIGNED_OUT_HINTS = ("log in", "create account", "sign up")

    def _signed_in(self, page) -> bool:
        """QuillBot's signed-out pages offer Log in / Create account / Sign up."""
        try:
            page.wait_for_load_state("domcontentloaded")
        except Exception:
            pass
        head = self._body(page).lower()[:6000]
        if "apps and extensions" in head:      # part of the account chrome
            return True
        return not any(hint in head for hint in self.SIGNED_OUT_HINTS)

    def ensure_login(self, page) -> None:
        page.goto(AI_DETECTOR_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(2500)
        if self._signed_in(page):
            return
        user, password = config.quillbot_credentials()
        if not user or not password:
            raise QuillBotError("QuillBot login is not set up. Run: python3 -m papercheck.setup")
        self.log("Signing in to QuillBot...")
        page.goto(LOGIN_URL, wait_until="domcontentloaded")
        page.wait_for_timeout(1500)
        page.get_by_role("textbox", name=re.compile("email", re.I)).first.fill(user)
        page.get_by_role("textbox", name=re.compile("password", re.I)).first.fill(password)
        page.get_by_role("button", name=re.compile(r"^log ?in$", re.I)).last.click()
        page.wait_for_timeout(6000)
        if not self._signed_in(page):
            raise QuillBotError(
                "QuillBot sign-in did not complete. Check the saved login, or sign in once "
                "in the visible window (PAPERCHECK_HEADLESS=0)."
            )

    # ------------------------------------------------------------------- editor
    def _open_tool(self, page, url: str) -> None:
        """Open a tool page and wait until it actually renders controls.

        The plagiarism checker is opened fresh every time rather than reusing
        whatever state the editor left behind; a page that renders nothing is
        reloaded once, then reported with its URL and its button list.
        """
        for attempt in (1, 2):
            page.goto(url, wait_until="domcontentloaded")
            page.wait_for_timeout(4000)
            if self._page_ready(page, 25):
                return
            self.log(f"{page.url} rendered no controls, reloading once")
        raise QuillBotError(
            f"QuillBot's page {page.url} never rendered any controls. "
            f"Buttons on the page: {self._button_names(page)}"
        )

    def _page_ready(self, page, timeout_s: int = 30) -> list[str]:
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            names = self._button_names(page)
            if names:
                return names
            page.wait_for_timeout(2000)
        return []

    def _body(self, page) -> str:
        try:
            return page.inner_text("body")
        except Exception:
            return ""

    UPLOAD_LABEL = re.compile(r"^(upload doc|upload document|upload file|upload)$", re.I)

    def _upload(self, page, file_path: pathlib.Path, text: str | None = None) -> None:
        """Get the document into QuillBot without ever showing a file dialog.

        Two routes, in order:
        1. set the file straight on a file input in the DOM (hidden ones included),
           so nothing is clicked and no native picker can appear;
        2. only if there is no input, click the upload button inside
           expect_file_chooser, which hands us the chooser instead of opening it.
        A third fallback pastes the text. If a chooser still escapes, Escape is
        pressed and the step fails with a clear message rather than hanging.
        """
        self._dismiss_overlays(page)

        if self._set_files_on_input(page, file_path):
            self._after_upload(page)
            return

        if self._click_upload_with_chooser(page, file_path):
            self._after_upload(page)
            return

        if text:
            self.log("no upload route found, pasting the text instead")
            self._paste_text(page, text)
            return

        raise QuillBotError(
            "QuillBot's page offered no way to attach the file: no file input, and the "
            f"upload button opened no chooser. Buttons on the page: {self._button_names(page)}"
        )

    def _set_files_on_input(self, page, file_path: pathlib.Path) -> bool:
        """Set the file on a file input directly. Works for hidden inputs."""
        try:
            inputs = page.locator("input[type=file]")
            count = inputs.count()
        except Exception:
            return False
        for i in range(count):
            try:
                inputs.nth(i).set_input_files(str(file_path), timeout=15000)
                self.log(f"set the file on file input {i + 1} of {count}, no dialog")
                return True
            except Exception as exc:
                self.log(f"file input {i + 1} refused the file: {type(exc).__name__}")
                continue
        return False

    def _click_upload_with_chooser(self, page, file_path: pathlib.Path) -> bool:
        """Click the upload button inside expect_file_chooser so no dialog appears."""
        locator = page.get_by_role("button", name=self.UPLOAD_LABEL)
        targets = []
        for i in range(min(locator.count(), 5)):
            item = locator.nth(i)
            try:
                if item.is_visible():
                    targets.append(item)
            except Exception:
                continue
        if not targets:
            for label in ("Upload doc", "Upload document", "Upload"):
                try:
                    match = page.get_by_text(label, exact=True)
                    for i in range(min(match.count(), 3)):
                        if match.nth(i).is_visible():
                            targets.append(match.nth(i))
                except Exception:
                    pass
        for item in targets:
            try:
                with page.expect_file_chooser(timeout=8000) as chooser:
                    item.click(timeout=8000)
                chooser.value.set_files(str(file_path))
                self.log("uploaded through the file chooser")
                return True
            except Exception as exc:
                self.log(f"that upload button opened no chooser: {type(exc).__name__}")
                try:
                    page.keyboard.press("Escape")   # never leave a dialog open
                except Exception:
                    pass
                continue
        return False

    def _after_upload(self, page) -> None:
        for _ in range(30):
            if "docs/d/" in page.url:
                break
            page.wait_for_timeout(1000)
        self._wait_editor_ready(page)

    OUTPUT_PROBE = (
        "() => { const out = [];"
        " for (const el of document.querySelectorAll("
        "\"[contenteditable='true'], textarea, [role='textbox']\")) {"
        "   const t = (el.value !== undefined ? el.value : el.innerText) || '';"
        "   if (t.trim()) out.push(t.trim()); }"
        " return out; }"
    )

    def _read_output(self, page, input_text: str) -> str:
        """QuillBot's paraphrase, picked out of the page.

        The page holds the input editor and, once it runs, a second box with the
        output. Rather than trusting document order, take any editor whose text
        is not the text we sent.
        """
        try:
            texts = page.evaluate(self.OUTPUT_PROBE) or []
        except Exception:
            return ""
        wanted = input_text.strip()
        candidates = [t.strip() for t in texts
                      if t.strip() != wanted and len(t.split()) >= 3]
        if not candidates:
            return ""
        # The page also holds one editor per sentence; the whole paraphrase is the
        # longest differing text.
        return max(candidates, key=len)

    def _paste_text(self, page, text: str) -> None:
        """Text-only path: use QuillBot's Paste text box."""
        try:
            self._click_tool_button(page, "Paste text", timeout_s=15)
        except QuillBotError:
            pass
        page.wait_for_timeout(1500)
        box = page.locator("textarea").first
        if box.count() and box.is_visible():
            box.click()
            box.fill(text[:30000])
        else:
            editor = page.locator("[contenteditable='true']").first
            editor.click()
            page.keyboard.insert_text(text[:30000])
        page.wait_for_timeout(2500)
        self._wait_editor_ready(page)

    def _wait_editor_ready(self, page, timeout_s: int = 150) -> None:
        """Wait until the text is really in the editor, so the buttons go live."""
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            match = WORD_COUNT.search(self._body(page))
            if match and int(match.group(1).replace(",", "")) > 0:
                page.wait_for_timeout(2500)
                return
            filled = 0
            try:
                filled = page.evaluate(
                    "() => { const t = document.querySelector('textarea');"
                    " if (t && t.value) return t.value.length;"
                    " const e = document.querySelector(\"[contenteditable='true']\");"
                    " return e ? (e.innerText || '').length : 0; }"
                ) or 0
            except Exception:
                filled = 0
            if filled > 200:
                page.wait_for_timeout(1500)
                return
            page.wait_for_timeout(3000)
        raise QuillBotError(
            "QuillBot's editor never took the document (word count stayed at zero and the "
            f"text box stayed empty). Buttons on the page: {self._button_names(page)}"
        )

    def _dismiss_overlays(self, page) -> None:
        for name in (r"^close$", r"close banner", r"dismiss promotion", r"no thanks",
                     r"maybe later", r"got it", r"not now", r"skip"):
            locator = page.get_by_role("button", name=re.compile(name, re.I))
            for i in range(min(locator.count(), 3)):
                item = locator.nth(i)
                try:
                    if item.is_visible():
                        item.click(timeout=2500)
                        page.wait_for_timeout(400)
                except Exception:
                    continue

    def _button_names(self, page) -> list[str]:
        """Visible button labels, for an error message that can be acted on."""
        try:
            names = page.evaluate(
                "() => [...document.querySelectorAll('button,[role=button]')]"
                ".filter(b => b.offsetParent !== null)"
                ".map(b => (b.getAttribute('aria-label') || b.innerText || '').trim())"
                ".filter(Boolean).slice(0, 40)"
            )
            return names or []
        except Exception:
            return []

    def _click_tool_button(self, page, label: str, timeout_s: int = 60, probe=None) -> None:
        """Click one of the editor's action buttons, with diagnostics on failure.

        Several controls can carry the same label: on QuillBot's Docs editor a
        rail icon opens the panel and a second button at the bottom of that panel
        runs the check. So every visible match is tried in turn, and after each
        click `probe` decides whether the click did what we needed.
        """
        pattern = re.compile(rf"^{re.escape(label)}$", re.I)
        if probe is not None and probe():
            self.log(f"'{label}' already showing its result")
            return
        deadline = time.time() + timeout_s
        last_error = ""
        while time.time() < deadline:
            self._dismiss_overlays(page)
            locator = page.get_by_role("button", name=pattern)
            count = locator.count()
            for i in range(count):
                item = locator.nth(i)
                try:
                    if not item.is_visible():
                        continue
                    item.scroll_into_view_if_needed(timeout=2000)
                    item.click(timeout=6000)
                    self.log(f"clicked '{label}' ({i + 1} of {count})")
                    page.wait_for_timeout(4000)
                    if probe is None or probe():
                        return
                except Exception as exc:
                    last_error = f"{type(exc).__name__}: {exc}".split("\n")[0]
                    continue
            # Same control can be a plain element whose accessible name differs.
            try:
                text_match = page.get_by_text(label, exact=True)
                for i in range(min(text_match.count(), 4)):
                    item = text_match.nth(i)
                    if item.is_visible():
                        item.click(timeout=6000)
                        self.log(f"clicked '{label}' (text match)")
                        page.wait_for_timeout(4000)
                        if probe is None or probe():
                            return
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}".split("\n")[0]
            page.wait_for_timeout(3000)
        raise QuillBotError(
            f"QuillBot's editor did not offer a usable '{label}' button after {timeout_s}s"
            + (f" (last error: {last_error})" if last_error else "")
            + f". Buttons on the page: {self._button_names(page)}"
        )

    def _print_view_to_pdf(self, page, out_dir: pathlib.Path, label: str) -> str | None:
        """Print QuillBot's own report page to PDF over CDP."""
        target = out_dir / f"{label}-quillbot.pdf"
        try:
            cdp = page.context.new_cdp_session(page)
            cdp.send("Page.enable")
            data = cdp.send("Page.printToPDF", {
                "printBackground": True,
                "paperWidth": 8.27,
                "paperHeight": 11.69,
                "marginTop": 0.35,
                "marginBottom": 0.35,
                "marginLeft": 0.35,
                "marginRight": 0.35,
            })
            target.write_bytes(base64.b64decode(data["data"]))
            return str(target)
        except Exception as exc:
            self.log(f"could not print QuillBot's report page: {exc}")
            return None

    def _download_report(self, page, out_dir: pathlib.Path, label: str, report: str) -> str | None:
        """Click QuillBot's own Download report, then print the page it opens."""
        try:
            self._click_tool_button(page, "Download report", timeout_s=30)
        except QuillBotError as exc:
            self.log(f"no Download report button: {exc}")
            return None
        page.wait_for_timeout(4000)
        print_page = page
        for candidate in page.context.pages:
            if "print?report=" in candidate.url:
                print_page = candidate
                break
        if "print?report=" not in print_page.url:
            match = re.search(r"/docs/d/([0-9a-f-]+)/", page.url)
            if match:
                print_page.goto(f"https://quillbot.com/docs/d/{match.group(1)}/print?report={report}",
                                wait_until="domcontentloaded")
                page.wait_for_timeout(3000)
        print_page.wait_for_timeout(2000)
        return self._print_view_to_pdf(print_page, out_dir, label)

    def _raise_if_quota(self, page) -> None:
        text = self._body(page)
        if "word limit exceeded" not in text.lower():
            return
        quota = QUOTA.search(text)
        if quota:
            raise QuotaExhausted(
                f"QuillBot has no plagiarism words left on this account: {quota.group(1)} of "
                f"{quota.group(2)} words available, resetting {quota.group(3)}."
            )
        raise QuotaExhausted("QuillBot has no plagiarism words left on this account this month.")

    # ------------------------------------------------------------------- tools
    def ai_detection(self, file_path: str, out_dir: pathlib.Path, text: str | None = None) -> dict:
        page = self.page
        result = {"tool": "QuillBot AI detector", "site": AI_DETECTOR_URL, "ok": False}
        self.ensure_login(page)
        self._open_tool(page, AI_DETECTOR_URL)
        self._upload(page, pathlib.Path(file_path), text=text)
        self._click_tool_button(
            page, "Detect AI",
            probe=lambda: bool(AI_SCORE.search(self._body(page))),
        )

        deadline = time.time() + 240
        text = ""
        while time.time() < deadline:
            page.wait_for_timeout(5000)
            text = self._body(page)
            if AI_SCORE.search(text):
                break
        match = AI_SCORE.search(text)
        if not match:
            raise QuillBotError("QuillBot showed no AI score within four minutes")
        result["ok"] = True
        result["score"] = float(match.group(1))
        result["verdict"] = f"{match.group(1)}% of text is likely AI"
        model = MODEL.search(text)
        result["model"] = model.group(1) if model else None
        for label in ("AI-generated", "AI-refined", "Human-written"):
            found = re.search(rf"{label}\s*(\d+(?:\.\d+)?)\s*%", text)
            result[label.lower().replace("-", "_")] = float(found.group(1)) if found else None
        result["report_path"] = self._download_report(page, out_dir, "ai-detection", "ai-detector")
        return result

    def plagiarism(self, file_path: str, out_dir: pathlib.Path, text: str | None = None) -> dict:
        page = self.page
        result = {"tool": "QuillBot plagiarism checker", "site": PLAGIARISM_URL, "ok": False}
        self.ensure_login(page)
        self._open_tool(page, PLAGIARISM_URL)
        self._upload(page, pathlib.Path(file_path), text=text)
        self._raise_if_quota(page)

        self._click_tool_button(
            page, "Check plagiarism",
            probe=lambda: bool(PLAG_SCORE.search(self._body(page)))
            or "word limit exceeded" in self._body(page).lower(),
        )

        deadline = time.time() + 300
        text = ""
        while time.time() < deadline:
            page.wait_for_timeout(5000)
            text = self._body(page)
            if PLAG_SCORE.search(text):
                break
            self._raise_if_quota(page)
        match = PLAG_SCORE.search(text)
        if not match:
            raise QuillBotError("QuillBot showed no plagiarism result within five minutes")

        result["ok"] = True
        result["score"] = float(match.group(1))
        result["verdict"] = match.group(0).strip()
        result["sources"] = _links(page)
        result["report_path"] = self._download_report(page, out_dir, "plagiarism", "plagiarism-checker")
        return result

    def paraphrase(self, text: str) -> str:
        """Paraphrase the text and return QuillBot's output.

        Verified against the live site: the page has an input editor on the left
        and QuillBot's output on the right, and the output streams in sentence by
        sentence ("1 / 3 sentences"). So we wait until the output stops changing
        instead of sleeping a fixed time, which would truncate a long paper.
        """
        page = self.page
        self.ensure_login(page)
        self._open_tool(page, PARAPHRASER_URL)
        self._dismiss_overlays(page)

        editors = page.locator("[contenteditable='true']")
        if editors.count():
            editors.first.click()
            page.keyboard.insert_text(text)
        else:
            box = page.locator("textarea").first
            if box.count() == 0:
                raise QuillBotError(
                    "QuillBot's paraphraser showed no text box. "
                    f"Buttons on the page: {self._button_names(page)}"
                )
            box.click()
            box.fill(text)
        page.wait_for_timeout(2500)
        # The button reads "Paraphrase" on an empty box and "Rephrase" once text
        # is in it, so both labels are accepted.
        try:
            self._click_tool_button(page, "Paraphrase", timeout_s=20)
        except QuillBotError:
            self._click_tool_button(page, "Rephrase", timeout_s=30)

        deadline = time.time() + 900
        last, stable = "", 0
        while time.time() < deadline:
            page.wait_for_timeout(5000)
            current = self._read_output(page, text)
            if current and current != last:
                last, stable = current, 0
                self.log(f"paraphrase: {len(current.split())} words so far")
            elif current:
                stable += 5
                if stable >= 10:
                    break
        if not last:
            raise QuillBotError(
                "QuillBot's paraphraser never produced text different from the input. "
                f"Buttons on the page: {self._button_names(page)}"
            )
        self.log(f"paraphrase: {len(text.split())} words in, {len(last.split())} words out, "
                 f"changed={last.strip() != text.strip()}")
        return last


def _links(page) -> list[dict]:
    out = []
    try:
        for a in page.locator("a[href^='http']").all()[:40]:
            href = a.get_attribute("href") or ""
            text = (a.inner_text() or "").strip()
            if href and "quillbot.com" not in href:
                out.append({"url": href, "text": text[:200]})
    except Exception:
        pass
    return out
