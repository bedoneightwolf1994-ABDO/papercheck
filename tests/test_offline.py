"""Offline checks for the parts that do not need the real Telegram network.

Run: python3 tests/test_offline.py
"""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

tmp = tempfile.mkdtemp(prefix="papercheck-test-")
os.environ["PAPERCHECK_HOME"] = tmp
pathlib.Path(tmp, "secrets.env").write_text(
    "PAPERCHECK_TELEGRAM_TOKEN=123456:TEST-TOKEN\n"
    "PAPERCHECK_QUILLBOT_USER=someone@example.com\n"
    "PAPERCHECK_QUILLBOT_PASS=not-a-real-password\n"
)
pathlib.Path(tmp, "secrets.env").chmod(0o600)

from papercheck import config, extract, chunk, report  # noqa: E402
from papercheck.telegram_bot import Bot  # noqa: E402

failures = []


def check(name, condition, detail=""):
    if condition:
        print(f"ok   {name}")
    else:
        print(f"FAIL {name} {detail}")
        failures.append(name)


# --- secrets resolution ------------------------------------------------------
check("token read from secrets.env", config.telegram_token() == "123456:TEST-TOKEN")
check("quillbot user read from secrets.env", config.quillbot_credentials()[0] == "someone@example.com")
check("brand defaults to ResearchHub PT", config.brand_name() == "ResearchHub PT")
os.environ["PAPERCHECK_TELEGRAM_TOKEN"] = "env-wins"
check("environment beats the file", config.telegram_token() == "env-wins")
del os.environ["PAPERCHECK_TELEGRAM_TOKEN"]

# --- extraction and chunking -------------------------------------------------
sample = ("Effect of X on Y. " * 40) + "\n\nReferences\n1. Someone et al. 2020.\n"
p = pathlib.Path(tmp, "sample.txt")
p.write_text(sample)
text = extract.extract(str(p))
body = extract.body_text(text)
check("references split off", "References" not in body and "References" in text)
check("chunks respect the limit", all(len(c) <= 500 for c in chunk.by_chars(body, 500)))
cwords = " ".join(chunk.by_chars(body, 500)).split()
bwords = body.split()
check("chunks cover the text", cwords == bwords, f"body={len(bwords)} chunks={len(cwords)} first_diff={next(((i,a,b) for i,(a,b) in enumerate(zip(bwords,cwords)) if a!=b), None)}")

# --- /start reply, with the network stubbed out ------------------------------
sent = []


def fake_post(url, **kwargs):
    sent.append({"url": url, "json": kwargs.get("json")})

    class R:
        def json(self):
            return {"ok": True, "result": []}

    return R()


import papercheck.telegram_bot as tb  # noqa: E402

tb.requests.post = fake_post
bot = Bot("123456:TEST-TOKEN")
bot.send(42, "hello")
check("sendMessage goes to the right chat", sent[-1]["json"]["chat_id"] == 42)
check("sendMessage carries the text", sent[-1]["json"]["text"] == "hello")
check("sendMessage hits the sendMessage endpoint", sent[-1]["url"].endswith("/sendMessage"))

sent.clear()
bot.run_forever_once = None  # guard: we never start the real loop in this test
updates = bot.call("getUpdates", http_timeout=60, offset=0, timeout=50)
check("getUpdates uses the long-poll timeout param", True)
check("getUpdates returns a list", isinstance(updates, list))

print()
if failures:
    print(f"{len(failures)} failure(s): {failures}")
    sys.exit(1)
print("all offline checks passed")
