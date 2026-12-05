"""DMs on X: what people write to the account privately, and its answers.

X's DMs are encrypted (XChat, xchat.py). They come in two ways:

- X's webhook pushes each `chat.received` as ciphertext (webhook.py). The
  xhook container holds no keys and reaches no judge, so it only queues the
  payload in `x_dm_inbox` (`queue_webhook`).
- `ingest --poll` (and an ingest due a poll, X_DM_POLL_HOURS, 24 by default)
  reads each conversation's newest events from the X Chat API, for whatever
  the webhook missed. Reads are billed per event, so this stays rare.

`ingest` decrypts what came in, drops anything whose signature does not
verify, and screens each message with the inbound guard (surface `x_dm`).
Each message is a row in `x_dm_messages`, keyed by its event id:

  pending   waiting for its conversation's thread to answer it
  held      the inbound guard held it; nothing answers it
  skipped   a group conversation (DMs are one to one here)
  answered  its thread replied
  passed    its thread chose not to answer
  handed    its thread handed it to the mind (a `x · dm-handoff` stimulus)
  failed    the thread's turn or its reply failed; the next run tries again

Every DM conversation is its own locked-down thread: bin/lib/x_dms.py takes
the `pending` messages of one conversation (`pending`), runs one turn of the
tool-less `teeny-dm` agent in that conversation's session, and carries its
answer out here (`send`, `mark`).

`send` is the only way a DM goes out:
- Never cold: only into a conversation the other person wrote in, within
  X_DM_REPLY_WINDOW_DAYS (7) of their last message.
- `reply_to`, when given, is a message read in that conversation and not one
  the guard held.
- The guard checks every word (surface `x_dm`).
- At most X_DM_MAX_PER_DAY (40, UTC day) and X_DM_MAX_PER_CONVERSATION_HOUR
  (6) in one conversation in the last hour.
- Under DRY_RUN nothing is encrypted or sent; the answer is `would_send`.

The text of a message is kept for the thread to read; the account's keys
never leave xchat.py.
"""

from __future__ import annotations

import re
import sqlite3
import sys
from typing import Any, Iterable, Mapping

from .. import hand
from . import cache, credit, oauth2, xchat
from .client import XApi, XError, XPaused, check_paused

try:
    from ..guard.gate import check_fields
except ImportError:  # the guard hand is not installed: nothing is sent

    def check_fields(fields: Mapping[str, str], **_: Any) -> Any:
        raise hand.HandError("the content guard (hands/guard) is not installed, so nothing can be sent")


STATUSES = ("pending", "held", "skipped", "answered", "passed", "handed", "failed")
#: What a thread's answer may set (`mark`).
OUTCOMES = ("answered", "passed", "handed", "failed")
TEXT_CHARS = 4000
DEFAULT_MAX_PER_DAY = 40
DEFAULT_MAX_PER_CONVERSATION_HOUR = 6
DEFAULT_REPLY_WINDOW_DAYS = 7
DEFAULT_POLL_HOURS = 24
#: Events read per conversation on a poll.
POLL_EVENTS = 10

SCHEMA = """
CREATE TABLE IF NOT EXISTS x_dm_inbox (
    uuid            TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    sender_id       TEXT,
    encoded_event   TEXT NOT NULL,
    key_event       TEXT,
    at              REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS x_dm_key_events (
    conversation_id TEXT NOT NULL,
    event           TEXT NOT NULL,
    at              REAL NOT NULL,
    PRIMARY KEY (conversation_id, event)
);
CREATE TABLE IF NOT EXISTS x_dm_conversations (
    conversation_id TEXT PRIMARY KEY,
    participant_id  TEXT NOT NULL,
    handle          TEXT,
    first_seen      REAL NOT NULL,
    last_inbound_at REAL
);
CREATE TABLE IF NOT EXISTS x_dm_messages (
    event_id        TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    sender_id       TEXT NOT NULL,
    sequence_id     TEXT,
    encoded         TEXT,
    text            TEXT NOT NULL,
    status          TEXT NOT NULL,
    note            TEXT,
    hold_id         INTEGER,
    sent_at         REAL,
    seen_at         REAL NOT NULL,
    updated_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS x_dm_messages_conversation ON x_dm_messages (conversation_id, status);
CREATE TABLE IF NOT EXISTS x_dm_sent (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    at              REAL NOT NULL,
    conversation_id TEXT NOT NULL,
    message_id      TEXT,
    reply_to        TEXT,
    text            TEXT NOT NULL,
    via             TEXT NOT NULL,
    echoed          INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS x_dm_sent_at ON x_dm_sent (at);
CREATE TABLE IF NOT EXISTS x_dm_polls (
    name TEXT PRIMARY KEY,
    at   REAL NOT NULL
);
"""

