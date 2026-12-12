"""ZeroGPT AI detector. Free, no account. Public JSON endpoint used by their own site."""
from __future__ import annotations

import requests

from ..chunk import by_chars

TOOL = "ZeroGPT"
URL = "https://api.zerogpt.com/api/detect/detectText"
SITE = "https://www.zerogpt.com/"
MAX_CHARS = 12000  # their site caps at 15,000; stay under it

HEADERS = {
    "Content-Type": "application/json",
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://www.zerogpt.com",
    "Referer": "https://www.zerogpt.com/",
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
}


def _one(text: str, timeout: int) -> dict:
    response = requests.post(URL, json={"input_text": text}, headers=HEADERS, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") or {}
    if data.get("fakePercentage") is None:
        raise RuntimeError(payload.get("message") or "no score returned")
    return {
        "score": float(data["fakePercentage"]),
        "verdict": (data.get("feedback") or "").strip(),
        "ai_words": int(data.get("aiWords") or 0),
        "text_words": int(data.get("textWords") or 0),
        "chars": len(text),
    }


def detect(text: str, timeout: int = 120) -> dict:
    result = {"tool": TOOL, "site": SITE, "ok": False, "error": None, "chunks": []}
    chunks = by_chars(text, MAX_CHARS)
    for i, chunk in enumerate(chunks, 1):
        try:
            one = _one(chunk, timeout)
        except Exception as exc:  # network, throttle, changed payload
            result["error"] = f"{type(exc).__name__}: {exc}"
            if result["chunks"]:
                break
            return result
        one["index"] = i
        result["chunks"].append(one)

    if not result["chunks"]:
        return result

    ai_words = sum(c["ai_words"] for c in result["chunks"])
    text_words = sum(c["text_words"] for c in result["chunks"])
    result["ok"] = True
    if text_words:
        # Word-weighted, computed by us from the tool's own per-chunk word counts.
        result["score"] = round(100.0 * ai_words / text_words, 1)
        result["score_basis"] = "word-weighted across chunks from ZeroGPT's own counts"
    else:
        result["score"] = round(
            sum(c["score"] for c in result["chunks"]) / len(result["chunks"]), 1
        )
        result["score_basis"] = "mean of chunk scores"
    result["verdict"] = result["chunks"][0]["verdict"]
    return result
