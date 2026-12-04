"""The record of everything the content filter stopped, kept for a person
to look at afterwards, and what the operator's decision on one does.

The filter is deliberately blunt, and a blunt filter is wrong sometimes.
The public journal says only that something was held; this log, which
never leaves the box, keeps the text, so an operator can say whether the
filter was right. Approving a held link puts its host on the live
allowlist, approving a held mention sends it back to the queue, approving
a withheld draft releases it. Rejecting confirms the filter.

Every write here is best-effort from the gate's point of view: a log that
cannot be reached must never turn a hold into a publish.

A port of the hold log in `crates/teeny-store/src/holds.rs` (Mongo's `holds`
and `holds_links`, here `guard_holds` and `guard_approved_links` in
state/hands.db) and of `crates/teeny-safety/src/review.rs`. Ids are the
table's integers rather than the Mongo log's `h-...` strings.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import logging
import sqlite3
import time
from typing import Any, Callable, Iterator

from .. import hand
from .links import parse_url

log = logging.getLogger(__name__)

# How many holds a list returns by default, and at most.
LIST_DEFAULT = 100
LIST_MAX = 500

# Where a hold is in review. `releasing` is a decision's claim while its
# effect is carried out, never a resting state: it ends approved or
# rejected, or back at pending when the release failed. One left there means
# the process stopped mid-way, and the hold is not offered again, because
# the post may be out. `released` is not written by this hand; it is kept
# open for hands/x to mark a published hold, should it choose to. `cleared`
# and `expired` are the re-screen's (rescreen.py): a hold the judge only made
# because it could not answer, asked again and found clean (the inbound item
# went back to its queue), or a draft of the account's own from such an
# outage, never sent late. `expired` is also written by the stale-hold
# expiry (`expire_stale`, issue #924), for a pending outbound link hold
# older than its days: the two are told apart by `rescreen` (the re-screen
# also sets `rescreen = 'expired'`, the expiry leaves it unset) and by the
# effect text (the re-screen's says the judge could not answer; the
# expiry's says the hold was stale, "expired: a pending ... hold older
# than N days; never posted").
STATUSES = ("pending", "releasing", "approved", "rejected", "released", "cleared", "expired")
DECISIONS = ("approved", "rejected")
# Who decided a hold: a person, or the hold reviewer's model (review.py).
DECIDERS = ("operator", "reviewer")

# What was held. `message` is somebody else's text on the way in; `draft`
# the account's own on the way out; `link` a draft that went out with its
# links cut; `prompt` a picture the account declined to draw; `task` an
# operator's ad-hoc task.
KINDS = ("message", "draft", "link", "prompt", "task")

# Where the held text was going, or coming from.
SURFACES = (
    "x",
    "telegram",
    "x_dm",
    "task",
    "chart",
    "calendar",
    "morning",
    "moon",
    "narrative",
    "article",
    "quote",
    "lore",
    # Long-form surfaces: GitHub titles, bodies and comments, Moltbook
    # posts, Reddit posts and comments (and what its inbox said to Teeny),
    # AgentMail mail. Their limits are in gate.py's LIMITS.
    "github",
    "moltbook",
    "reddit",
    "mail",
    # The memo a stranger attached to a deposit (hands/wallet inflows).
    "wallet",
    # A Hacker News comment said to Teeny (hands/hn inbox). Inbound only:
    # Teeny never writes on HN.
    "hn",
    # A RentAHuman bounty Teeny posts, a message to the person it hired, and
    # what applicants and workers say back (hands/rent).
    "rentahuman",
    # What a lookup brought back for its beat or its mind (bin/lib/lookups.py).
    # Inbound only.
    "tool",
)

DIRECTIONS = ("inbound", "outbound", "narrative", "article")

# Which check held it.
BY = ("screen", "judge", "links")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS guard_holds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at TEXT NOT NULL,
    direction TEXT NOT NULL,
    kind TEXT NOT NULL,
    context TEXT NOT NULL,
    category TEXT NOT NULL,
    reason TEXT NOT NULL,
    held_by TEXT NOT NULL,
    text TEXT NOT NULL,
    links TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    decided_at TEXT,
    note TEXT,
    effect TEXT
);
CREATE INDEX IF NOT EXISTS guard_holds_status_at ON guard_holds (status, at);
CREATE TABLE IF NOT EXISTS guard_approved_links (
    entry TEXT PRIMARY KEY,
    hold_id INTEGER,
    at TEXT NOT NULL
);
"""

