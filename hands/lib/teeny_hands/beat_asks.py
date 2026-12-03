"""What my five-minute beat asked other parts of me for, and is still waiting on.

My beat (bin/tick) is a model with no tools, and its thread starts fresh
every TEENY_MIND_THREAD_HOURS. It asks for work four ways:

  hand_to_mind    a note in my mind's inbox     ask in build_requests, source `tick`
  propose_change  a change brief, same inbox    ask in build_requests, source `self`
  queue_task      a browser task                a row in browser_tasks
  pitch_x         an idea for the studio        a `studio · pitch` stimulus

Before 2026-12, once its thread rolled over it forgot every one of them
unless it had happened to set a follow-up: since 2026-11-25 it set one for
10 of its 51 hand-overs, and about ten of my mind's inbox notes were the
same hand-over filed again after it had "gone silent".

So code keeps them here, one row each (`beat_asks`, in hands.db):

  open    still waiting; `last` is where its own ledger says it stands
  closed  it ended; `ended` says how

`record` writes a row when the beat's intent lands. `refresh`, run at the
start of every beat, reads each open row's own ledger and closes the ones
that ended. It also adopts any `tick` or `self` ask with no outcome that has
no row yet (one filed before this table, or by a beat that died before it
recorded it), so the asks #792 numbered are never lost.

Closing tells the beat once, and only once: an ask's outcome already comes
back as a `hand · outcome` (requests.tell) and a task's as the operator's
report (the desk, or `hands/tasks resolve`), so those close quietly. A pitch
has no other ledger that ends it: the studio's desk shows it to the writers'
room for STUDIO_HOURS and nothing records which idea a post came from, so
when that window passes it closes here with a `hand · outcome` of its own.

`waiting` is the beat's "Asks waiting" block and the carry-over into a new
thread block reads it too. Only the beat's own words (cut to ABOUT_CHARS) and
statuses are kept; never anybody else's.
"""

from __future__ import annotations

import sqlite3
import sys
from typing import Any, Mapping

from . import hand

Json = dict[str, Any]

#: The intents that are asks, and the ledger each one's ref points into.
INTENTS = ("hand_to_mind", "propose_change", "queue_task", "pitch_x")
#: build_requests sources that are the beat's own asks (requests.BEAT_INTENTS).
REQUEST_SOURCES = {"tick": "hand_to_mind", "self": "propose_change"}
#: How long the studio's desk shows a pitch to the writers' room
#: (teeny_hands.story.desk.desk's `hours`).
STUDIO_HOURS = 24
#: The most of the beat's own words kept to name an ask.
ABOUT_CHARS = 100
#: Task statuses that end a task (teeny_hands.tasks.queue.STATUSES).
TASK_ENDED = ("ok", "failed")

SCHEMA = """
CREATE TABLE IF NOT EXISTS beat_asks (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    intent     TEXT NOT NULL,
    ref        TEXT NOT NULL,
    about      TEXT NOT NULL,
    thread     TEXT,
    created_at REAL NOT NULL,
    status     TEXT NOT NULL DEFAULT 'open',
    last       TEXT,
    ended      TEXT,
    closed_at  REAL,
    UNIQUE (intent, ref)
);
CREATE INDEX IF NOT EXISTS beat_asks_status ON beat_asks (status, created_at);
"""

#: How an ask's status in build_requests reads to the beat.
_ASK_LAST = {"pending": "with the mind, no outcome yet", "picked": "the mind is on it"}
#: How a task's status in browser_tasks reads to the beat.
_TASK_LAST = {
    "pending": "queued, the browser operator has not run it yet",
    "claimed": "the browser operator has it",
    "needs_human": "stopped where only a person can go on; waiting on them",
}


def _db() -> sqlite3.Connection:
    return hand.open_db(SCHEMA)


def _about(text: Any) -> str:
    words = " ".join(str(text or "").split())
    return words if len(words) <= ABOUT_CHARS else words[:ABOUT_CHARS].rstrip() + "..."


