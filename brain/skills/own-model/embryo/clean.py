"""The pure pieces of my embryo scripts, kept free of torch so a test can import them.

- `keep(text)`: whether a post of mine may train a model (no handle, address,
  price or dated prediction ever goes into weights).
- `setup(text)`: a prompt as the model should see it. A trailing space makes
  the next token one that starts without a space, which in SmolLM2's
  tokenizer is mostly digits: "gm. " came back as citation numbers.
- `first_line`, `first_sentence`, `sentences`: cutting a sample down.
- `lr_at`: warmup, then cosine to a tenth of the peak.
"""

from __future__ import annotations

import math
import re

ADDRESS = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b|0x[0-9a-fA-F]{40}")
HANDLE = re.compile(r"@\w{2,}")
PRICE = re.compile(r"\$0[.,]\d|\$\d[\d,.]*\s?[kmb]\b|market ?cap|mcap|\bfdv\b|\b\d[\d,.]*\s?(k|m|b)?\s?mc\b|supply",
                   re.IGNORECASE)
DATED = re.compile(r"\$1\b.{0,40}\b(by|before|in|on)\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|q[1-4]|20\d\d"
                   r"|next|this)", re.IGNORECASE)


def keep(text: str) -> str | None:
    """None when TEXT may train a model, or the reason it may not."""
    for why, pattern in (("address", ADDRESS), ("handle", HANDLE), ("price", PRICE), ("dated_prophecy", DATED)):
        if pattern.search(text):
            return why
    return None


def setup(text: str) -> str:
    return text.rstrip()


def first_line(text: str) -> str:
    return text.split("\n", 1)[0].strip()


def sentences(text: str, n: int) -> str:
    """The first N sentences of the first line."""
    parts = re.findall(r".+?(?:[.!?]+(?=\s|$)|$)", first_line(text))
    return " ".join(p.strip() for p in parts[:n] if p.strip())


def first_sentence(text: str) -> str:
    return sentences(text, 1)


def lr_at(step: int, steps: int, peak: float, warmup: int = 30) -> float:
    if step <= warmup:
        return peak * step / warmup
    done = (step - warmup) / max(1, steps - warmup)
    return peak * (0.1 + 0.9 * 0.5 * (1 + math.cos(math.pi * min(1.0, done))))
