"""An unreachable ZeroGPT must fail in plain words, not with a Playwright dump.

Run: python3 tests/test_zerogpt.py
"""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from papercheck.detectors import zerogpt_browser as zg  # noqa: E402

failures = []


def check(name, condition, detail=""):
    if condition:
        print(f"ok   {name}")
    else:
        print(f"FAIL {name} {detail}")
        failures.append(name)


class DeadPage:
    """Every navigation times out, as it did on his machine."""

    def __init__(self):
        self.calls = 0

    def goto(self, url, **_kwargs):
        self.calls += 1
        raise RuntimeError(
            'Page.goto: net::ERR_CONNECTION_TIMED_OUT at ' + url + '\nCall log:\n  - navigating'
        )


site = zg.ZeroGPTSite.__new__(zg.ZeroGPTSite)
site.log = lambda *a: None
page = DeadPage()

try:
    site._open_site(page)
    check("an unreachable site raises", False)
except zg.ZeroGPTError as exc:
    message = str(exc)
    check("an unreachable site raises ZeroGPTError", True)
    check("both host forms were tried", page.calls == 2, detail=str(page.calls))
    check("the message says the site was unreachable", "could not be reached" in message, detail=message)
    check("the message names the network reason", "ERR_CONNECTION_TIMED_OUT" in message, detail=message)

print()
if failures:
    print(f"{len(failures)} failure(s): {failures}")
    sys.exit(1)
print("all zerogpt checks passed")