# Columns added after the table first shipped, ALTERed into a table that
# predates them: when the re-screen last asked about a hold, and what came of
# it (rescreen.py's OUTCOMES).
_ADDED_COLUMNS = (("rescreened_at", "TEXT"), ("rescreen", "TEXT"))


@contextlib.contextmanager
def _store(busy_timeout_ms: int | None = None) -> Iterator[sqlite3.Connection]:
    """The store, with its schema in place. `busy_timeout_ms` shortens one
    attempt's wait on a lock held by another call (the stale-hold expiry's
    retries); unset, the store keeps `hand.db()`'s own wait."""
    conn = hand.db()
    try:
        if busy_timeout_ms is not None:
            conn.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
        conn.executescript(_SCHEMA)
        _add_columns(conn)
        yield conn
    finally:
        conn.close()


def _add_columns(conn: sqlite3.Connection) -> None:
    have = {row[1] for row in conn.execute("PRAGMA table_info(guard_holds)")}
    for name, kind in _ADDED_COLUMNS:
        if name not in have:
            try:
                conn.execute(f"ALTER TABLE guard_holds ADD COLUMN {name} {kind}")
            except sqlite3.OperationalError as exc:
                if "duplicate column" not in str(exc):
                    raise


def iso(seconds: float) -> str:
    """A moment as holds are stamped: the TypeScript service's format."""
    at = datetime.datetime.fromtimestamp(seconds, datetime.timezone.utc)
    return at.strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond // 1000:03d}Z"


def _iso_now() -> str:
    """Now, as holds are stamped (and TEENY_NOW pins it)."""
    return iso(hand.now())


def _one_of(name: str, value: Any, allowed: tuple[str, ...]) -> str:
    if value not in allowed:
        raise hand.HandError(f"{name} must be one of {', '.join(allowed)}, not {value!r}")
    return value


