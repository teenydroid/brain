"""Where to send a thing, kept sealed (docs/hands.md, "deliveries").

When Teeny gets something made for a person (a cake through RentAHuman), it
needs their address, and no model may ever read it: not the mind, not a DM
thread, not the guard's judge, not memory, a diary or a log. So:

1. The mind opens a delivery for an X DM conversation the person started
   (`open`, the `open_delivery` intent), then asks them there, in one
   message, where to send it (`reply_x_dm`).
2. While the delivery is `asking`, that person's next DM in that
   conversation never reaches the guard or a thread: hands/x hands it here
   (`take`, from x/dms.py), it is sealed, and the DM's row reads
   `[sealed: delivery #N]`. The mind hears only that it arrived and how many
   lines it has. A DM that says "cancel" closes the delivery instead.
3. The mind ties the delivery to the rent job (`link`, `link_delivery`) and,
   once someone is hired, writes `{{delivery:N}}` in its `rent_message`.
   hands/rent puts the address in place of the placeholder after its guard,
   and only for the hired person of the job the delivery is linked to
   (`address_for`). Nothing else ever opens it.
4. `purge` wipes an address once its job is paid or over, or 30 days after
   it came (DELIVERY_KEEP_DAYS), and expires an ask nobody answered.

The vault is state/deliveries.db (mode 600), each address sealed with
AES-256-GCM under DELIVERIES_KEY from secrets/deliveries.env (32 random
bytes, base64), the delivery's number as associated data.
"""

from __future__ import annotations

import base64
import os
import re
import sqlite3
from pathlib import Path
from typing import Any, Mapping

from .. import hand

KEY_FILE = "deliveries.env"
KEY_NAME = "DELIVERIES_KEY"
STATUSES = ("asking", "sealed", "cancelled", "purged")
DEFAULT_PER_DAY = 2
DEFAULT_KEEP_DAYS = 30
#: An ask nobody answered in this long is let go.
ASK_HOURS = 72
MAX_ADDRESS_CHARS = 1000
MAX_FOR_CHARS = 200
#: What a person writes to back out of being asked.
CANCEL_WORDS = ("cancel", "stop", "never mind", "nevermind", "no thanks")
#: A rent job in one of these is over: its address is no longer needed.
JOB_OVER = ("paid", "rejected", "cancelled")
#: A rent job in one of these has a hired person to write to.
JOB_HIRED = ("hired", "submitted")
PLACEHOLDER = re.compile(r"\{\{delivery:(\d{1,9})\}\}")

SCHEMA = """
CREATE TABLE IF NOT EXISTS deliveries (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id TEXT NOT NULL,
    who             TEXT,
    what            TEXT NOT NULL,
    status          TEXT NOT NULL,
    job_id          INTEGER UNIQUE,
    nonce           BLOB,
    sealed          BLOB,
    lines           INTEGER,
    opened_at       REAL NOT NULL,
    sealed_at       REAL,
    sent_at         REAL,
    purged_at       REAL,
    note            TEXT,
    event_id        TEXT,
    updated_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS deliveries_conversation ON deliveries (conversation_id, status);
"""

Json = dict[str, Any]


def path() -> Path:
    return hand.state_dir() / "deliveries.db"


def db() -> sqlite3.Connection:
    target = path()
    fresh = not target.exists()
    conn = sqlite3.connect(target, timeout=30)
    conn.row_factory = sqlite3.Row
    if fresh:
        os.chmod(target, 0o600)
    # A wiped address is overwritten with zeros on disk, not just unlinked.
    conn.execute("PRAGMA secure_delete = ON")
    conn.executescript(SCHEMA)
    return conn


def _key() -> bytes:
    try:
        values = hand._parse_env_file((hand.secrets_dir() / KEY_FILE).read_text())
    except FileNotFoundError:
        values = {}
    raw = values.get(KEY_NAME)
    if not raw:
        raise hand.HandError(f"{KEY_NAME} is not set in secrets/{KEY_FILE}, so no address can be sealed")
    try:
        key = base64.b64decode(raw, validate=True)
    except ValueError:
        raise hand.HandError(f"{KEY_NAME} in secrets/{KEY_FILE} is not base64") from None
    if len(key) != 32:
        raise hand.HandError(f"{KEY_NAME} in secrets/{KEY_FILE} must be 32 bytes")
    return key


