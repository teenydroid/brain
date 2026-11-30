"""My operator's notes to my mind: which are real, and which are still open (issue #725).

`deploy/tell.sh --mind` leaves a note as state/home/notes/inbox/operator-<ref>.md
through `bin/broker operator-note`, the one writer of that name. But my mind
can write any file in its own home, so a file's name proves nothing: it once
wrote its own reports to my operator as operator-*.md, and a note named so
would read as my operator's instructions on the next wake.

So the broker records each note it writes here, in state/broker/ (outside
the mind's home, where the mind cannot write): its ref and the sha256 of its
text. A note counts as my operator's only while the file in the inbox still
holds exactly that text. `open_notes` answers the real ones still in the
inbox, oldest first, and the names of every other operator-*.md there;
bin/lib/reply_pass.py puts both in front of each wake.

Everything under state/home/ is read without following a link: this runs
outside any jail, and a link the mind left could point into secrets/. Only
a note that matches a record is ever quoted; a stray is named, never read
into a prompt.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hands" / "lib"))

from teeny_hands import hand  # noqa: E402

#: The ref deploy/tell.sh mints: host-<epoch seconds>-<hex>.
REF = re.compile(r"host-[0-9]{1,12}-[0-9a-f]{1,12}")
#: Any file in the inbox named like a note from my operator.
NAME = re.compile(r"operator-(.{1,120})\.md")
#: The longest note the broker takes (bin/lib/broker.py MAX_OPERATOR_NOTE), and a margin.
MAX_BYTES = 64 * 1024
INBOX = ("home", "notes", "inbox")


@dataclass(frozen=True)
class Note:
    ref: str
    name: str
    at: str
    text: str


def record_path() -> Path:
    return hand.state_dir() / "broker" / "operator-notes.jsonl"


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def record(ref: str, text: str) -> None:
    """Notes that the broker wrote operator-<ref>.md with TEXT. Appended,
    one JSON line each; a ref sent again takes its newest text."""
    path = record_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"ref": ref, "sha256": digest(text), "at": hand.now()}, sort_keys=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def _records() -> dict[str, tuple[str, float]]:
    """ref -> (sha256, when), the newest line for each ref."""
    found: dict[str, tuple[str, float]] = {}
    try:
        lines = record_path().read_text(encoding="utf-8").splitlines()
    except OSError:
        return found
    for line in lines:
        try:
            row = json.loads(line)
            ref, sha, at = row["ref"], row["sha256"], float(row["at"])
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(ref, str) and REF.fullmatch(ref) and isinstance(sha, str):
            found[ref] = (sha, at)
    return found


def _inbox_fd() -> int | None:
    """A descriptor on state/home/notes/inbox, every step a real folder; None
    when any step is missing or is not one."""
    try:
        fd = os.open(hand.state_dir(), os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return None
    for name in INBOX:
        try:
            nxt = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        except OSError:
            os.close(fd)
            return None
        os.close(fd)
        fd = nxt
    return fd


def _read(folder: int, name: str) -> str | None:
    """NAME in FOLDER as text, only when it is a plain file of at most
    MAX_BYTES; never through a link."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=folder)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            return None
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            return fh.read(MAX_BYTES + 1).decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    finally:
        if fd >= 0:
            os.close(fd)


def _when(text: str, fallback: float) -> str:
    m = re.search(r"^at: (\S+)$", text, re.M)
    if m:
        return m.group(1)
    import datetime as dt  # noqa: PLC0415

    return dt.datetime.fromtimestamp(fallback, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def open_notes() -> tuple[list[Note], list[str]]:
    """The notes from my operator still in the inbox (not yet moved to
    done/), oldest first, and the names of every other operator-*.md there."""
    folder = _inbox_fd()
    if folder is None:
        return [], []
    try:
        names = sorted(os.listdir(folder))
        records = _records()
        real: list[tuple[float, Note]] = []
        strays: list[str] = []
        for name in names:
            m = NAME.fullmatch(name)
            if not m:
                continue
            ref = m.group(1)
            known = records.get(ref)
            text = _read(folder, name) if known else None
            if known is None or text is None or digest(text) != known[0]:
                strays.append(name)
                continue
            real.append((known[1], Note(ref=ref, name=name, at=_when(text, known[1]), text=text)))
        real.sort(key=lambda pair: pair[0])
        return [note for _, note in real], strays
    finally:
        os.close(folder)