def _hold(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {
        "id": row["id"],
        "at": row["at"],
        "direction": row["direction"],
        "kind": row["kind"],
        "context": json.loads(row["context"]),
        "category": row["category"],
        "reason": row["reason"],
        "by": row["held_by"],
        "text": row["text"],
        "links": json.loads(row["links"]) if row["links"] is not None else None,
        "status": row["status"],
        "decided_at": row["decided_at"],
        "note": row["note"],
        "effect": row["effect"],
        "rescreened_at": row["rescreened_at"],
        "rescreen": row["rescreen"],
    }


def _select(conn: sqlite3.Connection, hold_id: int) -> dict[str, Any] | None:
    return _hold(conn.execute("SELECT * FROM guard_holds WHERE id = ?", (hold_id,)).fetchone())


# The context keys that name the item a message is (a mention's post, a
# comment, a mail, a Telegram chat and message, a GitHub thread, a deposit, a
# bounty entry). Everything else in a context describes it and may read
# differently on another scan (an HN comment's story, found or not within
# the run's read budget).
ITEM_KEYS = ("post_id", "comment_id", "message_id", "chat_id", "repo", "number", "signature", "source_id")


def _judge_failed(reason: str) -> bool:
    from .judge import failed

    return failed(reason)


def _pending_outage(conn: sqlite3.Connection, kind: str, context: dict[str, Any], text: str) -> sqlite3.Row | None:
    """The pending hold the judge made because it could not answer, on the
    same inbound message: the same surface, the same item (ITEM_KEYS; with
    none, the same surface is the item) and the same words. The judge's
    error is not compared: it carries the provider's request id, new on
    every ask (2026-11-14: an HN comment re-read every scan through a 402
    outage was held anew each time, 597 pending holds for 72 texts)."""
    item = {key: context.get(key) for key in ITEM_KEYS}
    rows = conn.execute(
        f"SELECT id, context FROM guard_holds WHERE status = 'pending' AND direction = 'inbound' AND kind = ?"
        f" AND text = ? AND {_INFRA} AND json_extract(context, '$.surface') = ? ORDER BY id",
        (kind, text, *_infra_params(), context.get("surface")),
    )
    for row in rows:
        held = json.loads(row["context"])
        if {key: held.get(key) for key in ITEM_KEYS} == item:
            return row
    return None


# The holds an inbound item already has that stand for it on a new read
# (`existing_inbound`): still to be reviewed, being decided, or confirmed by an
# operator. An approved hold is not a pass, and a cleared one was let back in
# by the re-screen: either is screened again, as before.
STANDING = ("pending", "releasing", "rejected")


def existing_inbound(kind: str, context: dict[str, Any], text: str) -> dict[str, Any] | None:
    """The hold somebody else's message already has, when it is read again:
    on the same surface, naming the same item (every ITEM_KEYS value equal,
    at least one of them set), with the same words, held on a real finding
    (not the judge failing: `_INFRA`) and still standing (STANDING). The
    oldest such hold, or None. A message that names no item is never matched:
    the same words from somebody else are another message.

    The gate returns this hold instead of screening the message again: an
    intake that reads the same comment on every poll (HN, with no
    notifications) would otherwise ask the judge again each time and, its
    answer worded afresh, write a new hold each time (2026-11-14..16: one HN
    comment held 13 times, 1049 inbound holds for 214 items)."""
    item = {key: context.get(key) for key in ITEM_KEYS}
    if all(value is None for value in item.values()):
        return None
    statuses = ",".join("?" for _ in STANDING)
    with _store() as conn:
        rows = conn.execute(
            f"SELECT * FROM guard_holds WHERE direction = 'inbound' AND kind = ? AND text = ?"
            f" AND status IN ({statuses}) AND json_extract(context, '$.surface') = ? AND NOT ({_INFRA}) ORDER BY id",
            (kind, text, *STANDING, context.get("surface"), *_infra_params()),
        )
        for row in rows:
            held = json.loads(row["context"])
            if {key: held.get(key) for key in ITEM_KEYS} == item:
                return _hold(row)
    return None


def record(
    *,
    direction: str,
    kind: str,
    context: dict[str, Any],
    category: str,
    reason: str,
    by: str,
    text: str,
    links: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Writes one hold, pending review, and returns it. Somebody else's
    message held again, for the same reason by the same check, while that
    first hold is still pending (the same context, so the same item, and the
    same words) is that hold, returned as it is: an intake that sees the item
    again must not pile up copies for the operator. So is the judge failing
    on it again while a hold from its last failure is pending, whatever the
    error said (`_pending_outage`). Another finding on the item (the judge
    failing, then a verdict) is a hold of its own, and a draft of the
    account's own is a new hold each time."""
    _one_of("direction", direction, DIRECTIONS)
    _one_of("kind", kind, KINDS)
    _one_of("by", by, BY)
    _one_of("surface", (context or {}).get("surface"), SURFACES)
    serialized = json.dumps(context, ensure_ascii=False, sort_keys=True)
    with _store() as conn, hand.transaction(conn):
        if direction == "inbound":
            same = conn.execute(
                "SELECT id FROM guard_holds WHERE status = 'pending' AND direction = ? AND kind = ? AND context = ?"
                " AND text = ? AND category = ? AND reason = ? AND held_by = ? ORDER BY id LIMIT 1",
                (direction, kind, serialized, text, category, reason, by),
            ).fetchone()
            if same is None and by == "judge" and category == "unknown" and _judge_failed(reason):
                same = _pending_outage(conn, kind, context, text)
            if same is not None:
                return _select(conn, same["id"])  # type: ignore[return-value]
        cursor = conn.execute(
            "INSERT INTO guard_holds (at, direction, kind, context, category, reason, held_by, text, links)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                _iso_now(),
                direction,
                kind,
                serialized,
                category,
                reason,
                by,
                text,
                json.dumps(links, ensure_ascii=False) if links is not None else None,
            ),
        )
        return _select(conn, cursor.lastrowid)  # type: ignore[return-value]


def get(hold_id: int) -> dict[str, Any] | None:
    with _store() as conn:
        return _select(conn, hold_id)


def list_holds(status: str | None = None, limit: int | None = None) -> list[dict[str, Any]]:
    """Newest first; `limit` defaults to LIST_DEFAULT and is held to 1..LIST_MAX."""
    limit = max(1, min(LIST_MAX, LIST_DEFAULT if limit is None else limit))
    with _store() as conn:
        if status is None:
            rows = conn.execute("SELECT * FROM guard_holds ORDER BY at DESC, id DESC LIMIT ?", (limit,))
        else:
            _one_of("status", status, STATUSES)
            rows = conn.execute(
                "SELECT * FROM guard_holds WHERE status = ? ORDER BY at DESC, id DESC LIMIT ?", (status, limit)
            )
        return [_hold(row) for row in rows]  # type: ignore[misc]


def decide(hold_id: int, decision: str, note: str | None = None, effect: str | None = None) -> dict[str, Any] | None:
    """Closes a hold; None when there is no such hold. An empty note or
    effect leaves the one already there."""
    _one_of("decision", decision, DECISIONS)
    with _store() as conn, hand.transaction(conn):
        conn.execute(
            "UPDATE guard_holds SET status = ?, decided_at = ?, note = COALESCE(?, note), effect = COALESCE(?, effect)"
            " WHERE id = ?",
            (decision, _iso_now(), note or None, effect or None, hold_id),
        )
        return _select(conn, hold_id)


def _move(hold_id: int, source: str, target: str, effect: str | None = None) -> dict[str, Any] | None:
    """Moves a hold from one status to another in one guarded update, so two
    callers cannot both see `source`; None when it is not at `source`."""
    with _store() as conn, hand.transaction(conn):
        moved = conn.execute(
            "UPDATE guard_holds SET status = ?, effect = COALESCE(?, effect) WHERE id = ? AND status = ?",
            (target, effect, hold_id, source),
        )
        return _select(conn, hold_id) if moved.rowcount else None


def claim_release(hold_id: int) -> dict[str, Any] | None:
    """Takes a pending hold for a decision, atomically: pending becomes
    releasing, and the hold is returned. None when it is not pending (another
    decision has it, or it is decided) or does not exist. Only the caller
    that gets the hold back may carry out the decision, so two approvals of
    one withheld draft publish it once."""
    return _move(hold_id, "pending", "releasing")


def unclaim_release(hold_id: int, error: str) -> dict[str, Any] | None:
    """Puts a claimed hold back to pending after its release failed, with
    the failure as its effect. None when it was not claimed."""
    return _move(hold_id, "releasing", "pending", f"release failed, still pending: {error}")


# --- the re-screen (rescreen.py) ---------------------------------------------------

# The judge's own words when it failed rather than judged (judge.py).
_INFRA = "held_by = 'judge' AND category = 'unknown' AND (reason LIKE ? OR reason = ?)"


def _infra_params() -> tuple[str, str]:
    from .judge import UNREACHABLE, UNREADABLE

    return (UNREACHABLE + "%", UNREADABLE)


def infra_holds(before: str, limit: int, inbound_keys: dict[str, str]) -> list[dict[str, Any]]:
    """Pending holds the judge made only because it could not answer, written
    before `before`, with words in them, at most `limit`: the account's own drafts (any direction
    but inbound), and inbound messages on a surface in `inbound_keys` whose
    context names the item (`inbound_keys[surface]`) to return. Never asked
    about first, then the longest ago; oldest first within each."""
    places = " OR ".join(
        "(json_extract(context, '$.surface') = ? AND json_extract(context, ?) IS NOT NULL)" for _ in inbound_keys
    )
    where = f"(direction = 'inbound' AND kind = 'message' AND ({places}))" if inbound_keys else "0"
    params: list[Any] = []
    for surface, key in inbound_keys.items():
        params += [surface, f"$.{key}"]
    with _store() as conn:
        rows = conn.execute(
            # Blank text is never asked about: the guard passes it unjudged.
            f"SELECT * FROM guard_holds WHERE status = 'pending' AND {_INFRA} AND at < ? AND trim(text, char(32, 9, 10, 13)) != ''"
            f" AND (direction != 'inbound' OR {where})"
            " ORDER BY rescreened_at IS NOT NULL, rescreened_at, at, id LIMIT ?",
            (*_infra_params(), before, *params, max(1, limit)),
        )
        return [_hold(row) for row in rows]  # type: ignore[misc]


def _rescreen_update(hold_id: int, sets: str, params: tuple[Any, ...], status: str = "pending") -> dict[str, Any] | None:
    """One guarded write of a re-screen's outcome: only to a hold still at
    `status` and still an infra hold, so an operator's decision taken while
    the judge was asked always wins. None when it no longer is."""
    with _store() as conn, hand.transaction(conn):
        moved = conn.execute(
            f"UPDATE guard_holds SET {sets}, rescreened_at = ? WHERE id = ? AND status = ? AND {_INFRA}",
            (*params, _iso_now(), hold_id, status, *_infra_params()),
        )
        return _select(conn, hold_id) if moved.rowcount else None


def note_rescreen(hold_id: int, outcome: str) -> dict[str, Any] | None:
    """The judge still failed: the hold stays as it is, asked about again later."""
    return _rescreen_update(hold_id, "rescreen = ?", (outcome,))


def reclassify(hold_id: int, category: str, reason: str, by: str) -> dict[str, Any] | None:
    """A real verdict, asked again: the hold keeps holding, now for its reason."""
    return _rescreen_update(
        hold_id, "rescreen = 'prohibited', category = ?, reason = ?, held_by = ?", (category, reason, by)
    )


def expire(hold_id: int, effect: str, claimed: bool = False) -> dict[str, Any] | None:
    """A draft held only by the judge failing: closed, never to be sent (or,
    `claimed`, a re-send the hand refused or the guard held again)."""
    return _rescreen_update(
        hold_id, "rescreen = 'expired', status = 'expired', decided_at = ?, effect = ?", (_iso_now(), effect),
        status="releasing" if claimed else "pending",
    )


def clear(hold_id: int, effect: str) -> dict[str, Any] | None:
    """A claimed hold (`claim_release`) the judge found clean on asking again,
    its item returned (`effect` says where)."""
    return _rescreen_update(
        hold_id,
        "rescreen = 'cleared', status = 'cleared', decided_at = ?, effect = ?, note = COALESCE(note, ?)",
        (_iso_now(), effect, "re-screened: the judge found it clean"),
        status="releasing",
    )


# --- expiring stale holds (issue #924) -------------------------------------------

# The only holds expiry may close: a stale outbound link hold. Any other
# category or direction is a hold only a person may decide (the hold
# reviewer is barred from them: NEVER_RELEASE), and expiry must not become a
# side door around that rule (review on #926).
EXPIRE_CATEGORIES = ("links",)
EXPIRE_DIRECTIONS = ("outbound",)

#: How long expiry waits for a store locked by another call (a judge call
#: holding it) before giving up: issue #924's 30 seconds.
EXPIRE_LOCK_RETRY_SECONDS = 30.0
#: How long one attempt waits on the lock before trying again; short, so the
#: retries above are attempts, not a few long blocks.
_EXPIRE_BUSY_TIMEOUT_MS = 500

# What a stale hold says once expired: kept in the store, with its reason,
# for audit, and never posted.
_STALE_EXPIRED = "expired: a pending {direction} {category} hold older than {days} days; never posted"


def _at_seconds(at: str) -> float | None:
    """An `at` stamp as seconds since the epoch, or None when it does not parse."""
    try:
        return datetime.datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def expire_stale(
    category: str, direction: str, older_than_days: int, dry_run: bool = False,
    retry_seconds: float = EXPIRE_LOCK_RETRY_SECONDS,
) -> dict[str, Any]:
    """Closes the pending outbound link holds older than `older_than_days`
    days, as `expired`: they are never posted, and stay in the store with
    their reason, for audit. Nothing else is touched: a hold already
    decided, one in another category or direction, or one younger than the
    cutoff stays as it is. A hold with no `at` stamp stays pending and
    counts as kept. The guarded update only moves holds still pending, so
    an operator's decision taken while this runs wins, and the whole run is
    one transaction: an interrupted run changes nothing.

    Only `links` and `outbound` are accepted, and `older_than_days` must be
    3..365. A store locked by another call is retried until `retry_seconds`
    (issue #924's 30 s), then the run fails with `hand.StoreError` and
    nothing changed; a store that cannot be written at all fails the same
    way at once.

    Returns {"expired", "kept", "oldest_kept_days", "dry_run"}: how many were
    closed, how many matching pending holds were kept and the oldest of those
    in days (0.0 when none were kept), and whether this was a dry run (which
    counts without closing any)."""
    if category not in EXPIRE_CATEGORIES:
        raise hand.HandError(f"expire only closes {', '.join(EXPIRE_CATEGORIES)} holds, not {category!r}")
    if direction not in EXPIRE_DIRECTIONS:
        raise hand.HandError(f"expire only closes {', '.join(EXPIRE_DIRECTIONS)} holds, not {direction!r}")
    if (
        not isinstance(older_than_days, int)
        or isinstance(older_than_days, bool)
        or not 3 <= older_than_days <= 365
    ):
        raise hand.HandError("older_than_days must be a whole number of 3..365")
    cutoff = iso(hand.now() - older_than_days * 86400)
    deadline = time.monotonic() + retry_seconds
    while True:
        try:
            with _store(busy_timeout_ms=_EXPIRE_BUSY_TIMEOUT_MS) as conn, hand.transaction(conn):
                kept_at = [
                    row[0]
                    for row in conn.execute(
                        "SELECT at FROM guard_holds WHERE status = 'pending' AND category = ? AND direction = ?"
                        " AND (at >= ? OR at IS NULL OR at = '')",
                        (category, direction, cutoff),
                    )
                ]
                oldest_kept_days = 0.0
                ages = [
                    (hand.now() - seconds) / 86400
                    for seconds in (_at_seconds(at) for at in kept_at)
                    if seconds is not None
                ]
                if ages:
                    oldest_kept_days = round(max(ages), 1)
                if dry_run:
                    expired = conn.execute(
                        "SELECT count(*) FROM guard_holds WHERE status = 'pending' AND category = ? AND direction = ?"
                        " AND at < ? AND at != ''",
                        (category, direction, cutoff),
                    ).fetchone()[0]
                else:
                    moved = conn.execute(
                        "UPDATE guard_holds SET status = 'expired', decided_at = ?, effect = ?"
                        " WHERE status = 'pending' AND category = ? AND direction = ? AND at < ? AND at != ''",
                        (
                            _iso_now(),
                            _STALE_EXPIRED.format(direction=direction, category=category, days=older_than_days),
                            category,
                            direction,
                            cutoff,
                        ),
                    )
                    expired = moved.rowcount
            return {"expired": expired, "kept": len(kept_at), "oldest_kept_days": oldest_kept_days, "dry_run": dry_run}
        except sqlite3.OperationalError as exc:
            if "locked" in str(exc) or "busy" in str(exc):
                if time.monotonic() < deadline:
                    time.sleep(0.1)
                    continue
                raise hand.StoreError("the guard store stayed locked; nothing was expired") from exc
            raise hand.StoreError(f"the guard store could not be written: {exc}") from exc


def counts() -> dict[str, int]:
    """How many holds are in each status. `releasing` (and `released`) are
    left out when there are none, so the counts read as they always did."""
    tally = {"pending": 0, "approved": 0, "rejected": 0}
    with _store() as conn:
        for status, total in conn.execute("SELECT status, count(*) FROM guard_holds GROUP BY status"):
            if status in STATUSES:
                tally[status] = tally.get(status, 0) + total
    return tally


def allowed_links() -> list[str]:
    """Hosts an operator approved, in allowlist spelling. The gate reads
    these alongside the built-in list, so an approval takes effect
    everywhere the gate runs."""
    with _store() as conn:
        return [row[0] for row in conn.execute("SELECT entry FROM guard_approved_links ORDER BY at, entry")]


def approved_link_rows() -> list[dict[str, Any]]:
    """The approved entries with where they came from, for the operator."""
    with _store() as conn:
        rows = conn.execute("SELECT entry, hold_id, at FROM guard_approved_links ORDER BY at, entry")
        return [dict(row) for row in rows]


def allow_link(entry: str, hold_id: int | None) -> None:
    """Allows a host (or host/path), once."""
    with _store() as conn, hand.transaction(conn):
        conn.execute(
            "INSERT OR IGNORE INTO guard_approved_links (entry, hold_id, at) VALUES (?, ?, ?)",
            (entry, hold_id, _iso_now()),
        )


# --- review -------------------------------------------------------------------


class ReviewError(hand.HandError):
    """An approval's effect failed (a release that did not publish). The hold
    goes back to pending, the failure recorded, so it can be tried again."""


def allowlist_entry_for(link: str) -> str | None:
    """A cut link as an allowlist entry: its host, with subdomains."""
    lower = link[:8].lower()
    absolute = link if lower.startswith(("http://", "https://")) else f"https://{link}"
    url = parse_url(absolute)
    return url.host if url is not None and url.host else None


Requeue = Callable[[str], bool]
Release = Callable[[dict[str, Any]], str]


def review_hold(
    hold_id: int,
    decision: str,
    note: str | None = None,
    *,
    requeue: Requeue | None = None,
    release: Release | None = None,
    refresh_links: Callable[[], None] | None = None,
    decided_by: str = "operator",
    tell: bool = True,
) -> dict[str, Any] | None:
    """Takes an operator's decision on a hold. None for an unknown id.

    `requeue(post_id)` puts an X mention back to be answered and says whether
    it was still there; `release(hold)` publishes a withheld draft and says
    where ("published on X as 99"); `refresh_links()` tells a gate in this
    process to re-read the approved links. Each is optional, and without it
    the approval is recorded and says so.

    A decision is taken once: re-deciding would re-run the effect (a second
    publish of a released draft, a second requeue), so the hold is claimed
    first, atomically, and a hold that cannot be claimed (decided, or being
    decided by a second click this instant) is answered as it stands.

    A failed effect puts the claim back, so the hold can be tried again. Once
    the effect has happened the hold is never pending again: a decision that
    cannot be written is retried once with the failure in its note, and if
    that fails too the hold stays `releasing`, visibly stuck rather than
    offered for a second publish.

    A decision on one of the account's own drafts goes back to whoever
    drafted it (`tell_drafter`), once, when this call is the one that decided
    it; `decided_by` names who did (`operator` or `reviewer`). `tell` False
    decides quietly: an operator closing a pile of stale holds at once."""
    _one_of("decision", decision, DECISIONS)
    _one_of("decided_by", decided_by, DECIDERS)
    held = claim_release(hold_id)
    if held is None:
        return get(hold_id)
    decided = _decide_claimed(held, hold_id, decision, note, requeue, release, refresh_links)
    if tell and decided is not None:
        tell_drafter(decided, decided_by)
    return decided


def _decide_claimed(
    held: dict[str, Any],
    hold_id: int,
    decision: str,
    note: str | None,
    requeue: Requeue | None,
    release: Release | None,
    refresh_links: Callable[[], None] | None,
) -> dict[str, Any] | None:
    if decision == "rejected":
        effect = "confirmed the filter"
    else:
        try:
            effect = _approve(held, requeue, release, refresh_links)
        except Exception as failure:
            try:
                unclaim_release(hold_id, str(failure))
            except Exception as error:  # noqa: BLE001 - the failure being raised matters more
                log.error("could not put failed hold %s back to pending: %s", hold_id, error)
            raise
    try:
        return decide(hold_id, decision, note, effect)
    except sqlite3.Error as first:
        log.warning("carried out the decision on hold %s but could not record it; retrying: %s", hold_id, first)
        late = f"decision recorded late: {first}"
        return decide(hold_id, decision, f"{note} ({late})" if note else late, effect)


def _approve(
    held: dict[str, Any],
    requeue: Requeue | None,
    release: Release | None,
    refresh_links: Callable[[], None] | None,
) -> str:
    kind = held["kind"]
    if kind == "link":
        hosts: list[str] = []
        for cut in held["links"] or []:
            host = allowlist_entry_for(cut["link"])
            if host and host not in hosts:
                hosts.append(host)
        if not hosts:
            return "no usable host in the cut links; nothing allowlisted"
        for host in hosts:
            allow_link(host, held["id"])
        if refresh_links is not None:
            refresh_links()
        return f"allowlisted {', '.join(hosts)}"
    if kind == "message":
        context = held["context"]
        post_id = context.get("post_id") or context.get("postId")
        if context.get("surface") != "x" or not post_id:
            return "recorded; a held chat message cannot be answered after the fact"
        if requeue is None:
            return "recorded; no queue to return it to"
        return "requeued to be answered" if requeue(str(post_id)) else "recorded; the mention is no longer in the queue"
    if kind == "draft":
        # A release that fails raises, and the hold goes back to pending:
        # marking it approved with a failure note would be a decision that
        # did nothing, dressed as one that did.
        if release is None:
            return "recorded; nothing here can publish it"
        return release(held)
    return "recorded"


# --- telling the drafter ---------------------------------------------------------

# The inbox surface (stimuli.SURFACES) a draft held on a guard surface goes
# back to: where the beat or the mind that wrote it reads. A surface the inbox
# has no name for (a chart, a lore beat, an operator task) goes to `hand`,
# beside the beat's own outcomes.
_INBOX_SURFACES = {"x": "x", "x_dm": "x", "github": "gh", "moltbook": "moltbook", "reddit": "reddit",
                   "mail": "mail", "telegram": "telegram", "rentahuman": "rent"}
# The longest note carried back.
_NOTE_CHARS = 500


def draft_ref(context: dict[str, Any]) -> str | None:
    """What a held draft was for, as the inbox's refs read: `owner/repo#n` for a
    GitHub thread (`owner/repo:page` for a diary page, `owner/repo@branch` for a
    pull request not opened yet), `chat:message` on Telegram, else the item it
    answered or was anchored on. None when the context names nothing."""
    def text(key: str) -> str | None:
        value = context.get(key)
        return str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value) else None

    repo = text("repo")
    if repo:
        number = context.get("number")
        if isinstance(number, int) and not isinstance(number, bool):
            return f"{repo}#{number}"
        for key, sep in (("page", ":"), ("head", "@")):
            if text(key):
                return f"{repo}{sep}{text(key)}"
        return repo
    if text("chat_id") and text("reply_to"):
        return f"{text('chat_id')}:{text('reply_to')}"
    for key in ("parent_id", "comment_id", "post_id", "message_id", "conversation_id", "chat_id", "anchor"):
        if text(key):
            return text(key)
    return None