def _aead() -> Any:
    key = _key()
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:
        raise hand.HandError("python3-cryptography is not installed, so no address can be sealed") from None
    return AESGCM(key)


def _number(value: Any, what: str = "delivery") -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise hand.Refused(f"{what} is a delivery's number (hands/deliveries list)") from None
    if number < 1:
        raise hand.Refused(f"{what} is a delivery's number (hands/deliveries list)")
    return number


def _row(conn: sqlite3.Connection, number: int) -> sqlite3.Row:
    found = conn.execute("SELECT * FROM deliveries WHERE id = ?", (number,)).fetchone()
    if found is None:
        raise hand.Refused(f"no delivery #{number}")
    return found


def _public(row: Mapping[str, Any]) -> Json:
    """A delivery as anyone may read it: never the address."""
    return {"delivery": row["id"], "conversation_id": row["conversation_id"], "who": row["who"], "for": row["what"],
            "status": row["status"], "job": row["job_id"], "address_on_file": row["sealed"] is not None,
            "lines": row["lines"], "sent": row["sent_at"] is not None, "note": row["note"]}


def _conversation(conversation_id: str) -> Mapping[str, Any] | None:
    from ..x import dms

    return dms.db().execute("SELECT * FROM x_dm_conversations WHERE conversation_id = ?", (conversation_id,)).fetchone()


# --- the mind's side --------------------------------------------------------------------------


def open_(body: Any) -> Json:
    """A delivery for the person in an X DM conversation they started:
    {conversation_id, for}. Nothing is sent; the mind asks them next."""
    if not isinstance(body, Mapping):
        raise hand.Refused("open takes {conversation_id, for}")
    unknown = sorted(set(body) - {"conversation_id", "for"})
    if unknown:
        raise hand.Refused(f"unknown field(s): {', '.join(unknown)}")
    cid = str(body.get("conversation_id") or "").strip().replace(":", "-")
    what = str(body.get("for") or "").strip()
    if not cid or not what:
        raise hand.Refused("open takes {conversation_id, for}: whose DM, and what is being sent")
    if len(what) > MAX_FOR_CHARS:
        raise hand.Refused(f"`for` is at most {MAX_FOR_CHARS} characters: what it is, not where it goes")
    conversation = _conversation(cid)
    if conversation is None or not conversation["last_inbound_at"]:
        raise hand.Refused("only for an X DM someone started with Teeny", rule="unknown_conversation")
    _aead()  # no key or sealing backend, no ask: an address that came in could not be sealed
    conn = db()
    with hand.lock("deliveries"):
        expire(conn)
        live = conn.execute("SELECT id FROM deliveries WHERE conversation_id = ? AND status = 'asking'", (cid,)).fetchone()
        if live:
            raise hand.Refused(f"delivery #{live['id']} is already waiting for their answer", rule="already_asking",
                               delivery=live["id"])
        cap = hand.number("MIND_DELIVERIES_PER_DAY", DEFAULT_PER_DAY, 0, 20)
        today = conn.execute("SELECT count(*) FROM deliveries WHERE opened_at >= ?", (hand.day_start(),)).fetchone()[0]
        if today >= cap:
            raise hand.Refused(f"today's {cap} deliveries are open already", rule="daily_cap")
        now = hand.now()
        with hand.transaction(conn):
            cur = conn.execute(
                "INSERT INTO deliveries (conversation_id, who, what, status, opened_at, updated_at) VALUES (?,?,?,?,?,?)",
                (cid, conversation["handle"], what, "asking", now, now))
    number = cur.lastrowid
    return {"delivery": number, "status": "asking", "conversation_id": cid,
            "next": f"ask them in the DM (reply_x_dm) to send where it should go in one message, or \"cancel\";"
                    f" their next DM there is sealed as delivery #{number} and no model reads it"}


