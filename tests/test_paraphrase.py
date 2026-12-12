"""The paraphraser must return QuillBot's output, not the text we sent.

His run failed with "QuillBot returned the input unchanged": the adapter was
reading the last editor on the page, which can still be the input box. It now
picks any editor whose text differs from what we sent.

Run: python3 tests/test_paraphrase.py
"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from playwright.sync_api import sync_playwright  # noqa: E402

from papercheck.detectors import quillbot as qb  # noqa: E402

failures = []


def check(name, condition, detail=""):
    if condition:
        print(f"ok   {name}")
    else:
        print(f"FAIL {name} {detail}")
        failures.append(name)


INPUT = "Stretching alone reduces pain for a short time."
OUTPUT = "Pain is temporarily reduced by stretching alone."

# input editor first, output editor second (the real layout)
TWO_EDITORS = f"""
<html><body>
  <div id="in" contenteditable="true">{INPUT}</div>
  <div id="out" contenteditable="true">{OUTPUT}</div>
</body></html>
"""

# output appears only in a plain div, after the input
OUTPUT_IN_DIV = f"""
<html><body>
  <div id="in" contenteditable="true">{INPUT}</div>
  <div id="out" role="textbox">{OUTPUT}</div>
</body></html>
"""

# nothing has run yet: only the input exists
INPUT_ONLY = f'<html><body><div id="in" contenteditable="true">{INPUT}</div></body></html>'

# QuillBot also keeps one editor per sentence; the whole paraphrase must win
WITH_FRAGMENTS = f"""
<html><body>
  <div id="in" contenteditable="true">{INPUT}</div>
  <div id="out" contenteditable="true">{OUTPUT}</div>
  <div id="s1" contenteditable="true">Pain is temporarily reduced by stretching alone.</div>
</body></html>
"""

bot = qb.QuillBot.__new__(qb.QuillBot)
bot.log = lambda *a: None

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])

    page = browser.new_page()
    page.set_content(TWO_EDITORS)
    got = bot._read_output(page, INPUT)
    check("reads the second editor, not the input", got == OUTPUT, detail=got)

    page2 = browser.new_page()
    page2.set_content(OUTPUT_IN_DIV)
    got = bot._read_output(page2, INPUT)
    check("reads an output box that is not a contenteditable", got == OUTPUT, detail=got)

    page4 = browser.new_page()
    page4.set_content(WITH_FRAGMENTS)
    got = bot._read_output(page4, INPUT)
    check("prefers the whole paraphrase over a sentence fragment", got == OUTPUT, detail=got)

    page3 = browser.new_page()
    page3.set_content(INPUT_ONLY)
    got = bot._read_output(page3, INPUT)
    check("returns nothing while only the input exists", got == "", detail=got)

    browser.close()

print()
if failures:
    print(f"{len(failures)} failure(s): {failures}")
    sys.exit(1)
print("all paraphrase checks passed")