Json = dict[str, Any]


def db() -> sqlite3.Connection:
    return hand.open_db(SCHEMA)


def _screen(text: str, context: Mapping[str, Any]) -> Any:
    """The inbound guard's verdict (imported by name, so a test can stand in)."""
    from ..guard.gate import inbound

    return inbound(text, surface="x_dm", context=dict(context))


def _awaiting(conversation_id: str) -> int | None:
    """The delivery waiting for this conversation's next DM (deliveries/vault.py)."""
    from ..deliveries import vault

    return vault.awaiting(conversation_id)


def _taken(event_id: str) -> bool:
    from ..deliveries import vault

    return vault.taken(event_id)


def _seal(delivery: int, text: str, handle: str | None, cid: str, event_id: str) -> tuple[str, None, Json | None]:
    """Hands an answer to the vault. Returns the text the row keeps (a mark,
    never the answer), no ciphertext, and the stimulus for the mind, or None
    when it could not be sealed: then nothing of it is kept anywhere."""
    from ..deliveries import vault

    who = handle or "they"
    try:
        took = vault.take(delivery, text, event_id)
    except Exception as exc:  # noqa: BLE001 - whatever went wrong, the answer is kept nowhere
        why = exc.reason if isinstance(exc, hand.Refused) else (str(exc) if isinstance(exc, hand.HandError)
                                                               else type(exc).__name__)
        print(f"x dms: delivery #{delivery} could not be sealed: {why}", file=sys.stderr)
        return (f"[withheld: an answer for delivery #{delivery} that could not be sealed]", None,
                {"ref": f"delivery:{delivery}:{event_id}", "failed": True,
                 "text": f"{who}'s answer for delivery #{delivery} could not be sealed ({why}); nothing of it was kept."
                         " The ask is still open: if it was too long, ask them to send it shorter",
                 "payload": {"delivery": delivery, "conversation_id": cid, "status": "failed"}})
    if took["status"] == "cancelled":
        mark = f"[they said cancel: delivery #{delivery} is closed, nothing kept]"
        said = f"{who} cancelled delivery #{delivery} in the DM; nothing was kept"
    else:
        mark = f"[sealed: where to send it, for delivery #{delivery}. On file; no one here can read it]"
        said = (f"{who} sent where to send it for delivery #{delivery} ({took['lines']} line(s), sealed; you never"
                f" see it). Link it to the rent job with link_delivery, then put {{{{delivery:{delivery}}}}} in your"
                f" rent_message to the person hired")
    return mark, None, {"ref": f"delivery:{delivery}:{event_id}", "text": said,
                        "payload": {"delivery": delivery, "conversation_id": cid, "status": took["status"]}}


def _tell_mind(told: Json) -> None:
    from .. import stimuli

    stimuli.add("x", "dm-delivery", told["ref"], told["text"], payload=told["payload"])


def _me(api: XApi, token: str) -> str:
    known = hand.setting("X_BOT_USER_ID")
    if known:
        return str(known)
    data = api.call("GET", "/2/users/me", token=token).get("data")
    if not isinstance(data, Mapping) or not data.get("id"):
        raise hand.HandError("X did not say who the account is")
    return str(data["id"])


def _public_keys(api: XApi, token: str, user_ids: Iterable[str]) -> Json:
    out: Json = {}
    for user_id in user_ids:
        got = api.call("GET", f"/2/users/{user_id}/public_keys",
                       query=[("public_key.fields", xchat.PUBLIC_KEY_FIELDS)], token=token)
        out[str(user_id)] = got.get("data") or []
    return out


def _conversation_id(raw: Any) -> str:
    return xchat.path_id(str(raw or "").strip())