def link(body: Any) -> Json:
    """Ties a delivery to the rent job that makes the thing: {delivery, job}."""
    if not isinstance(body, Mapping):
        raise hand.Refused("link takes {delivery, job}")
    number = _number(body.get("delivery"))
    from ..rent import store as rent

    job = rent.need(rent.db(), body.get("job"))
    conn = db()
    with hand.lock("deliveries"):
        row = _row(conn, number)
        if row["status"] in ("cancelled", "purged"):
            raise hand.Refused(f"delivery #{number} is {row['status']}")
        other = conn.execute("SELECT id FROM deliveries WHERE job_id = ? AND id != ?", (job["id"], number)).fetchone()
        if other:
            raise hand.Refused(f"rent job #{job['id']} is linked to delivery #{other['id']} already")
        with hand.transaction(conn):
            conn.execute("UPDATE deliveries SET job_id = ?, updated_at = ? WHERE id = ?", (job["id"], hand.now(), number))
    return {"delivery": number, "job": job["id"], "address_on_file": row["sealed"] is not None,
            "next": f"once someone is hired, put {{{{delivery:{number}}}}} in your rent_message to them"}


def cancel(body: Any) -> Json:
    if not isinstance(body, Mapping):
        raise hand.Refused("cancel takes {delivery}")
    number = _number(body.get("delivery"))
    conn = db()
    with hand.lock("deliveries"):
        row = _row(conn, number)
        if row["status"] in ("cancelled", "purged"):
            return {"delivery": number, "status": row["status"]}
        with hand.transaction(conn):
            conn.execute("UPDATE deliveries SET status = 'cancelled', nonce = NULL, sealed = NULL, purged_at = ?,"
                         " note = 'cancelled by Teeny', updated_at = ? WHERE id = ?", (hand.now(), hand.now(), number))
    return {"delivery": number, "status": "cancelled"}


def listing(status: str | None = None) -> Json:
    if status is not None and status not in STATUSES:
        raise hand.Refused(f"status is one of {', '.join(STATUSES)}")
    query, params = "SELECT * FROM deliveries", ()
    if status:
        query, params = query + " WHERE status = ?", (status,)
    rows = db().execute(query + " ORDER BY id DESC LIMIT 50", params).fetchall()
    return {"deliveries": [_public(r) for r in rows]}


# --- hands/x's side: an answer comes in -----------------------------------------------------


def awaiting(conversation_id: str) -> int | None:
    """The delivery waiting for this conversation's next DM, if any. Read
    only, and quiet when the vault was never made."""
    if not path().exists():
        return None
    row = db().execute(
        "SELECT id FROM deliveries WHERE conversation_id = ? AND status = 'asking' AND opened_at >= ? ORDER BY id LIMIT 1",
        (conversation_id, hand.now() - ASK_HOURS * 3600)).fetchone()
    return row["id"] if row else None


def is_cancel(text: str) -> bool:
    return re.sub(r"[^a-z ]", "", text.lower()).strip() in CANCEL_WORDS


def taken(event_id: str) -> bool:
    """Whether this DM event was already handed to the vault (a replay of it must never be kept as a message)."""
    if not path().exists():
        return False
    return db().execute("SELECT 1 FROM deliveries WHERE event_id = ?", (event_id,)).fetchone() is not None


def take(number: int, text: str, event_id: str | None = None) -> Json:
    """Seals `text` as delivery `number`'s address, or closes the delivery
    when it says cancel. Answers only the outcome and a line count."""
    conn = db()
    with hand.lock("deliveries"):
        row = _row(conn, number)
        if row["status"] != "asking":
            raise hand.Refused(f"delivery #{number} is {row['status']}, not waiting for an answer")
        now = hand.now()
        if is_cancel(text):
            with hand.transaction(conn):
                conn.execute("UPDATE deliveries SET status = 'cancelled', note = 'they said cancel', event_id = ?,"
                             " updated_at = ? WHERE id = ?", (event_id, now, number))
            return {"delivery": number, "status": "cancelled"}
        address = text.strip()
        if len(address) > MAX_ADDRESS_CHARS:
            raise hand.Refused(f"an address is at most {MAX_ADDRESS_CHARS} characters; nothing was kept, ask them to"
                               " send it shorter", rule="too_long")
        lines = len([line for line in address.splitlines() if line.strip()]) or 1
        nonce = os.urandom(12)
        sealed = _aead().encrypt(nonce, address.encode(), str(number).encode())
        with hand.transaction(conn):
            conn.execute("UPDATE deliveries SET status = 'sealed', nonce = ?, sealed = ?, lines = ?, sealed_at = ?,"
                         " event_id = ?, updated_at = ? WHERE id = ?", (nonce, sealed, lines, now, event_id, now, number))
    return {"delivery": number, "status": "sealed", "lines": lines}


