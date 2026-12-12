"""Split text into consecutive chunks that fit a tool's per-check limit."""
from __future__ import annotations

import re

SENTENCE = re.compile(r"(?<=[.!?])\s+")


def _sentences(text: str) -> list[str]:
    out: list[str] = []
    for para in text.split("\n\n"):
        para = " ".join(para.split())
        if not para:
            continue
        out.extend(s.strip() for s in SENTENCE.split(para) if s.strip())
    return out


def by_chars(text: str, max_chars: int) -> list[str]:
    """Consecutive chunks, never splitting mid-sentence when a sentence fits."""
    if len(text) <= max_chars:
        return [text]
    chunks: list[str] = []
    current: list[str] = []
    size = 0
    for sentence in _sentences(text):
        if len(sentence) > max_chars:            # pathological: hard split
            if current:
                chunks.append(" ".join(current))
                current, size = [], 0
            for i in range(0, len(sentence), max_chars):
                chunks.append(sentence[i:i + max_chars])
            continue
        if size + len(sentence) + 1 > max_chars and current:
            chunks.append(" ".join(current))
            current, size = [], 0
        current.append(sentence)
        size += len(sentence) + 1
    if current:
        chunks.append(" ".join(current))
    return chunks


def by_words(text: str, max_words: int) -> list[str]:
    words = text.split()
    if len(words) <= max_words:
        return [text]
    chunks, current = [], []
    for word in words:
        current.append(word)
        if len(current) >= max_words:
            chunks.append(" ".join(current))
            current = []
    if current:
        chunks.append(" ".join(current))
    return chunks