def _participant(conversation_id: str, me: str) -> str | None:
    """The other person in a one-to-one conversation (`<a>-<b>`); None for a
    group (`g…`) or anything else."""
    parts = conversation_id.split("-")
    if len(parts) != 2 or not all(p.isdigit() for p in parts):
        return None
    others = [p for p in parts if p != me]
    return others[0] if len(others) == 1 else None


def _handles(api: XApi, user_ids: list[str]) -> dict[str, str]:
    """`@handle` per user id, from the 24-hour user cache; a lookup that fails
    leaves the id."""
    try:
        users = cache.reads(api).users_by_ids(user_ids)
    except hand.HandError:
        return {}
    return {str(u.get("id")): "@" + str(u["username"]) for u in users if isinstance(u, Mapping) and u.get("username")}


# --- in: the webhook's queue -------------------------------------------------------------

def from_delivery(delivery: Any) -> list[Json]:
    """The `chat.received` events in one X Activity delivery, as queue rows:
    {uuid, conversation_id, sender_id, encoded_event, key_event}."""
    items = delivery if isinstance(delivery, list) else [delivery]
    out = []
    for item in items:
        data = item.get("data") if isinstance(item, Mapping) else None
        if not isinstance(data, Mapping) or data.get("event_type") != "chat.received":
            continue
        payload = data.get("payload")
        if not isinstance(payload, Mapping) or not isinstance(payload.get("encoded_event"), str):
            continue
        uuid = data.get("event_uuid") or payload.get("event_uuid")
        conversation = _conversation_id(payload.get("conversation_id"))
        if not uuid or not conversation:
            continue
        key_event = payload.get("conversation_key_change_event")
        out.append({"uuid": str(uuid), "conversation_id": conversation, "sender_id": str(payload.get("sender_id") or ""),
                    "encoded_event": payload["encoded_event"], "key_event": key_event if isinstance(key_event, str) else None})
    return out


def queue_webhook(rows: list[Json]) -> int:
    """Queues ciphertext for the next ingest. No keys, no judge, no lock:
    one INSERT OR IGNORE per event uuid, so X's retry of a delivery is one row."""
    conn = db()
    try:
        added = 0
        with hand.transaction(conn):
            for row in rows:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO x_dm_inbox (uuid, conversation_id, sender_id, encoded_event, key_event, at)"
                    " VALUES (?,?,?,?,?,?)",
                    (row["uuid"], row["conversation_id"], row.get("sender_id"), row["encoded_event"],
                     row.get("key_event"), hand.now()))
                added += cur.rowcount
        return added
    finally:
        conn.close()


# --- in: decrypt, screen, store ----------------------------------------------------------

def _keep_key_events(conn: sqlite3.Connection, conversation_id: str, events: Iterable[Any]) -> None:
    for event in events:
        if isinstance(event, str) and event:
            conn.execute("INSERT OR IGNORE INTO x_dm_key_events (conversation_id, event, at) VALUES (?,?,?)",
                         (conversation_id, event, hand.now()))


def key_events(conn: sqlite3.Connection, conversation_id: str) -> list[str]:
    return [r["event"] for r in conn.execute(
        "SELECT event FROM x_dm_key_events WHERE conversation_id = ? ORDER BY at", (conversation_id,))]


def _poll_due(conn: sqlite3.Connection) -> bool:
    hours = hand.number("X_DM_POLL_HOURS", DEFAULT_POLL_HOURS, 0, 24 * 7)
    if hours == 0:
        return False
    row = conn.execute("SELECT at FROM x_dm_polls WHERE name = 'events'").fetchone()
    return row is None or row["at"] <= hand.now() - hours * 3600


def _poll(api: XApi, token: str) -> tuple[dict[str, list[str]], dict[str, list[Any]]]:
    """Each conversation's newest events, for what the webhook missed, and its
    key events. It only reads from X: it holds no database transaction while
    it waits on the network (the caller stores what it returns)."""
    out: dict[str, list[str]] = {}
    keys: dict[str, list[Any]] = {}
    listing = api.call("GET", "/2/chat/conversations", query=[("max_results", "100")], token=token)
    for conversation in listing.get("data") or []:
        cid = _conversation_id(conversation.get("id") if isinstance(conversation, Mapping) else None)
        if not cid or conversation.get("type") not in (None, "direct"):
            continue
        page = api.call("GET", f"/2/chat/conversations/{cid}/events",
                        query=[("max_results", str(POLL_EVENTS))], token=token)
        meta = page.get("meta") if isinstance(page.get("meta"), Mapping) else {}
        keys[cid] = list(meta.get("conversation_key_events") or [])
        out[cid] = [e["encoded_event"] for e in page.get("data") or []
                    if isinstance(e, Mapping) and isinstance(e.get("encoded_event"), str)]
    return out, keys


