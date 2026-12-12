"""Command line: python3 -m papercheck.cli FILE [options]

Runs the checks on one document and writes the summary sheet plus any reports
the sites themselves export.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

from . import config, extract, report
from .detectors import zerogpt

DEFAULT_TOOLS = "quillbot,zerogpt"
ALL_PARTS = ("plagiarism", "paraphrase", "ai")
DEFAULT_PARTS = ["plagiarism", "paraphrase", "ai"]
PART_NAMES = {
    "plagiarism": "QuillBot plagiarism checker",
    "ai": "QuillBot AI detector",
    "paraphrase": "QuillBot paraphraser",
}


def _run_quillbot(result: dict, path: str, body: str, out_dir: pathlib.Path, stem: str,
                  parts: list[str], headless, log) -> None:
    from .detectors.quillbot import BrowserUnavailable, QuillBot, QuotaExhausted

    try:
        bot = QuillBot(headless=headless, log=log).__enter__()
    except BrowserUnavailable as exc:
        log(f"browser could not start: {exc}")
        for part in parts:
            result["results"].append({
                "tool": PART_NAMES[part], "site": "https://quillbot.com/", "ok": False,
                "error": f"The browser could not start: {exc}",
            })
        result["notes"].append(
            "The browser itself would not open on this machine, so no QuillBot check ran. "
            "Fix that first: python3 -m playwright install chromium"
        )
        return

    try:
        for part in parts:
            try:
                if part == "plagiarism":
                    result["results"].append(bot.plagiarism(path, out_dir, text=body))
                elif part == "ai":
                    result["results"].append(bot.ai_detection(path, out_dir, text=body))
                else:
                    text = bot.paraphrase(body)
                    if not text.strip():
                        raise RuntimeError("QuillBot returned no paraphrased text")
                    target = out_dir / f"{stem}-paraphrased.txt"
                    target.write_text(text, encoding="utf-8")
                    result["results"].append({
                        "tool": PART_NAMES[part],
                        "site": "https://quillbot.com/paraphrasing-tool",
                        "ok": True,
                        "score": None,
                        "verdict": "paraphrased text returned as a file",
                        "paraphrase_path": str(target),
                    })
            except QuotaExhausted as exc:
                log(f"{part}: {exc}")
                result["results"].append({
                    "tool": PART_NAMES[part],
                    "site": "https://quillbot.com/plagiarism-checker",
                    "ok": False,
                    "error": str(exc),
                })
                result["notes"].append(
                    "QuillBot's plagiarism checker spends from a monthly word allowance, and this "
                    "account has none left until the reset date above. The paraphrase and AI checks "
                    "use different allowances, so they still ran."
                )
            except Exception as exc:
                log(f"{part} failed: {exc}")
                result["results"].append({
                    "tool": PART_NAMES[part],
                    "site": "https://quillbot.com/",
                    "ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                })
    finally:
        bot.__exit__(None, None, None)


def run(path: str, out_dir: pathlib.Path, tools: list[str], headless: bool | None = None,
        include_references: bool = False, parts: list[str] | None = None, log=print) -> dict:
    config.ensure_dirs()
    out_dir.mkdir(parents=True, exist_ok=True)
    parts = [p for p in (parts or DEFAULT_PARTS) if p in ALL_PARTS]
    if not parts:
        parts = list(DEFAULT_PARTS)

    raw = extract.extract(path)
    body = extract.body_text(raw, include_references=include_references)
    _body, refs = extract.split_references(raw)
    stem = pathlib.Path(path).stem

    result = {
        "file_name": pathlib.Path(path).name,
        "file_path": str(path),
        "checked_at": report.now_local(),
        "words": len(body.split()),
        "references_excluded": bool(refs) and not include_references,
        "references_words": len(refs.split()) if refs else 0,
        "results": [],
        "notes": [],
    }
    log(f"read {result['words']} words of prose"
        + (f", {result['references_words']} words of references left out"
           if result["references_excluded"] else ""))

    if "quillbot" in tools:
        _run_quillbot(result, path, body, out_dir, stem, parts, headless, log)

    if "zerogpt" in tools and "ai" in parts:
        # The deliverable is ZeroGPT's own result page, captured as a PDF.
        try:
            from .detectors.zerogpt_browser import ZeroGPTSite

            with ZeroGPTSite(headless=headless, log=log) as site:
                result["results"].append(site.report(body, out_dir))
        except Exception as exc:
            log(f"ZeroGPT site capture failed: {exc}")
            result["results"].append({"tool": "ZeroGPT", "site": zerogpt.SITE, "ok": False,
                                      "error": f"{type(exc).__name__}: {exc}"})
        # The JSON endpoint is a cross-check on our sheet, never the deliverable.
        try:
            api = zerogpt.detect(body)
            if api.get("ok"):
                result["notes"].append(
                    f"Cross-check only: ZeroGPT's JSON endpoint scored the same text "
                    f"{api['score']}% (\"{api.get('verdict', '')}\"). What is attached is "
                    "ZeroGPT's own report page, not that number."
                )
        except Exception as exc:
            log(f"ZeroGPT API cross-check failed: {exc}")

    result["summary_md"] = report.markdown(result)
    md_path = out_dir / f"{stem}-summary.md"
    md_path.write_text(result["summary_md"], encoding="utf-8")
    result["summary_md_path"] = str(md_path)
    try:
        result["summary_pdf_path"] = report.summary_pdf(result, out_dir)
    except Exception as exc:
        result["notes"].append(f"summary PDF failed: {type(exc).__name__}: {exc}")
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Check a paper for AI text and similarity.")
    parser.add_argument("file")
    parser.add_argument("--out", default=None, help="output folder")
    parser.add_argument("--tools", default=DEFAULT_TOOLS, help="comma list: quillbot,zerogpt")
    parser.add_argument("--parts", default="plagiarism,paraphrase,ai",
                        help="comma list: plagiarism,ai,paraphrase")
    parser.add_argument("--headless", action="store_true", help="run the browser without a window")
    parser.add_argument("--include-references", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    out_dir = pathlib.Path(args.out) if args.out else config.OUTPUT_DIR
    # With --json, keep the running commentary off stdout so the JSON parses.
    logger = (lambda msg: print(msg, file=sys.stderr)) if args.json else print
    try:
        result = run(args.file, out_dir,
                     [t.strip() for t in args.tools.split(",") if t.strip()],
                     args.headless or None, args.include_references,
                     [p.strip() for p in args.parts.split(",") if p.strip()],
                     log=logger)
    except extract.ExtractError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(result["summary_md"])
        print(f"summary PDF: {result.get('summary_pdf_path', '-')}")
        for item in result["results"]:
            if item.get("report_path"):
                print(f"site report: {item['report_path']}")
            for extra in item.get("report_paths", [])[1:]:
                print(f"site report: {extra}")
            if item.get("paraphrase_path"):
                print(f"paraphrased text: {item['paraphrase_path']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
