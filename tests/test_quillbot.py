"""Checks for the two QuillBot page details that actually bit us.

1. The upload control is called "Upload doc", not "Upload".
2. A signed-out page says "Create account" / "Sign up", not always "Log in",
   so treating those as signed-in skips the login and the check cannot run.

Run: python3 tests/test_quillbot.py
"""
from __future__ import annotations

import pathlib
import re
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from papercheck.detectors import quillbot as qb  # noqa: E402

failures = []


def check(name, condition, detail=""):
    if condition:
        print(f"ok   {name}")
    else:
        print(f"FAIL {name} {detail}")
        failures.append(name)


class FakePage:
    def __init__(self, body: str):
        self._body = body

    def wait_for_load_state(self, *_a, **_k):
        pass

    def inner_text(self, *_a, **_k):
        return self._body


bot = qb.QuillBot.__new__(qb.QuillBot)
bot.log = lambda *a: None

# --- the upload label --------------------------------------------------------
for label in ("Upload doc", "Upload document", "Upload"):
    check(f"'{label}' matches the upload control", bool(qb.QuillBot.UPLOAD_LABEL.match(label)))
for label in ("Upload file to Drive", "Uploads"):
    check(f"'{label}' does not match by accident", not qb.QuillBot.UPLOAD_LABEL.match(label))

# --- signed-in detection -----------------------------------------------------
signed_out_pages = {
    "his real page": "Upgrade to Premium More Paste text Upload doc AI Human Detect AI "
                     "Create account Upgrade to premium Try AI detector Previous slide",
    "modal": "Sign up to continue Continue with Google Sign up or log in with email",
    "classic": "Quillbot Logo Log in Paraphraser Grammar Checker",
}
for name, body in signed_out_pages.items():
    check(f"{name} counts as signed out", bot._signed_in(FakePage(body)) is False)

signed_in_pages = {
    "account chrome": "Apps and Extensions Projects Paraphraser AI Detector "
                      "Plagiarism Checker Upload doc Detect AI",
    "plain editor": "New document 3,758 words English (US) Detect AI",
}
for name, body in signed_in_pages.items():
    check(f"{name} counts as signed in", bot._signed_in(FakePage(body)) is True)

print()
if failures:
    print(f"{len(failures)} failure(s): {failures}")
    sys.exit(1)
print("all quillbot checks passed")