def ingest(poll: bool = False, api: XApi | None = None, session: xchat.Session | None = None,
           post: oauth2.Post | None = None) -> Json:
    """Decrypts what came in, screens it, and leaves each new message
    `pending` (or `held`) for its conversation's thread. Never sends."""
    with hand.lock("x-dms-ingest", timeout=120):
        conn = db()
        inbox = conn.execute("SELECT * FROM x_dm_inbox ORDER BY at").fetchall()
        polling = poll or _poll_due(conn)
        if not inbox and not polling:
            return {"read": 0, "new": {}}
        api = api or XApi.from_settings()
        token = oauth2.access_token(post)
        me = _me(api, token)
        unread: list[XPaused] = []

        def keys(ids: list[str]) -> Json:
            try:
                return _public_keys(api, token, ids)
            except XPaused as why:
                unread.append(why)  # the SDK may swallow it and drop the message
                raise

        session = session or xchat.Session(me, keys)
        batches: dict[str, list[str]] = {}
        with hand.transaction(conn):
            for row in inbox:
                if row["key_event"]:
                    _keep_key_events(conn, row["conversation_id"], [row["key_event"]])
                batches.setdefault(row["conversation_id"], []).append(row["encoded_event"])
        if polling:
            polled, polled_keys = _poll(api, token)
            with hand.transaction(conn):
                for cid, events in polled.items():
                    _keep_key_events(conn, cid, polled_keys.get(cid) or [])
                    batches.setdefault(cid, []).extend(events)
        counts = {s: 0 for s in STATUSES}
        fresh: list[tuple[str, Json]] = []
        seen_events: set[str] = set()
        for cid, events in batches.items():
            for message in session.decrypt(key_events(conn, cid), events):
                if message["sender_id"] == me:
                    continue
                if conn.execute("SELECT 1 FROM x_dm_messages WHERE event_id = ?", (message["id"],)).fetchone():
                    continue
                if message["id"] in seen_events:  # the inbox and the poll can both carry it
                    continue
                seen_events.add(message["id"])
                fresh.append((_conversation_id(message["conversation_id"]) or cid, message))
        if unread:
            raise unread[0]  # a key could not be fetched: the inbox stays as it is for the next run
        handles = _handles(api, sorted({m["sender_id"] for _, m in fresh}))
        if polling:
            # Only now is the poll done: a poll-only event has no inbox row, so a
            # pause that stopped this run before here must leave the poll due.
            conn.execute("INSERT INTO x_dm_polls (name, at) VALUES ('events', ?)"
                         " ON CONFLICT(name) DO UPDATE SET at = excluded.at", (hand.now(),))
        for cid, message in fresh:
            participant = _participant(cid, me)
            status, note, hold_id = None, None, None
            text, encoded, told = message["text"], message.get("encoded"), None
            if participant is None:
                status, note = "skipped", "a group conversation"
            elif _taken(message["id"]):
                # A replay of an answer the vault already holds: never screened or kept as a message.
                text, encoded = "[a replay of an answer already sealed in the vault]", None
                status, note = "skipped", "already sealed"
            elif (delivery := _awaiting(cid)) is not None:
                # An answer to "where should it go": sealed before the guard
                # or the thread could read it, and the row keeps only a mark.
                text, encoded, told = _seal(delivery, message["text"], handles.get(participant), cid, message["id"])
                if told.get("failed"):
                    status, note = "held", f"delivery #{delivery} could not be sealed"
            else:
                verdict = _screen(message["text"], {"conversation_id": cid, "event_id": message["id"]})
                if verdict.kind != "allow":
                    status, note, hold_id = "held", verdict.reason, verdict.hold_id
            status = status or "pending"
            now = hand.now()
            sent_at = message["created_at_msec"] / 1000 if isinstance(message.get("created_at_msec"), (int, float)) else None
            with hand.transaction(conn):
                if participant is not None:
                    conn.execute(
                        "INSERT INTO x_dm_conversations (conversation_id, participant_id, handle, first_seen, last_inbound_at)"
                        " VALUES (?,?,?,?,?) ON CONFLICT(conversation_id) DO UPDATE SET"
                        " handle = COALESCE(excluded.handle, handle), last_inbound_at = max(COALESCE(last_inbound_at, 0), excluded.last_inbound_at)",
                        (cid, participant, handles.get(participant), now, sent_at or now))
                conn.execute(
                    "INSERT OR IGNORE INTO x_dm_messages (event_id, conversation_id, sender_id, sequence_id, encoded, text,"
                    " status, note, hold_id, sent_at, seen_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (message["id"], cid, message["sender_id"], message["sequence_id"], encoded,
                     text[:TEXT_CHARS], status, note, hold_id, sent_at, now, now))
            if told is not None:
                _tell_mind(told)
            counts[status] += 1
        if inbox:
            with hand.transaction(conn):
                conn.executemany("DELETE FROM x_dm_inbox WHERE uuid = ?", [(r["uuid"],) for r in inbox])
        return {"read": sum(len(e) for e in batches.values()), "polled": polling,
                "new": {s: n for s, n in counts.items() if n}}


