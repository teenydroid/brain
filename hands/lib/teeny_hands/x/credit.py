"""The credit pause: what the hand does when X answers 402, the API credits
ran out (issue #686).

- One 402 starts the pause. It is X's answer about the whole account, not
  about a post or the network, so a second call would hear the same; and the
  first pause is short, so a 402 that was a fluke costs a quarter of an hour.
- While it lasts no call reaches X. Every caller gets `client.XPaused`, which
  says when the hand tries again. Nothing is posted, claimed, counted or
  marked answered by a call that was refused this way.
- When the wait ends, the first caller to ask makes one cheap read ("who am
  I"). It holds a lease in the row, so nobody else probes or calls meanwhile,
  and a prober that dies only costs its lease.
- The probe answers 2xx: the pause is deleted and the caller goes on. 402: the
  next wait doubles, from FIRST_WAIT up to MAX_WAIT. Anything else (X down, a
  429) proves nothing, so the pause stands for another FIRST_WAIT.
- Calls already under way when a pause starts neither lengthen nor end it:
  only the probe does.

twitr.sh has its own meter (the wallet), so it never comes through here. A
store that cannot be read or written never stops a call: the pause saves
pointless calls, and X still says no by itself.
"""

from __future__ import annotations

import secrets
import sqlite3
import sys
from datetime import datetime, timezone
from typing import Any

from .. import hand
from . import open_db

#: What a refusal's `rule` says.
RULE = "x_paused"
FIRST_WAIT = 15 * 60.0
#: A probe X refuses is free, so an hour is often enough to notice a top-up.
MAX_WAIT = 60 * 60.0
#: Longer than one call may take (client.TIMEOUT_SECONDS).
PROBE_LEASE = 120.0

SCHEMA = """
CREATE TABLE IF NOT EXISTS x_credit_pause (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    since       REAL NOT NULL,
    strikes     INTEGER NOT NULL,
    until       REAL NOT NULL,
    probe       TEXT,
    probe_until REAL NOT NULL DEFAULT 0
);
"""

_BROKEN = (sqlite3.Error, OSError)


def _wait(strikes: int) -> float:
    return min(MAX_WAIT, FIRST_WAIT * 2 ** min(max(strikes, 1) - 1, 10))


def _row(conn: sqlite3.Connection) -> Any:
    return conn.execute("SELECT * FROM x_credit_pause WHERE id = 1").fetchone()


def _next_at(row: Any, now: float) -> float:
    """When the next try is: the wait's end, or the end of the probe under way."""
    return row["until"] if row["until"] > now else max(now, row["probe_until"])


def paused() -> float | None:
    """When the hand next tries X, while it is refusing calls; None when a
    call may go (there is no pause, or its wait is over and the next call
    probes). Reads the store only."""
    try:
        conn = open_db(SCHEMA)
        try:
            row = _row(conn)
        finally:
            conn.close()
    except _BROKEN as exc:
        _warn(exc)
        return None
    now = hand.now()
    if row is None:
        return None
    at = _next_at(row, now)
    return at if at > now else None


def writes_paused() -> float | None:
    """`paused`, for a write that has not started: None under DRY_RUN, which
    reaches no X, and while twitr takes the writes."""
    if hand.dry_run() or hand.flag("X_TWITR_WRITES", False):
        return None
    return paused()


def enter() -> tuple[float | None, str | None]:
    """Asked before every call: (None, None) it may go; (when, None) it is
    refused until `when`; (None, token) this caller must probe first and then
    report with `probed`."""
    try:
        conn = open_db(SCHEMA)
        try:
            if _row(conn) is None:
                return None, None
            with hand.transaction(conn):
                row, now = _row(conn), hand.now()
                if row is None:
                    return None, None
                at = _next_at(row, now)
                if at > now:
                    return at, None
                token = secrets.token_hex(8)
                conn.execute("UPDATE x_credit_pause SET probe = ?, probe_until = ? WHERE id = 1", (token, now + PROBE_LEASE))
                return None, token
        finally:
            conn.close()
    except _BROKEN as exc:
        _warn(exc)
        return None, None


def probed(token: str, status: int | None) -> float | None:
    """What the probe heard (200 for any success). None when the pause is
    over, else when the next try is. A prober whose lease ran out changes
    nothing: somebody else holds the probe."""
    now = hand.now()
    try:
        conn = open_db(SCHEMA)
        try:
            with hand.transaction(conn):
                row = _row(conn)
                if row is None:
                    return None
                if row["probe"] != token:
                    return max(now + 1, _next_at(row, now))
                if status == 200:
                    conn.execute("DELETE FROM x_credit_pause WHERE id = 1")
                    return None
                strikes = row["strikes"] + (status == 402)
                until = now + (_wait(strikes) if status == 402 else FIRST_WAIT)
                conn.execute("UPDATE x_credit_pause SET strikes = ?, until = ?, probe = NULL, probe_until = 0 WHERE id = 1",
                             (strikes, until))
                return until
        finally:
            conn.close()
    except _BROKEN as exc:
        _warn(exc)
        return None if status == 200 else now + FIRST_WAIT


def ran_out() -> float:
    """A call was answered 402: starts the pause, and says when the next try
    is. One that is already running is left as it is: the other calls under
    way when it started say nothing new."""
    now = hand.now()
    try:
        conn = open_db(SCHEMA)
        try:
            with hand.transaction(conn):
                conn.execute("INSERT OR IGNORE INTO x_credit_pause (id, since, strikes, until) VALUES (1, ?, 1, ?)",
                             (now, now + _wait(1)))
                return _next_at(_row(conn), now)
        finally:
            conn.close()
    except _BROKEN as exc:
        _warn(exc)
        return now + FIRST_WAIT


def iso(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _warn(exc: BaseException) -> None:
    print(f"hands/x: the credit pause's store failed ({type(exc).__name__}); going on without it", file=sys.stderr)
