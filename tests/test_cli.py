"""Offline checks for how the engine reports QuillBot failures.

The important one: a selector miss must NOT be described as "the browser could
not open". That wrong note reached a real report once.

Run: python3 tests/test_cli.py
"""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

tmp = tempfile.mkdtemp(prefix="papercheck-cli-")
os.environ["PAPERCHECK_HOME"] = tmp
pathlib.Path(tmp, "secrets.env").write_text("PAPERCHECK_QUILLBOT_USER=u\nPAPERCHECK_QUILLBOT_PASS=p\n")

from papercheck import cli  # noqa: E402
import papercheck.detectors.quillbot as qb  # noqa: E402

paper = pathlib.Path(tmp, "paper.txt")
paper.write_text("This is a sentence about a study. " * 60 + "\n\nReferences\n[1] Smith 2020.\n")

failures = []


def check(name, condition, detail=""):
    if condition:
        print(f"ok   {name}")
    else:
        print(f"FAIL {name} {detail}")
        failures.append(name)


def quiet(*_a, **_k):
    pass


# --- 1. browser really unavailable ------------------------------------------
class DeadBrowser:
    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        raise qb.BrowserUnavailable("Executable doesn't exist: chromium")

    def __exit__(self, *exc):
        return False


real = qb.QuillBot
qb.QuillBot = DeadBrowser
res = cli.run(str(paper), pathlib.Path(tmp, "out1"), ["quillbot"], headless=True,
              parts=["ai", "plagiarism"], log=quiet)
qb.QuillBot = real
notes = " ".join(res["notes"])
check("browser failure says the browser would not open", "browser itself would not open" in notes)
check("browser failure names the fix", "playwright install chromium" in notes)
check("browser failure still lists both parts as failed", len(res["results"]) == 2)


# --- 2. selector miss inside a working browser ------------------------------
class SelectorMiss:
    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def plagiarism(self, path, out_dir, text=None):
        raise qb.QuillBotError(
            "QuillBot's editor did not offer a usable 'Check plagiarism' button after 60s. "
            "Buttons on the page: ['Upload', 'Rewrite']")

    def ai_detection(self, path, out_dir, text=None):
        raise qb.QuillBotError(
            "QuillBot's editor did not offer a usable 'Detect AI' button after 60s. "
            "Buttons on the page: ['Upload', 'Rewrite']")

    def paraphrase(self, text):
        return ""


qb.QuillBot = SelectorMiss
res = cli.run(str(paper), pathlib.Path(tmp, "out2"), ["quillbot"], headless=True,
              parts=["ai", "plagiarism"], log=quiet)
qb.QuillBot = real
notes = " ".join(res["notes"])
check("selector miss does NOT claim the browser failed", "browser itself would not open" not in notes)
check("selector miss keeps the real error", any("Check plagiarism" in (r.get("error") or "")
                                               for r in res["results"]))
check("selector miss keeps the button list for diagnosis",
      any("Buttons on the page" in (r.get("error") or "") for r in res["results"]))

# --- 3. quota exhaustion gets its own note ----------------------------------
class Quota:
    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def plagiarism(self, path, out_dir, text=None):
        raise qb.QuotaExhausted("QuillBot has no plagiarism words left on this account: 0 of "
                                "25,000 words available, resetting December 17.")

    def ai_detection(self, path, out_dir, text=None):
        return {"tool": "QuillBot AI detector", "site": "", "ok": True, "score": 22.0,
                "verdict": "22% of text is likely AI"}


qb.QuillBot = Quota
res = cli.run(str(paper), pathlib.Path(tmp, "out3"), ["quillbot"], headless=True,
              parts=["ai", "plagiarism"], log=quiet)
qb.QuillBot = real
check("quota exhaustion is reported as such",
      any("no plagiarism words left" in (r.get("error") or "") for r in res["results"]))
check("quota note explains the allowance", "monthly word allowance" in " ".join(res["notes"]))
check("AI still runs when plagiarism is out of words",
      any(r.get("ok") and r["tool"].endswith("AI detector") for r in res["results"]))

print()
if failures:
    print(f"{len(failures)} failure(s): {failures}")
    sys.exit(1)
print("all cli checks passed")
