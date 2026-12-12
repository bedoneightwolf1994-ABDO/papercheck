"""Prove the file goes in without a native file-picker ever opening.

Two page shapes, both driven in a real Chromium:
  A. a hidden <input type=file> plus a button that clicks it
  B. no input at all until the button is clicked (the dialog-only case)

Run: python3 tests/test_upload.py
"""
from __future__ import annotations

import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from playwright.sync_api import sync_playwright  # noqa: E402

from papercheck.detectors import quillbot as qb  # noqa: E402

failures = []
tmp = pathlib.Path(tempfile.mkdtemp(prefix="upload-test-"))
sample = tmp / "paper.docx"
sample.write_bytes(b"PK\x03\x04 fake docx for the upload test")

PAGE_WITH_HIDDEN_INPUT = """
<html><body>
  <input id="f" type="file" style="display:none">
  <button id="b" onclick="document.getElementById('f').click()">Upload doc</button>
  <div id="out">nothing yet</div>
  <script>
    document.getElementById('f').addEventListener('change', e => {
      document.getElementById('out').textContent = 'got ' + e.target.files[0].name;
    });
  </script>
</body></html>
"""

PAGE_WITHOUT_INPUT = """
<html><body>
  <button id="b">Upload doc</button>
  <div id="out">nothing yet</div>
  <script>
    document.getElementById('b').addEventListener('click', () => {
      const f = document.createElement('input');
      f.type = 'file';
      f.addEventListener('change', e => {
        document.getElementById('out').textContent = 'got ' + e.target.files[0].name;
      });
      f.click();
    });
  </script>
</body></html>
"""


def check(name, condition, detail=""):
    if condition:
        print(f"ok   {name}")
    else:
        print(f"FAIL {name} {detail}")
        failures.append(name)


bot = qb.QuillBot.__new__(qb.QuillBot)
bot.log = lambda *a: None

with sync_playwright() as pw:
    browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])

    # A. hidden input: set the file directly, click nothing
    page = browser.new_page()
    page.set_content(PAGE_WITH_HIDDEN_INPUT)
    ok = bot._set_files_on_input(page, sample)
    check("hidden input route works", ok is True)
    page.wait_for_timeout(300)
    check("the page received the file", "got paper.docx" in page.inner_text("#out"),
          detail=page.inner_text("#out"))

    # B. no input: the click must be wrapped so the chooser never shows
    page2 = browser.new_page()
    page2.set_content(PAGE_WITHOUT_INPUT)
    check("no input is found up front", bot._set_files_on_input(page2, sample) is False)
    ok = bot._click_upload_with_chooser(page2, sample)
    check("file-chooser route works", ok is True)
    page2.wait_for_timeout(500)
    check("the page received the file through the chooser",
          "got paper.docx" in page2.inner_text("#out"), detail=page2.inner_text("#out"))

    browser.close()

print()
if failures:
    print(f"{len(failures)} failure(s): {failures}")
    sys.exit(1)
print("all upload checks passed")