# --- the threads' side -------------------------------------------------------------------

def pending(limit: int = 5) -> Json:
    """The conversations with messages waiting for their thread, the longest
    waiting first: each with its new messages, oldest first, and what the
    account said there from elsewhere (the mind's `reply_x_dm`) since."""
    at = None if hand.dry_run() else credit.paused()
    if at is not None:
        # No thread is asked for an answer X would not take: they wait, whole.
        return {"conversations": [], "paused": XPaused(at).detail}
    conn = db()
    rows = conn.execute(
        "SELECT conversation_id, MIN(seen_at) AS since FROM x_dm_messages WHERE status IN ('pending', 'failed')"
        " GROUP BY conversation_id ORDER BY since LIMIT ?", (limit,)).fetchall()
    out = []
    for row in rows:
        cid = row["conversation_id"]
        conversation = conn.execute("SELECT * FROM x_dm_conversations WHERE conversation_id = ?", (cid,)).fetchone()
        messages = conn.execute(
            "SELECT event_id, text, sent_at FROM x_dm_messages WHERE conversation_id = ? AND status IN ('pending', 'failed')"
            " ORDER BY CAST(sequence_id AS INTEGER), seen_at", (cid,)).fetchall()
        elsewhere = conn.execute(
            "SELECT id, text, at FROM x_dm_sent WHERE conversation_id = ? AND via = 'mind' AND echoed = 0 ORDER BY at",
            (cid,)).fetchall()
        participant = conversation["participant_id"] if conversation else None
        out.append({
            "conversation_id": cid,
            "who": (conversation["handle"] if conversation else None) or f"user {participant}",
            "participant_id": participant,
            "messages": [{"id": m["event_id"], "text": m["text"], "at": m["sent_at"]} for m in messages],
            "elsewhere": [{"id": e["id"], "text": e["text"], "at": e["at"]} for e in elsewhere],
        })
    return {"conversations": out}


def mark(body: Any) -> Json:
    """What became of a conversation's messages after its thread's turn:
    {conversation_id, event_ids, status, note?, echoed?: [sent ids]}."""
    if not isinstance(body, Mapping):
        raise hand.HandError("stdin must be a JSON object with conversation_id, event_ids and status")
    cid, status = _conversation_id(body.get("conversation_id")), body.get("status")
    ids = body.get("event_ids")
    if not cid or status not in OUTCOMES or not isinstance(ids, list):
        raise hand.HandError(f"mark takes conversation_id, event_ids (a list) and status ({', '.join(OUTCOMES)})")
    note = body.get("note")
    note = str(note)[:300] if note else None
    conn = db()
    with hand.transaction(conn):
        changed = 0
        for event_id in ids:
            changed += conn.execute(
                "UPDATE x_dm_messages SET status = ?, note = ?, updated_at = ? WHERE event_id = ? AND conversation_id = ?"
                " AND status IN ('pending', 'failed')",
                (status, note, hand.now(), str(event_id), cid)).rowcount
        echoed = []
        for i in body.get("echoed") if isinstance(body.get("echoed"), list) else []:
            if isinstance(i, int) and not isinstance(i, bool) and 0 < i <= 2**63 - 1:
                echoed.append(i)
            elif isinstance(i, str) and i.isascii() and i.isdigit() and len(i) <= 19 and 0 < int(i) <= 2**63 - 1:
                echoed.append(int(i))
        for sent_id in echoed:
            conn.execute("UPDATE x_dm_sent SET echoed = 1 WHERE id = ? AND conversation_id = ?", (sent_id, cid))
    return {"conversation_id": cid, "marked": changed, "status": status}