# --- hands/rent's side: the one place an address is opened ----------------------------------


def address_for(number: int, job: Mapping[str, Any]) -> str:
    """Delivery `number`'s address, for a message to the person hired for
    `job`. Refused unless the delivery is linked to that very job, the job
    has someone hired, and an address is on file."""
    conn = db()
    row = _row(conn, number)
    if row["job_id"] != job["id"]:
        raise hand.Refused(f"delivery #{number} is not linked to rent job #{job['id']} (link_delivery first)")
    if job.get("status") not in JOB_HIRED or not job.get("conversation_id"):
        raise hand.Refused(f"rent job #{job['id']} has nobody hired to send an address to")
    if row["status"] != "sealed" or row["sealed"] is None:
        raise hand.Refused(f"delivery #{number} has no address on file ({row['status']})")
    try:
        address = _aead().decrypt(row["nonce"], row["sealed"], str(number).encode()).decode()
    except hand.HandError:
        raise
    except Exception:  # noqa: BLE001 - InvalidTag: another key, or tampered
        raise hand.HandError(f"delivery #{number}'s address would not open (DELIVERIES_KEY changed?)") from None
    return address


def sent(number: int) -> None:
    conn = db()
    with hand.transaction(conn):
        conn.execute("UPDATE deliveries SET sent_at = COALESCE(sent_at, ?), updated_at = ? WHERE id = ?",
                     (hand.now(), hand.now(), number))


# --- keeping it short-lived -----------------------------------------------------------------


def expire(conn: sqlite3.Connection) -> int:
    """Asks nobody answered in ASK_HOURS are let go."""
    with hand.transaction(conn):
        return conn.execute("UPDATE deliveries SET status = 'cancelled', note = 'nobody answered', updated_at = ?"
                            " WHERE status = 'asking' AND opened_at < ?",
                            (hand.now(), hand.now() - ASK_HOURS * 3600)).rowcount


def purge() -> Json:
    """Wipes each address whose job is over, or that is DELIVERY_KEEP_DAYS
    old, and lets unanswered asks go."""
    if not path().exists():
        return {"purged": 0, "expired": 0}
    conn = db()
    keep = hand.number("DELIVERY_KEEP_DAYS", DEFAULT_KEEP_DAYS, 1, 90)
    over: set[int] = set()
    linked = [r["job_id"] for r in conn.execute("SELECT job_id FROM deliveries WHERE status = 'sealed' AND job_id IS NOT NULL")]
    if linked:
        from ..rent import store as rent

        rconn = rent.db()
        for job_id in linked:
            job = rent.row(rconn, job_id)
            if job is None or job["status"] in JOB_OVER:
                over.add(job_id)
    with hand.lock("deliveries"):
        expired = expire(conn)
        now = hand.now()
        marks = ",".join("?" * len(over)) or "NULL"
        with hand.transaction(conn):
            purged = conn.execute(
                f"UPDATE deliveries SET status = 'purged', nonce = NULL, sealed = NULL, purged_at = ?, updated_at = ?,"
                f" note = CASE WHEN job_id IN ({marks}) THEN 'its job is over' ELSE 'kept its {keep} days' END"
                f" WHERE status = 'sealed' AND (job_id IN ({marks}) OR sealed_at < ?)",
                (now, now, *over, *over, now - keep * 86400)).rowcount
    if purged:
        conn.execute("VACUUM")  # the old pages held the sealed bytes
    return {"purged": purged, "expired": expired}
