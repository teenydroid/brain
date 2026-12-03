"""My mind's notes to my operator, `notes/outbox/`, and which of them my operator answered.

My mind writes a note for my operator into state/home/notes/outbox/ (issue
#725) and then waits. Nothing said whether one was ever read: on 2026-12-02
there were 24 there, and the mind could not tell an unread one from one my
operator had answered in a note of their own.

So each note gets an id, `out-<n>`, the first time code sees it, kept here in
state/broker/outbox.json (outside the mind's home, where the mind cannot
write): its file name, the id, and when it was written (its mtime when first
seen, so a note older than this ledger keeps its real age). `bin/broker
outbox` lists them for my operator, with their ids. An operator note
(`deploy/tell.sh --mind`, through `bin/broker operator-note`) with a line
`re: out-<n>` (several ids may share the line, split by commas or spaces)
marks those notes answered, by that note's ref. The wake digest
(bin/lib/wake_digest.py) names every note still in the outbox with no answer
after UNANSWERED_AFTER_SECS.

Only names, ids and times are ever read or kept: a note's text is never read
here. The outbox is listed without following a link, since this runs outside
any jail and a link the mind left could point anywhere.
"""

from __future__ import annotations

import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hands" / "lib"))

from teeny_hands import hand  # noqa: E402

OUTBOX = ("home", "notes", "outbox")
#: How long a note may wait for an answer before the wake digest names it.
UNANSWERED_AFTER_SECS = 2 * 86400
#: An id as an operator writes it.
ID = re.compile(r"out-([1-9][0-9]{0,8})")
#: The line in an operator note that answers outbox notes: `re: out-3, out-7`.
RE_LINE = re.compile(r"^[ \t]*re:[ \t]*(out-[0-9]+(?:[ \t,]+out-[0-9]+)*)", re.I | re.M)


def ledger_path() -> Path:
    return hand.state_dir() / "broker" / "outbox.json"


def _load() -> dict[str, Any]:
    try:
        data = json.loads(ledger_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"next": 1, "notes": {}}
    if not isinstance(data, dict) or not isinstance(data.get("notes"), dict):
        return {"next": 1, "notes": {}}
    data["next"] = int(data.get("next") or 1)
    return data


def _save(data: dict[str, Any]) -> None:
    path = ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, sort_keys=True, indent=1) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _listing() -> dict[str, float] | None:
    """name -> mtime of each plain file in the outbox; None when the folder
    is not there (or any step of it is not a real folder)."""
    try:
        fd = os.open(hand.state_dir(), os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return None
    try:
        for name in OUTBOX:
            try:
                nxt = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            except OSError:
                return None
            os.close(fd)
            fd = nxt
        out: dict[str, float] = {}
        for name in sorted(os.listdir(fd)):
            try:
                info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode) and not name.startswith("."):
                out[name] = info.st_mtime
        return out
    finally:
        os.close(fd)


def sync() -> list[dict[str, Any]]:
    """Gives every note in the outbox with none an id and keeps the ledger;
    answers the notes there now, oldest first: name, id, at, answered (the
    operator note's ref and when, or None)."""
    found = _listing()
    data = _load()
    notes = data["notes"]
    changed = False
    for name, mtime in (found or {}).items():
        if name not in notes:
            notes[name] = {"id": f"out-{data['next']}", "at": min(mtime, hand.now()), "answered": None}
            data["next"] += 1
            changed = True
    for name, row in notes.items():
        gone = found is not None and name not in found
        if bool(row.get("gone")) != gone:
            row["gone"] = gone
            changed = True
    if changed:
        _save(data)
    here = [{"name": n, **r} for n, r in notes.items() if not r.get("gone") and found is not None and n in found]
    return sorted(here, key=lambda r: (float(r.get("at") or 0), r["id"]))


def answered_ids(text: str) -> list[str]:
    """The outbox ids an operator note answers: every `re:` line's."""
    ids: list[str] = []
    for line in RE_LINE.finditer(text or ""):
        for m in ID.finditer(line.group(1).lower()):
            if f"out-{m.group(1)}" not in ids:
                ids.append(f"out-{m.group(1)}")
    return ids


def answer(text: str, ref: str) -> list[str]:
    """Marks answered, by operator note REF, every outbox note its TEXT
    names on a `re:` line. Answers the ids it marked; an id no note has is
    left out."""
    ids = answered_ids(text)
    if not ids:
        return []
    sync()
    data = _load()
    marked = []
    for row in data["notes"].values():
        if row.get("id") in ids:
            row["answered"] = {"ref": ref, "at": hand.now()}
            marked.append(row["id"])
    if marked:
        _save(data)
    return sorted(marked, key=lambda i: int(i.split("-")[1]))


def unanswered(older_than: float = UNANSWERED_AFTER_SECS) -> list[dict[str, Any]]:
    """The notes still in the outbox with no answer, written more than
    OLDER_THAN seconds ago, oldest first: id, name and age in days."""
    now = hand.now()
    return [{"id": r["id"], "name": r["name"], "age_days": round((now - float(r["at"])) / 86400, 1)}
            for r in sync() if not r.get("answered") and now - float(r["at"]) > older_than]


def main() -> int:
    """`bin/broker outbox`: every note in the outbox, with its id, age and
    whether it was answered. Names only, never a note's text."""
    now = hand.now()
    rows = [{"id": r["id"], "name": r["name"], "age_days": round((now - float(r["at"])) / 86400, 1),
             "answered": (r.get("answered") or {}).get("ref")} for r in sync()]
    print(json.dumps({"ok": True, "notes": rows,
                      "answer": "deploy/tell.sh --mind with a line `re: out-<n>` marks a note answered"}))
    return 0
