"""Challenges nobody answered: marked `expired`, and the beat told
(docs/hands.md, "moltbook").

Moltbook sets a challenge on a write, to be answered within 5 minutes. When
this hand cannot read one with confidence it
guesses nothing, keeps it in `moltbook_pending` as `needs_verification` for
the operator (`hands/moltbook verify`), and refuses (rule `verification`).
Until 2026-12-02 nothing came after that: on the box 60 such rows sat past
their `expires_at`, still `needs_verification`, and the beat that wrote them
had been told only that the operator might answer. It never learned how
it ended.

`sweep` runs before each `inbox` scan (every beat, bin/tick) and with
`pending`. Every `needs_verification` row past its expiry (its `expires_at`,
or 5 minutes after it was recorded when Moltbook gave none) becomes
`expired`. For each that expired in the last TELL_HOURS the beat's inbox gets
one `hand / outcome` stimulus, as bin/lib/tick.py writes for an intent it
carried out: what was written, where, and that it stands. An older one is
marked and not told: news days old
is not something to answer. The failure count is not touched: the hand
counted the challenge when it left it pending (actions._settle).

An unanswered challenge does not hide the write. From 2026-11-15 to 12-02,
39 of the 78 comments whose challenge failed or expired drew replies, about
as often as verified ones (425 of 832), most of them well after the 5
minutes; 6 of 34 such posts drew comments. So an expired comment is still
Teeny's answer: `once_per_post` and `once_per_parent` count it, and the beat
is told not to write it again. It counts against the day's caps too.

Under DRY_RUN nothing is marked or told: no challenge was recorded.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from typing import Any

from .. import hand, stimuli
from . import rules

Json = dict[str, Any]

#: Moltbook's window to answer a challenge, used when it sends no expiry.
CHALLENGE_SECS = 5 * rules.MINUTE
#: A challenge that expired longer ago than this is marked, not told.
TELL_HOURS = 24
#: How much of Teeny's own words the stimulus carries.
WORDS_CHARS = 600


def when(value: Any) -> float | None:
    """Moltbook's `expires_at` as epoch seconds: ISO 8601, with a `T` or a
    space (live rows read "2026-12-02 07:53:04.379943+00"); UTC when it
    names no zone. None when it cannot be read."""
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    if len(text) >= 3 and text[-3] in "+-" and text[-3:].lstrip("+-").isdigit():
        text += ":00"  # "+00": Python before 3.11 reads only "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.timestamp()


def _iso(at: float) -> str:
    return datetime.fromtimestamp(at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _content(conn: sqlite3.Connection, kind: str, content_id: str | None) -> Json:
    """The ledger row of the hidden write, as far as the ledger has it."""
    if not content_id:
        return {}
    if kind == "post":
        row = conn.execute("SELECT post_id, submolt, title, body FROM moltbook_posts WHERE post_id = ?"
                           " ORDER BY id DESC LIMIT 1", (content_id,)).fetchone()
    else:
        row = conn.execute("SELECT comment_id, post_id, parent_id, body FROM moltbook_comments WHERE comment_id = ?"
                           " ORDER BY id DESC LIMIT 1", (content_id,)).fetchone()
    return dict(row) if row is not None else {}


def _clip(text: Any) -> str | None:
    if not isinstance(text, str) or not text.strip():
        return None
    text = text.strip()
    return text if len(text) <= WORDS_CHARS else text[: WORDS_CHARS - 1].rstrip() + "…"


def tell(pending_id: int, kind: str, content_id: str | None, expired_at: float, row: Json) -> bool:
    """One `hand / outcome` stimulus for the beat: this write's challenge
    expired, and the write stands. False when it was told already."""
    words = _clip(row.get("body"))
    when_text = _iso(expired_at)
    if kind == "post":
        where = f' "{row["title"]}" in m/{row["submolt"]}' if row.get("title") and row.get("submolt") else ""
        text = (f"post_moltbook{where}: Moltbook set a verification challenge on it that this hand could not read"
                f" with confidence, nobody answered it, and it expired at {when_text}. The post may still show (6 of"
                " 34 such posts drew comments) or may not; the same post again could say it twice, so if it still"
                " matters, say something new.")
        payload: Json = {"do": "post_moltbook", "status": "expired", "pending_id": pending_id}
        if content_id:
            payload["post_id"] = content_id
    else:
        post_id, parent_id = row.get("post_id"), row.get("parent_id")
        where = (f" under comment {parent_id} on post {post_id}" if parent_id else f" on post {post_id}") if post_id else ""
        text = (f"comment_moltbook{where}: Moltbook set a verification challenge on it that this hand could not read"
                f" with confidence, nobody answered it, and it expired at {when_text}. The comment still shows (half"
                " of such comments drew replies), so it stands as Teeny's answer there: do not write it again.")
        payload = {"do": "comment_moltbook", "status": "expired", "pending_id": pending_id}
        if content_id:
            payload["comment_id"] = content_id
        if post_id:
            payload["post_id"] = post_id
        if parent_id:
            payload["parent_id"] = parent_id
        ref = parent_id or post_id
        if ref:
            payload["ref"] = ref
    if words:
        text += f' What you wrote: "{words}"'
    return stimuli.add("hand", "outcome", f"moltbook:challenge:{pending_id}", text, payload=payload)


def sweep(conn: sqlite3.Connection | None = None) -> Json:
    """Marks every challenge past its expiry `expired` and tells the beat of
    the ones that expired in the last TELL_HOURS (module docs).
    {"expired": n, "told": n}."""
    out: Json = {"expired": 0, "told": 0}
    if hand.dry_run():
        return out
    own = conn is None
    conn = rules.db() if own else conn
    try:
        now = hand.now()
        due: list[tuple[Json, float]] = []
        for row in map(dict, conn.execute(
                "SELECT id, at, kind, content_id, expires_at FROM moltbook_pending"
                " WHERE status = 'needs_verification' ORDER BY id")):
            ends = when(row["expires_at"])
            if ends is None:
                ends = float(row["at"]) + CHALLENGE_SECS
            if ends <= now:
                due.append((row, ends))
        if not due:
            return out
        with hand.transaction(conn):
            for row, ends in due:
                out["expired"] += conn.execute(
                    "UPDATE moltbook_pending SET status = 'expired',"
                    " note = coalesce(note || '; ', '') || ? WHERE id = ? AND status = 'needs_verification'",
                    (f"expired unanswered at {_iso(ends)}", row["id"])).rowcount
        for row, ends in due:
            if now - ends > TELL_HOURS * rules.HOUR:
                continue
            try:
                if tell(int(row["id"]), str(row["kind"]), row["content_id"], ends,
                        _content(conn, str(row["kind"]), row["content_id"])):
                    out["told"] += 1
            except Exception as exc:  # noqa: BLE001 - the marking stands; the telling is best effort
                out.setdefault("errors", []).append(f"{row['id']}: {type(exc).__name__}")
        return out
    finally:
        if own:
            conn.close()
