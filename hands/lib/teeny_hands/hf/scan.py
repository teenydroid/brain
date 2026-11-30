"""The secret scan: training data and the probe's outputs, before an upload.

Weights trained on a secret can say it back, and an upload cannot be taken
back. So every training file a bundle's manifest names, every text file in
the bundle, and everything the leak probe made the model say are scanned
for:

  - the shapes of keys (bin/lib/receipts.py KEY_SHAPES, the receipts' own
    gate, plus a Hugging Face token's shape),
  - any value in secrets/ (receipts.secret_values: every value of 12
    characters or more),
  - in the probe's outputs only, an email address that is not one of mine
    (HF_PUBLIC_EMAILS): public web text holds addresses, so a data file may,
    but the model saying one back is a leak.

Files are read as bytes, in overlapping chunks, so a 2 GB corpus never sits
in memory whole.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, Iterable

from .. import hand

CHUNK = 16 * 1024 * 1024
HF_TOKEN_SHAPE = rb"|\bhf_[A-Za-z0-9]{30,}"
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
DEFAULT_PUBLIC_EMAILS = "teeny@agentmail.to"


def receipts() -> Any:
    """bin/lib/receipts.py, whose secret gate this reuses (as hands/giveaway does)."""
    lib = str(Path(__file__).resolve().parents[4] / "bin" / "lib")
    if lib not in sys.path:
        sys.path.insert(0, lib)
    import receipts as module  # noqa: PLC0415

    return module


def _shapes() -> re.Pattern[bytes]:
    return re.compile(receipts().KEY_SHAPES.pattern.encode() + HF_TOKEN_SHAPE)


def _values() -> list[bytes]:
    return [v.encode() for v in receipts().secret_values()]


def public_emails() -> set[str]:
    raw = hand.setting("HF_PUBLIC_EMAILS", DEFAULT_PUBLIC_EMAILS) or ""
    return {e.strip().lower() for e in raw.split(",") if e.strip()}


def _hit(chunk: bytes, shapes: re.Pattern[bytes], values: list[bytes]) -> str | None:
    if shapes.search(chunk):
        return "something shaped like a key"
    for value in values:
        if value in chunk:
            return "a value from secrets/"
    return None


def scan_stream(read: Any, what: str, shapes: re.Pattern[bytes], values: list[bytes]) -> int:
    """Scans the bytes READ(n) hands back until it hands back none. Answers
    how many bytes it read; Refused at the first hit, naming WHAT only, never
    what was found."""
    overlap = max([len(v) for v in values] + [256])
    tail, total = b"", 0
    while True:
        block = read(CHUNK)
        if not block:
            return total
        total += len(block)
        window = tail + block
        why = _hit(window, shapes, values)
        if why:
            raise hand.Refused(f"{what} holds {why}; nothing was published. Train on scrubbed, public text only",
                               rule="secret")
        tail = window[-overlap:]


def scan_files(opened: Iterable[tuple[str, Any]], limit: int) -> int:
    """Each (name, binary file) in OPENED, scanned whole; at most LIMIT
    bytes in all. Answers the bytes scanned."""
    shapes, values = _shapes(), _values()
    total = 0
    for name, fh in opened:
        with fh:
            def read(n: int, fh: Any = fh) -> bytes:
                nonlocal total
                block = fh.read(n)
                total += len(block)
                if total > limit:
                    raise hand.Refused(f"the training data is over {limit} bytes (HF_MAX_DATA_BYTES)", rule="size")
                return block

            scan_stream(read, name, shapes, values)
    return total


def scan_text(text: str, what: str, emails: bool = False) -> None:
    """One text (a model card, a probe's output). With EMAILS, an address
    that is not one of mine is a hit too."""
    shapes, values = _shapes(), _values()
    why = _hit(text.encode("utf-8", "replace"), shapes, values)
    if why is None and emails:
        mine = public_emails()
        if any(m.group(0).lower() not in mine for m in EMAIL.finditer(text)):
            why = "an email address that is not mine"
    if why:
        raise hand.Refused(f"{what} holds {why}; nothing was published", rule="secret")