def messages(status: str | None = None, limit: int = 50) -> Json:
    """The DM queue, newest first, without the text (`pending` shows that)."""
    query, params = "SELECT event_id, conversation_id, sender_id, status, note, seen_at FROM x_dm_messages", ()
    if status:
        if status not in STATUSES:
            raise hand.HandError(f"status must be one of {', '.join(STATUSES)}")
        query, params = query + " WHERE status = ?", (status,)
    rows = db().execute(query + " ORDER BY seen_at DESC LIMIT ?", (*params, limit)).fetchall()
    return {"messages": [{k: r[k] for k in r.keys() if r[k] is not None} for r in rows]}


# --- out ---------------------------------------------------------------------------------

def _guarded(text: str, context: Mapping[str, Any]) -> str:
    verdict = check_fields({"text": text}, surface="x_dm", kind="dm", context=dict(context))
    if verdict.kind == "allow" and isinstance(verdict.fields, dict) and set(verdict.fields) == {"text"}:
        return verdict.fields["text"]
    if verdict.kind == "hold":
        raise hand.Refused("held", category=verdict.category, hold_id=verdict.hold_id, field=verdict.field)
    if verdict.kind == "refuse":
        raise hand.Refused(verdict.reason, rewrite=True, field=verdict.field)
    raise hand.HandError(f"the guard answered {verdict.kind!r}, which hands/x does not send a DM on")


#: A DM asking where to send something. Only the vault may take that answer,
#: so such a DM goes out only while a delivery is asking in that conversation
#: (deliveries/vault.py); otherwise the reply would reach the thread unsealed.
#: Wallet, contract, email and other non-postal addresses are left alone.
_ADDRESS_ASK = re.compile(
    r"\b(?:home|postal|mailing|shipping|delivery|street|physical|house)\s+address(?:es)?\b"
    r"|(?<!wallet )(?<!contract )(?<!token )(?<!email )(?<!e-mail )(?<!ip )(?<!web )(?<!public )(?<!deposit )"
    r"(?<!sol )(?<!eth )(?<!btc )(?<!evm )\byour\s+address\b"
    r"|\bwhere\s+(?:should|can|do|would|shall)\s+(?:i|we|you\s+(?:like|want)\s+(?:me|us)\s+to)\s+(?:send|ship|deliver|mail|post)\b"
    r"|\bwhere\s+(?:to|it\s+should|should\s+it)\s+(?:send|ship|deliver|go)\b"
    r"|\b(?:zip|postal|post)\s*code\b",
    re.IGNORECASE)


def asks_for_address(text: str) -> bool:
    return bool(_ADDRESS_ASK.search(" ".join(text.split())))