def record(intent: str, ref: str, about: Any, thread: str | None = None, last: str | None = None) -> int:
    """One ask the beat made, by INTENT and the REF its own ledger knows it
    by (`request:12`, `task:4`, `pitch:<hash>`). The same ask twice is one
    row; answers its id."""
    if intent not in INTENTS:
        raise hand.HandError(f"intent is one of {', '.join(INTENTS)}")
    conn = _db()
    try:
        with hand.transaction(conn):
            conn.execute("INSERT OR IGNORE INTO beat_asks (intent, ref, about, thread, created_at, last)"
                         " VALUES (?, ?, ?, ?, ?, ?)", (intent, ref, _about(about), thread, hand.now(), last))
            row = conn.execute("SELECT id FROM beat_asks WHERE intent = ? AND ref = ?", (intent, ref)).fetchone()
    finally:
        conn.close()
    return int(row[0])


def _close(conn: sqlite3.Connection, ask_id: int, ended: str) -> None:
    conn.execute("UPDATE beat_asks SET status = 'closed', ended = ?, last = ?, closed_at = ? WHERE id = ?",
                 (ended, ended, hand.now(), ask_id))


def _beats_open_asks() -> list[sqlite3.Row]:
    """Every `tick` or `self` ask with no outcome, from the ledger of asks."""
    from . import requests

    marks = ",".join("?" for _ in requests.OPEN)
    rows = requests._db()
    try:
        return rows.execute(
            f"SELECT id, source, text, created_at, status FROM build_requests WHERE source IN ('tick', 'self')"
            f" AND status IN ({marks})", requests.OPEN).fetchall()
    finally:
        rows.close()


def _adopt(conn: sqlite3.Connection, found: list[sqlite3.Row]) -> None:
    """Every one of FOUND that has no row yet. Read before the write
    transaction: another connection may not take the lock while it is held."""
    for r in found:
        conn.execute("INSERT OR IGNORE INTO beat_asks (intent, ref, about, created_at, last) VALUES (?, ?, ?, ?, ?)",
                     (REQUEST_SOURCES[r["source"]], f"request:{r['id']}", _about(r["text"]), float(r["created_at"]),
                      _ASK_LAST.get(r["status"], r["status"])))