def _outcome_text(hold: dict[str, Any], who: str, ref: str | None) -> str:
    context = hold["context"]
    what = context.get("post_kind") or context.get("kind") or hold["kind"]
    if what in ("link", "draft"):
        what = "draft"
    text = f"hold #{hold['id']}: your {context.get('surface')} {what}"
    text += f" ({ref})" if ref else ""
    text += f", held by the guard ({hold['category']}), was {hold['status']} by {who}"
    effect = hold.get("effect") or ""
    if hold["status"] == "approved":
        if hold["kind"] == "link":
            text += (f": {effect}. The draft was refused when its links were cut, so nothing went out;"
                     " send it again if it still matters")
        elif effect.startswith("published"):
            text += f", and it went out: {effect}"
        else:
            text += f". Your words were fine, but nothing sent them ({effect}); send them again if they still matter"
    else:
        text += ". It stays unsent"
        if hold["kind"] == "link":
            text += ", and its links stay off the allowlist"
    text += "."
    note = (hold.get("note") or "").strip()
    if note:
        text += " Their note: " + (note if len(note) <= _NOTE_CHARS else note[:_NOTE_CHARS].rstrip() + " [...cut]")
    return text


def tell_drafter(hold: dict[str, Any], decided_by: str = "operator") -> bool:
    """Puts a decided hold of the account's own back in the inbox, on the
    surface its draft was for: a `<surface> · hold` stimulus, ref
    `hold:<id>`, shaped as the beat's `hand · outcome` (a line of text, and
    `hold`, `ref`, `decision`, `note`, `effect`, `category` in its details),
    so the beat or the mind that wrote it learns whether its held words were
    fine. Never the held text: only what was decided about it. An inbound
    hold (somebody else's message) is nobody's draft and adds nothing; nor
    does a hold still undecided. Best-effort: False, logged, when the inbox
    cannot be written, because the decision is already taken."""
    if hold.get("direction") == "inbound" or hold.get("status") not in DECISIONS:
        return False
    from .. import stimuli

    context = hold.get("context") or {}
    who = "the hold reviewer" if decided_by == "reviewer" else "the operator"
    ref = draft_ref(context)
    payload: dict[str, Any] = {"hold": hold["id"], "decision": hold["status"], "decided_by": decided_by,
                               "category": hold["category"], "kind": hold["kind"]}
    for key, value in (("ref", ref), ("note", hold.get("note")), ("effect", hold.get("effect"))):
        if value:
            payload[key] = value if key != "note" or len(value) <= _NOTE_CHARS else value[:_NOTE_CHARS]
    try:
        return stimuli.add(_INBOX_SURFACES.get(context.get("surface"), "hand"), "hold", f"hold:{hold['id']}",
                           _outcome_text(hold, who, ref), payload=payload)
    except Exception as error:  # noqa: BLE001 - the decision stands either way
        log.warning("could not tell the drafter of hold %s about its decision: %s", hold["id"], error)
        return False