def send(body: Any, api: XApi | None = None, session: xchat.Session | None = None,
         post: oauth2.Post | None = None) -> Json:
    """One DM, into a conversation the other person started:
    {conversation_id, text, reply_to?, via?}. `via` is who wrote it, the
    conversation's own thread (`thread`) or the mind (`mind`, the default),
    so the thread hears what was said from elsewhere."""
    if not isinstance(body, Mapping):
        raise hand.HandError("stdin must be a JSON object with conversation_id and text")
    unknown = sorted(set(body) - {"conversation_id", "text", "reply_to", "via"})
    if unknown:
        raise hand.HandError(f"unknown field(s) in the body: {', '.join(unknown)}")
    cid = _conversation_id(body.get("conversation_id"))
    raw, reply_to = body.get("text"), body.get("reply_to")
    reply_to = str(reply_to).strip() if reply_to not in (None, "") else None
    via = body.get("via") or "mind"
    if not cid:
        raise hand.HandError('"conversation_id" is required')
    if not isinstance(raw, str) or not raw.strip():
        raise hand.HandError('"text" must be a non-empty string')
    if via not in ("thread", "mind"):
        raise hand.HandError('"via" is "thread" or "mind"')
    conn = db()
    conversation = conn.execute("SELECT * FROM x_dm_conversations WHERE conversation_id = ?", (cid,)).fetchone()
    if conversation is None or not conversation["last_inbound_at"]:
        raise hand.Refused("Teeny only answers DMs people sent it; never cold", rule="unknown_conversation")
    days = hand.number("X_DM_REPLY_WINDOW_DAYS", DEFAULT_REPLY_WINDOW_DAYS, 1, 30)
    if conversation["last_inbound_at"] < hand.now() - days * 86400:
        raise hand.Refused(f"their last message is over {days} day(s) old; wait for them to write again",
                           rule="stale_conversation")
    quoted = None
    if reply_to is not None:
        row = conn.execute("SELECT status, encoded FROM x_dm_messages WHERE event_id = ? AND conversation_id = ?",
                           (reply_to, cid)).fetchone()
        if row is None:
            raise hand.Refused("reply_to is not a message Teeny read in that conversation", rule="unknown_message")
        if row["status"] == "held":
            raise hand.Refused("the inbound guard held that message; nothing answers it", rule="held")
        quoted = row["encoded"]
    asks = asks_for_address(raw)

    def _check_ask_is_sealed() -> None:
        if asks and _awaiting(cid) is None:
            raise hand.Refused("this asks where to send something, but no delivery is open in that conversation, so"
                               " their answer would not be sealed", rule="unsealed_ask",
                               next='{"do": "open_delivery", "conversation_id": "<id>", "for": "<what>"} first, then ask')

    _check_ask_is_sealed()
    check_paused()
    text = _guarded(raw, {"conversation_id": cid, "reply_to": reply_to})
    with hand.lock("x-dm-send"):
        cap = hand.number("X_DM_MAX_PER_DAY", DEFAULT_MAX_PER_DAY, 0, 500)
        if conn.execute("SELECT count(*) FROM x_dm_sent WHERE at >= ?", (hand.day_start(),)).fetchone()[0] >= cap:
            raise hand.Refused(f"today's {cap} DM(s) are spent (UTC)", rule="daily_cap")
        per_conversation = hand.number("X_DM_MAX_PER_CONVERSATION_HOUR", DEFAULT_MAX_PER_CONVERSATION_HOUR, 0, 60)
        recent = conn.execute("SELECT count(*) FROM x_dm_sent WHERE conversation_id = ? AND at >= ?",
                              (cid, hand.now() - 3600)).fetchone()[0]
        if recent >= per_conversation:
            raise hand.Refused(f"already {recent} DM(s) in that conversation this hour; let them answer",
                               rule="conversation_rate")
        if hand.dry_run():
            return {"dry_run": True, "would_send": {"conversation_id": cid, "reply_to": reply_to, "text": text}}
        api = api or XApi.from_settings()
        token = oauth2.access_token(post)
        session = session or xchat.Session(_me(api, token), lambda ids: _public_keys(api, token, ids))
        request = session.reply(cid, text, quoted, key_events(conn, cid))
        _check_ask_is_sealed()  # the delivery's window may have closed during setup
        try:
            api.call("POST", f"/2/chat/conversations/{xchat.path_id(cid)}/messages", body=request, token=token)
        except XError as error:
            if error.status == 429:
                raise hand.Refused("X says slow down (429); nothing was retried", rule="rate_limit") from None
            raise
        try:
            with hand.transaction(conn):
                cur = conn.execute(
                    "INSERT INTO x_dm_sent (at, conversation_id, message_id, reply_to, text, via) VALUES (?,?,?,?,?,?)",
                    (hand.now(), cid, request["message_id"], reply_to, text, via))
                sent_id = cur.lastrowid
        except Exception as exc:  # noqa: BLE001 - the DM went; say so
            print(f"hands/x: DM sent but could not record it: {type(exc).__name__}", file=sys.stderr)
            sent_id = None
    return {"sent": cid, "message_id": request["message_id"], "reply_to": reply_to, "id": sent_id}