def _request_state(request_id: int) -> tuple[str, str | None]:
    """(last, ended) for an ask in build_requests; ended is None while it
    has not ended."""
    from . import requests

    conn = requests._db()
    try:
        row = conn.execute("SELECT status, pr FROM build_requests WHERE id = ?", (request_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        return "gone from the ledger", "gone from the ledger of asks"
    if row["status"] in requests.OPEN:
        return _ASK_LAST.get(row["status"], row["status"]), None
    said = requests.said(row["status"], row["pr"])
    return said, said if row["status"] in requests.FINAL else None


def _task_state(task_id: int) -> tuple[str, str | None]:
    from .tasks import queue

    conn = queue.db()
    try:
        row = conn.execute("SELECT status FROM browser_tasks WHERE id = ?", (task_id,)).fetchone()
    finally:
        conn.close()
    if row is None:
        return "gone from the queue", "gone from the browser queue"
    status = row["status"]
    if status in TASK_ENDED:
        return status, "done" if status == "ok" else "failed"
    return _TASK_LAST.get(status, status), None


def _studio_runs(since: float, until: float) -> tuple[int, int] | None:
    """(runs, published) of the studio between SINCE and UNTIL; None when
    its ledger cannot be read."""
    try:
        conn = hand.db()
        try:
            row = conn.execute("SELECT COUNT(*), SUM(outcome = 'published') FROM studio_runs WHERE at >= ? AND at < ?",
                               (since, until)).fetchone()
        finally:
            conn.close()
    except sqlite3.Error:
        return None
    return int(row[0] or 0), int(row[1] or 0)


def _pitch_ended(created: float) -> str:
    runs = _studio_runs(created, created + STUDIO_HOURS * 3600)
    if runs is None:
        seen = "how many studio runs saw it is not known"
    else:
        seen = f"{runs[0]} studio run(s) saw it, {runs[1]} published a post"
    return (f"the studio's desk showed it to the writers' room for {STUDIO_HOURS} h and it is off the desk now: {seen}."
            " Which idea a post came from is not recorded, so do not say this one was used")


def _tell_pitch(row: Mapping[str, Any], ended: str) -> None:
    from . import stimuli

    try:
        stimuli.add("hand", "outcome", f"beat_ask:{row['id']}:closed",
                    f"your pitch_x ({row['about']}): {ended}",
                    payload={"do": "pitch_x", "status": "closed", "beat_ask": row["id"]})
    except (hand.HandError, sqlite3.Error) as exc:
        print(f"beat_asks: could not tell the beat pitch {row['id']} ended: {exc}", file=sys.stderr)


def refresh() -> list[Json]:
    """Brings every open ask's last known status up to date and closes the
    ones that ended. Answers the ones closed (id, intent, ended)."""
    closed: list[Json] = []
    try:
        found = _beats_open_asks()
    except sqlite3.Error as exc:
        print(f"beat_asks: could not read the asks ledger: {exc}", file=sys.stderr)
        found = []
    conn = _db()
    try:
        if found:
            with hand.transaction(conn):
                _adopt(conn, found)
        rows = conn.execute("SELECT * FROM beat_asks WHERE status = 'open' ORDER BY id").fetchall()
        for row in rows:
            kind, _, key = str(row["ref"]).partition(":")
            try:
                if kind == "request" and key.isdigit():
                    last, ended = _request_state(int(key))
                elif kind == "task" and key.isdigit():
                    last, ended = _task_state(int(key))
                elif kind == "pitch":
                    if hand.now() - float(row["created_at"]) < STUDIO_HOURS * 3600:
                        last, ended = "on the studio's desk", None
                    else:
                        last = ended = _pitch_ended(float(row["created_at"]))
                else:
                    last, ended = "unknown", "its ref names no ledger"
            except sqlite3.Error as exc:
                print(f"beat_asks: could not read where ask {row['id']} stands: {exc}", file=sys.stderr)
                continue
            with hand.transaction(conn):
                if ended is None:
                    conn.execute("UPDATE beat_asks SET last = ? WHERE id = ?", (last, row["id"]))
                    continue
                _close(conn, row["id"], ended)
            if row["intent"] == "pitch_x":
                _tell_pitch(row, ended)
            closed.append({"id": row["id"], "intent": row["intent"], "ended": ended})
    finally:
        conn.close()
    return closed


#: The order open asks are listed in: what my beat files again when it
#: forgets (hand-overs and change briefs) first, then browser tasks, then
#: pitches, which end by themselves within a day.
ORDER = {"hand_to_mind": 0, "propose_change": 0, "queue_task": 1, "pitch_x": 2}


def waiting() -> list[Json]:
    """The open asks, in ORDER and newest first within each: id, intent,
    ref, about, age in seconds and last known status.

    Newest first because the beat lists only a few: replayed over Nov 26 to
    Dec 3, every hand-over it filed again had its original still open, and
    oldest first (with pitches mixed in) named none of those originals; this
    order named most of them. An old one still waiting is counted, never
    hidden."""
    conn = _db()
    try:
        rows = conn.execute("SELECT * FROM beat_asks WHERE status = 'open' ORDER BY created_at DESC, id DESC").fetchall()
    finally:
        conn.close()
    return [{"id": r["id"], "intent": r["intent"], "ref": r["ref"], "about": r["about"],
             "age": max(0.0, hand.now() - float(r["created_at"])), "last": r["last"] or "sent"}
            for r in sorted(rows, key=lambda r: ORDER.get(r["intent"], 3))]


def closed_since(since: float) -> list[Json]:
    """The asks that ended after SINCE, oldest first."""
    conn = _db()
    try:
        rows = conn.execute("SELECT * FROM beat_asks WHERE status = 'closed' AND closed_at >= ? ORDER BY closed_at, id",
                            (since,)).fetchall()
    finally:
        conn.close()
    return [{"id": r["id"], "intent": r["intent"], "ref": r["ref"], "about": r["about"], "ended": r["ended"]}
            for r in rows]
