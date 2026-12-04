"""The posting rules, each persisted in state/hands.db (docs/hands.md,
"Invariants every hand port must keep"). `publish` runs them after the
guard and before DRY_RUN; nothing else in the hand posts.

- The gap between original posts (crates/teeny-cadence/src/cadence.rs): an
  original post less than `POST_MIN_GAP_HOURS` after the last one, less
  `POST_GAP_TOLERANCE_MINUTES` (the jobs fire on the hour and then spend
  minutes drawing before they post), is refused. Five hours by default:
  brain/cron.toml has four post slots a day, each a ceiling that skips when it
  has nothing anchored to say. Posts an hour apart are the
  repetitive-publishing shape the ranker demotes. Replies are never subject
  to it: they are conversations, not slots. Quotes are not either: they have
  their own lane (below), so a quote never shuts a studio slot.
- At most `X_POSTS_MAX_PER_DAY` original posts a UTC day (3 by default).
  Quotes and replies to mentions are not counted.
- At most `X_REPLIES_MAX_PER_DAY` replies a UTC day (50 by default; 0
  stops replying), every reply path counted (`check_reply_cap`, rule
  `reply_cap`). On 2026-11-29 a two-week backlog of mentions went out at
  129 replies before 10:00Z, against 17-50 a day the week before, and that
  many replies reads as a bot. The last `X_REPLY_RESERVE` of those slots
  (20 by default) are for people already talking to the account: a cold
  mention in somebody else's thread is refused at cap minus reserve
  (`cold_reply_share`), without reducing the total cap for a conversation
  with the account.
- The quote lane (`check_gap` and `check_daily_cap` with kind `quote`): a
  quote of a post goes out at least `QUOTE_MIN_GAP_HOURS` (3) after the
  previous quote, less the same tolerance, at least
  `QUOTE_AFTER_POST_MINUTES` (45) after the newest original post, and at
  most `X_QUOTES_MAX_PER_DAY` (2) a UTC day. So the day's ceiling is 4
  originals plus 2 quotes. The spacing holds one way only: an original post
  never waits for a quote.
- A thread (`hands/x thread`, 2 to 5 posts) is one own post: its head is
  recorded as kind `post` and counts against the gap and the cap once; every
  later post is recorded as kind `thread` (a continuation, `in_reply_to` the
  post before it, `thread_of` the head). A continuation is measured like any
  post of Teeny's, but is no own post and no reply: the gap, the cap, the
  reply pacing and the one-reply rule never see it, and the link budget counts
  a thread once however many of its posts carry a link.
- An own post may name its anchor (`check_anchor`): the item from its inputs
  it is about, kept in the ledger beside it. A quote is anchored on the post
  it quotes unless it names another. Since 2026-11-22 a post with none is no
  longer refused: anchoring was a taste rule (the guard's content list,
  teeny_hands.guard.judge.RULES, is the only content rule).
- One reply per post (crates/teeny-jobs/src/reply/job.rs:464), claimed
  before X is called and keyed on the post replied to, so neither a second
  job nor a retry after a crash can answer it twice.
- The pacing between replies (reply/job.rs:34-60): random within
  `REPLY_MIN_INTERVAL_MS..=REPLY_MAX_INTERVAL_MS`, because a fixed gap is its
  own signature. In-memory in the Rust; persisted here, and refused with the
  wait rather than slept through.
- Links cost money: X bills a post whose text carries a URL $0.20 against
  $0.015 without (docs.x.com, pricing), so posts and replies with a link are
  capped at `X_LINK_POSTS_MAX_PER_DAY` a UTC day (1 by default; 0 forbids
  them). A bare domain X would turn into a link counts.
- A post is as long as X takes (`check_length`): X Premium's long post,
  `X_MAX_POST_LENGTH` (25,000 by default, 280 at least). 280 is the length a
  post is written to, not a limit, since 2026-11-22. Nothing refuses a post
  for repeating an earlier one since that day either: the near-duplicate
  rule (`check_repeat`, the guard's repeats.py) was taste.
- Attachments by minted id or Giphy id only, never a URL, never both
  (crates/teeny-agent/src/tools/post.rs:393): the media this account posts is
  always something it can account for.
- A quote of somebody else's post lands in their community: it never names a
  ticker (a cashtag, `TINY` in capitals), a Solana mint or EVM contract
  address, or pump.fun (`check_outward`, rule `outward_ticker`), and no author
  is quoted twice within `PEER_ROTATION_DAYS` (`check_peer_rotation`, rule
  `peer_rotation`).
- A reply answers somebody who engaged first (`check_engaged_first`, rule
  `unsolicited`): a stored mention, a post that tags the account or replies
  to it, or a post in the conversation under one of its own posts. X itself
  allows API replies only there.

- A post, quote or reply reads like teeny, not a chatbot (`check_voice`,
  rule `voice`), checked on the draft before the guard's house style
  rewrites it: no emoji opener, no colon reveal opening it ("verdict: ..."),
  no capital to start, no em or en dash, and a reply holds no "autonomous AI
  agent" and runs at most `X_REPLY_MAX_LENGTH` (180) and
  `X_REPLY_MAX_SENTENCES` (2) sentences. A refusal asks for a
  rewrite and names the tic. `X_VOICE_CHECK=0` turns it off.

Times are seconds since the epoch (`hand.now()`); what a caller reads is ISO
8601, as the legacy ledger wrote it.
"""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

from .. import hand, tags
from .client import XPaused, number_setting
from .model import utf16_length

#: X's classic length: what a post is written to, no longer a cap
#: (2026-11-22). The hard cap is `max_post_length()`.
MAX_POST_LENGTH = 280
#: The longest post X Premium publishes, and X_MAX_POST_LENGTH's default.
X_LONG_POST_LIMIT = 25_000
#: Original posts a UTC day (X_POSTS_MAX_PER_DAY), and the hours between them
#: (POST_MIN_GAP_HOURS): three slots at most, five hours apart (2026-11-23).
DEFAULT_POSTS_MAX_PER_DAY = 3
DEFAULT_POST_MIN_GAP_HOURS = 5.0
#: The quote lane: quotes a UTC day (X_QUOTES_MAX_PER_DAY), the hours from
#: one quote to the next (QUOTE_MIN_GAP_HOURS), and the minutes a quote waits
#: after the newest original post (QUOTE_AFTER_POST_MINUTES).
DEFAULT_QUOTES_MAX_PER_DAY = 2
DEFAULT_REPLIES_MAX_PER_DAY = 50
#: Slots at the end of the reply cap kept for conversations with the account.
#: A cold mention in somebody else's thread cannot spend them (#880): 20 of
#: the default 50 leaves cold traffic at most 60% of the daily cap.
DEFAULT_REPLY_RESERVE = 20
DEFAULT_QUOTE_MIN_GAP_HOURS = 3.0
DEFAULT_QUOTE_AFTER_POST_MINUTES = 45.0
#: The ledger kinds of each lane: a thread's head is kind `post`; its
#: continuations (`thread`) and replies are in neither.
LANES = {"post": "post", "quote": "quote"}
#: No second quote of one author inside this many days.
PEER_ROTATION_DAYS = 7
#: The longest anchor kept: an id, a URL or "pr 212", never a paragraph.
MAX_ANCHOR_LENGTH = 200
#: A thread is two to five posts: one is `hands/x post`, more is a wall.
THREAD_MIN_POSTS = 2
THREAD_MAX_POSTS = 5
#: Ledger columns added after x_posts was first created. `thread_of` is the
#: head's id on a thread continuation.
COLUMNS = {"anchor": "TEXT", "thread_of": "TEXT"}
#: The id of the account a quote quoted, and its handle (lowercase), which
#: `peers` reads to leave a recently quoted author out of what it offers.
QUOTE_COLUMNS = {"quote_author": "TEXT", "quote_handle": "TEXT"}
#: Who made an own post, and from what (`studio_tags`): added by the studio
#: cutover, NULL on every row from before it and from the old paths.
STUDIO_COLUMNS = {"producer": "TEXT", "storyline": "TEXT", "shape": "TEXT", "pitch_id": "TEXT"}
#: The producers a post may name. `studio` is bin/studio; `brief` the
#: told-to post (hands/brief post); `peer-quote` the outward quote
#: (`peer-suggest`); `embryo` an original written by the public fine-tune;
#: `legacy` (or no producer at all, NULL) every older path: the replaced
#: playbooks under STUDIO=0, the mind's own post_x, firsts, votes, giveaways.
PRODUCERS = ("studio", "brief", "peer-quote", "embryo", "legacy")
STUDIO_FIELDS = tuple(STUDIO_COLUMNS)
_STORYLINE = re.compile(r"^[a-z][a-z0-9-]{1,31}$")
_PITCH_ID = re.compile(r"^[A-Za-z0-9:_.-]{1,120}$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS x_posts (
    id          TEXT PRIMARY KEY,
    kind        TEXT NOT NULL CHECK (kind IN ('post', 'reply', 'quote', 'thread')),
    text        TEXT NOT NULL,
    in_reply_to TEXT,
    quote_of    TEXT,
    media       TEXT NOT NULL DEFAULT '[]',
    created_at  REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS x_posts_kind_created ON x_posts (kind, created_at);
CREATE TABLE IF NOT EXISTS x_replies (
    in_reply_to TEXT PRIMARY KEY,
    reply_id    TEXT,
    claimed_at  REAL NOT NULL,
    replied_at  REAL,
    note        TEXT
);
CREATE TABLE IF NOT EXISTS x_likes (
    post_id  TEXT PRIMARY KEY,
    liked_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS x_pacing (
    lane    TEXT PRIMARY KEY,
    last_at REAL NOT NULL,
    next_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS x_media (
    media_id   TEXT PRIMARY KEY,
    source     TEXT NOT NULL,
    mime       TEXT NOT NULL,
    bytes      INTEGER NOT NULL,
    dry_run    INTEGER NOT NULL DEFAULT 0,
    created_at REAL NOT NULL
);
"""

#: An X post (or user) id: a 64-bit snowflake, so at most 19 digits and
#: never past 2**63 - 1. A longer run of digits is two ids run together or
#: one with a piece repeated (2026-11-26: "2125916408408169083238"), which X
#: answers with a bare 400.
_X_ID = re.compile(r"^[0-9]{1,19}$")
_X_ID_MAX = 2**63 - 1
_GIF_ID = re.compile(r"^[A-Za-z0-9]{1,64}$")
_MEDIA_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    add_tag_columns(conn)


def add_tag_columns(conn: sqlite3.Connection) -> None:
    """`format` and `experiment` on x_posts (teeny_hands/tags.py), the
    post's `anchor`, the quoted author, a continuation's `thread_of` and the
    studio's columns (STUDIO_COLUMNS), added to a ledger created before they
    existed (ALTER TABLE ADD COLUMN: old rows keep NULL), and the kind
    `thread` its check allows."""
    hand.add_columns(conn, "x_posts", {**tags.COLUMNS, **COLUMNS, **QUOTE_COLUMNS, **STUDIO_COLUMNS})
    allow_thread_kind(conn)


def studio_tags(body: Any) -> tuple[Any, dict[str, Any]]:
    """The body without the producer's tags, and the tags (each None when
    absent): `producer` (one of PRODUCERS), `storyline` (a storyline key),
    `shape` (a short word), `pitch_id` (the studio run and pitch it came
    from). Like the lab tags, none is published; each is kept beside the
    post. A body that is not an object is returned as it is."""
    if not isinstance(body, Mapping):
        return body, {name: None for name in STUDIO_FIELDS}
    rest = {k: v for k, v in body.items() if k not in STUDIO_FIELDS}
    out: dict[str, Any] = {}
    for name in STUDIO_FIELDS:
        value = body.get(name)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise hand.HandError(f'"{name}" is a non-empty string')
        out[name] = value.strip() if isinstance(value, str) else None
    if out["producer"] is not None and out["producer"] not in PRODUCERS:
        raise hand.HandError(f'"producer" is one of {", ".join(PRODUCERS)}')
    if out["storyline"] is not None and not _STORYLINE.match(out["storyline"]):
        raise hand.HandError('"storyline" is a storyline key: lowercase letters, digits and -, at most 32')
    if out["shape"] is not None and len(out["shape"]) > 40:
        raise hand.HandError('"shape" is at most 40 characters')
    if out["pitch_id"] is not None and not _PITCH_ID.match(out["pitch_id"]):
        raise hand.HandError('"pitch_id" is at most 120 letters, digits and :_.-')
    return rest, out


def allow_thread_kind(conn: sqlite3.Connection) -> None:
    """A ledger made before threads checks `kind` against post, reply and
    quote, and SQLite cannot alter a check: the table is rebuilt once, rows
    and columns as they are, with `thread` allowed."""
    row = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'x_posts'").fetchone()
    if row is None or "'thread'" in row[0] or "'quote')" not in row[0]:
        return
    rebuilt = re.sub(r"CREATE TABLE\s+(IF NOT EXISTS\s+)?\"?x_posts\"?", "CREATE TABLE x_posts_new", row[0], count=1)
    rebuilt = rebuilt.replace("'quote')", "'quote', 'thread')", 1)
    with contextlib.nullcontext() if conn.in_transaction else hand.transaction(conn):
        conn.execute("DROP TABLE IF EXISTS x_posts_new")
        conn.execute(rebuilt)
        conn.execute("INSERT INTO x_posts_new SELECT * FROM x_posts")
        conn.execute("DROP TABLE x_posts")
        conn.execute("ALTER TABLE x_posts_new RENAME TO x_posts")
        conn.execute("CREATE INDEX IF NOT EXISTS x_posts_kind_created ON x_posts (kind, created_at)")


def iso(seconds: float) -> str:
    """A timestamp as JavaScript's `toISOString()` writes it, as the legacy
    ledger stored them and the logs show them."""
    at = datetime.fromtimestamp(seconds, tz=timezone.utc)
    return at.strftime("%Y-%m-%dT%H:%M:%S.") + f"{at.microsecond // 1000:03d}Z"


def is_x_id(value: Any) -> bool:
    return isinstance(value, str) and bool(_X_ID.match(value)) and int(value) <= _X_ID_MAX


def x_id_problem(value: Any) -> str:
    """Why `value` is not an X post id, in words that help the next try."""
    if isinstance(value, str) and value.isdigit() and len(value) > 15:
        return (f"{value} is not an X post id: it has {len(value)} digits and a post id has at most 19 "
                "(and is below 2^63); it looks cut or run together with another id. "
                "Copy the id exactly from the post")
    return "must be a numeric X post id"


# --- the text ------------------------------------------------------------------------------


def max_post_length() -> int:
    """`X_MAX_POST_LENGTH`, held to MAX_POST_LENGTH..X_LONG_POST_LIMIT,
    default X_LONG_POST_LIMIT (the account is on X Premium, which posts long
    text as a long post). The guard reads the same setting the same way
    (teeny_hands.guard.style.x_max_length)."""
    return int(number_setting("X_MAX_POST_LENGTH", X_LONG_POST_LIMIT, MAX_POST_LENGTH, X_LONG_POST_LIMIT))


def check_length(text: str) -> None:
    """Refuse, don't fix (crates/teeny-safety/src/gate.rs:377): what is
    measured is the guard's rewrite, as X counts it, against X's long-post
    limit (`max_post_length`)."""
    length = utf16_length(text)
    limit = max_post_length()
    if length > limit:
        raise hand.Refused(
            f"the post is {length} characters; X allows {limit}",
            rule="length",
            length=length,
            limit=limit,
            rewrite=True,
        )


# --- the anchor ------------------------------------------------------------------------------


def check_anchor(anchor: Any, quote_of: str | None) -> str | None:
    """The anchor an own post is about, for the ledger: the item from its
    playbook's inputs it names (a listen digest item id or URL, a material
    receipt id, a PR number, the post it quotes). A quote with none is
    anchored on the quoted post; a post with none, or a blank one, has None.
    Until 2026-11-22 a post with none was refused as filler; that was taste,
    and the guard keeps only the content list."""
    if anchor is None and quote_of:
        return quote_of
    if isinstance(anchor, int) and not isinstance(anchor, bool):
        anchor = str(anchor)
    if anchor is not None and not isinstance(anchor, str):
        raise hand.HandError('"anchor" must be a short string naming the item the post is about')
    anchor = (anchor or "").strip()
    if not anchor:
        return None
    if len(anchor) > MAX_ANCHOR_LENGTH:
        raise hand.HandError(f'"anchor" is at most {MAX_ANCHOR_LENGTH} characters: an id, a URL or a PR number')
    return anchor


# --- threads ---------------------------------------------------------------------------------


def check_thread_size(count: int) -> None:
    """A thread is THREAD_MIN_POSTS to THREAD_MAX_POSTS posts; one is a post."""
    if not THREAD_MIN_POSTS <= count <= THREAD_MAX_POSTS:
        raise hand.Refused(
            f"a thread is {THREAD_MIN_POSTS} to {THREAD_MAX_POSTS} posts, not {count}"
            + ("; one post is hands/x post" if count == 1 else "") + ". Nothing was published.",
            rule="thread",
            posts=count,
            min=THREAD_MIN_POSTS,
            max=THREAD_MAX_POSTS,
        )


# --- attachments ----------------------------------------------------------------------------


def check_attachments(
    conn: sqlite3.Connection, media_ids: Sequence[str], gif_id: str | None, live: bool
) -> None:
    """Only a media id this hand minted (`x_media`) or a Giphy id goes on a
    post, never a URL and never both. A rehearsal's placeholder id is good
    for another rehearsal, never for a live post."""
    if media_ids and gif_id:
        raise hand.Refused(
            "a post carries either a GIF or an uploaded file, not both; drop one", rule="attachments"
        )
    if gif_id is not None and not _GIF_ID.match(gif_id):
        raise hand.Refused("gif_id must be a Giphy id (letters and digits), never a URL", rule="attachments")
    for media_id in media_ids:
        row = None
        if _MEDIA_ID.match(media_id):
            row = conn.execute("SELECT dry_run FROM x_media WHERE media_id = ?", (media_id,)).fetchone()
        if row is None:
            raise hand.Refused(
                f"no media with id {media_id[:64]!r} was uploaded through hands/x upload; attach only ids it returned",
                rule="attachments",
            )
        if live and row["dry_run"]:
            raise hand.Refused(
                f"media {media_id} was a dry-run upload and never reached X; upload it again", rule="attachments"
            )


def record_media(
    conn: sqlite3.Connection, media_id: str, source: str, mime: str, size: int, dry_run: bool = False
) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO x_media (media_id, source, mime, bytes, dry_run, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (media_id, source, mime, size, 1 if dry_run else 0, hand.now()),
    )


# --- links -----------------------------------------------------------------------------------


#: Anything X could turn into a link: a scheme, a www., or a bare
#: "name.tld". Broader than X's own list of TLDs on purpose: over-counting
#: only refuses a link post sooner, under-counting is a $0.20 surprise.
#: (hands/x keeps its own pattern; it never imports the guard's.)
_LINK = re.compile(
    r"(?<![A-Za-z0-9_@.\-])(?:https?://|www\.|(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,24}(?![A-Za-z0-9-]))",
    re.IGNORECASE,
)


def has_link(text: str) -> bool:
    """Whether X would see a URL in the text (and bill the post as one)."""
    return bool(_LINK.search(text))


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(row[1] == column for row in conn.execute(f"PRAGMA table_info({table})"))


def link_budget(conn: sqlite3.Connection) -> dict[str, Any]:
    """Today's link posts (UTC day) against the cap: {cap, sent_today, left,
    resets_at}. What `check_link_budget` refuses on, and what `hands/x links`
    reads out, so a playbook can leave the link out before it is refused."""
    cap = int(number_setting("X_LINK_POSTS_MAX_PER_DAY", 1, 0, 50))
    now = hand.now()
    day_start = now - (now % 86400.0)
    # A thread is one link post however many of its posts carry a link: its
    # continuations count under their head.
    head = "COALESCE(thread_of, id)" if _has_column(conn, "x_posts", "thread_of") else "id"
    quote = "quote_of" if _has_column(conn, "x_posts", "quote_of") else "NULL"
    sent = len({
        row["head"]
        for row in conn.execute(f"SELECT {head} AS head, text, {quote} AS quote_of FROM x_posts WHERE created_at >= ?",
                                (day_start,)).fetchall()
        if has_link(quote_words(row["text"], row["quote_of"]))
    })
    return {"cap": cap, "sent_today": sent, "left": max(0, cap - sent), "resets_at": iso(day_start + 86400.0)}


def quote_words(text: str, quote_of: str | None) -> str:
    """A quote's words without the quoted post's address at their end: how
    a quote of somebody else's post goes out since 2026-11-23 (`publish.post`).
    That address is no link post of the budget's; quotes have their own
    lanes. Any other text is returned as it is."""
    if not quote_of or not text:
        return text or ""
    return re.sub(r"\s*https://x\.com/[A-Za-z0-9_]+/status/" + re.escape(str(quote_of)) + r"\s*$", "", text)


#: My request page (docs/offer.md). The match is on the path, so any spelling
#: of the address (blob, tree, any case) is the same page.
_REQUEST_PAGE = re.compile(r"docs/offer(?:\.md)?(?![A-Za-z0-9_-])", re.IGNORECASE)
REQUEST_PAGE_DAYS = 7


def mentions_request_page(text: str) -> bool:
    return bool(_REQUEST_PAGE.search(text or ""))


def check_request_page_weekly(conn: sqlite3.Connection, text: str) -> None:
    """My request page may go out in a post at most once in
    `REQUEST_PAGE_DAYS` days. Kept in code, not only in the x-post skill: the
    skill is a prompt, and a prompt can be talked past. Run under the posting
    or replying lock, before X is called."""
    if not mentions_request_page(text):
        return
    since = hand.now() - REQUEST_PAGE_DAYS * 86400.0
    for row in conn.execute("SELECT id, text, created_at FROM x_posts WHERE created_at >= ?", (since,)).fetchall():
        if mentions_request_page(row["text"]):
            raise hand.Refused(
                f"my request page already went out in post {row['id']} ({iso(row['created_at'])}); "
                f"it goes out at most once in {REQUEST_PAGE_DAYS} days. Nothing was published; post it without the link.",
                rule="request_page",
                last_post_id=row["id"],
                next_at=iso(row["created_at"] + REQUEST_PAGE_DAYS * 86400.0),
            )


def check_link_budget(conn: sqlite3.Connection, text: str) -> None:
    """A post or reply with a link, only while today's link posts are under
    the cap, and my request page only once a week. Run under the posting or
    replying lock, before X is called."""
    if not has_link(text):
        return
    check_request_page_weekly(conn, text)
    budget = link_budget(conn)
    cap, sent = budget["cap"], budget["sent_today"]
    if sent >= cap:
        raise hand.Refused(
            f"a post with a link costs $0.20 on X (without one, $0.015); {sent} of today's {cap} already went out. "
            "Nothing was published; post it without the link.",
            rule="links",
            sent_today=sent,
            cap=cap,
        )


# --- the gap between own posts -----------------------------------------------------------------


def _lane(kind: str) -> str:
    if kind not in LANES:
        raise ValueError(f"no posting lane for kind {kind!r}")
    return LANES[kind]


def lane_of(kind: str, producer: str | None = None) -> str:
    """The lane an own post of `kind` goes out in. A studio slot's quote
    (producer `studio`, 2026-11-23) is the slot's original post: it is in
    the originals' lane, not the outward quote's."""
    if kind == "quote" and producer == "studio":
        return "post"
    return _lane(kind)


#: The ledger rows of each lane: the originals with the studio's quotes, and
#: every other quote.
LANE_ROWS = {
    "post": "(kind = 'post' OR (kind = 'quote' AND producer = 'studio'))",
    "quote": "(kind = 'quote' AND producer IS NOT 'studio')",
}


def _last(conn: sqlite3.Connection, lane: str) -> sqlite3.Row | None:
    return conn.execute(
        f"SELECT id, created_at FROM x_posts WHERE {LANE_ROWS[_lane(lane)]} ORDER BY created_at DESC LIMIT 1"
    ).fetchone()


def _too_soon(rule: str, last: sqlite3.Row, wait: float, what: str) -> hand.Refused:
    posted_at, next_at = iso(last["created_at"]), iso(last["created_at"] + wait)
    return hand.Refused(
        f"cadence: too soon after {what} {last['id']} ({posted_at}); next slot at {next_at}. "
        "Nothing was published; do not post again before then.",
        rule=rule,
        last_post_id=last["id"],
        last_posted_at=posted_at,
        next_at=next_at,
    )


def check_gap(conn: sqlite3.Connection, kind: str = "post") -> None:
    """Whether an own post of `kind` (a lane, `lane_of`) may go out now. Run
    under the posting lock, so the answer still holds when the post is
    recorded. An original post (`post`, a thread's head, a studio quote)
    looks only at original posts; a quote looks at the previous quote
    (QUOTE_MIN_GAP_HOURS, less the tolerance) and the newest original post
    (QUOTE_AFTER_POST_MINUTES), never the other way round."""
    tolerance = number_setting("POST_GAP_TOLERANCE_MINUTES", 20.0, 0.0, 120.0) * 60.0
    now = hand.now()
    if _lane(kind) == "post":
        min_gap = number_setting("POST_MIN_GAP_HOURS", DEFAULT_POST_MIN_GAP_HOURS, 0.0, 48.0) * 3600.0
        last = _last(conn, "post")
        if last is not None and now - last["created_at"] + tolerance < min_gap:
            raise _too_soon("gap", last, min_gap, "post")
        return
    quote_gap = number_setting("QUOTE_MIN_GAP_HOURS", DEFAULT_QUOTE_MIN_GAP_HOURS, 0.0, 24.0) * 3600.0
    last = _last(conn, "quote")
    if last is not None and now - last["created_at"] + tolerance < quote_gap:
        raise _too_soon("quote_gap", last, quote_gap, "quote")
    spacing = number_setting("QUOTE_AFTER_POST_MINUTES", DEFAULT_QUOTE_AFTER_POST_MINUTES, 0.0, 600.0) * 60.0
    last = _last(conn, "post")
    if last is not None and now - last["created_at"] < spacing:
        raise _too_soon("quote_gap", last, spacing, "post")


def quotes_today(conn: sqlite3.Connection) -> int:
    """Quotes in the quote lane of the own-post ledger this UTC day (a
    studio quote is in the originals')."""
    now = hand.now()
    return int(conn.execute(f"SELECT count(*) FROM x_posts WHERE {LANE_ROWS['quote']} AND created_at >= ?",
                            (now - (now % 86400.0),)).fetchone()[0])


def replies_today(conn: sqlite3.Connection) -> int:
    """Replies in the own-post ledger this UTC day."""
    now = hand.now()
    return int(conn.execute("SELECT count(*) FROM x_posts WHERE kind = 'reply' AND created_at >= ?",
                            (now - (now % 86400.0),)).fetchone()[0])


def reply_cap() -> int:
    """`X_REPLIES_MAX_PER_DAY`: replies a UTC day, 50 unless it says otherwise."""
    return int(number_setting("X_REPLIES_MAX_PER_DAY", DEFAULT_REPLIES_MAX_PER_DAY, 0, 1000))


def reply_reserve() -> int:
    """How many of today's reply slots a cold reply cannot spend.

    `X_REPLY_RESERVE`, default 20, clamped to the total cap. 0 turns the
    reserve off. This is a ceiling on cold replies, not a second reply cap:
    people already talking to the account can still use all `reply_cap()`.
    """
    return min(reply_cap(), int(number_setting("X_REPLY_RESERVE", DEFAULT_REPLY_RESERVE, 0, reply_cap())))


def answered_author(conn: sqlite3.Connection, target: Mapping[str, Any]) -> bool:
    """Whether this author answered a stored post of ours before TARGET.

    Merely mentioning the account before does not make an author warm. The
    receipt is the parent id in their stored post naming one of our posts in
    the reply ledger. A missing mention ledger is not evidence that they
    never answered, so that case fails open.
    """
    if not _has_table(conn, "x_mentions"):
        return True
    author_id = str(target.get("authorId") or "")
    username = str(target.get("authorUsername") or "").lower()
    if not author_id and not username:
        return False
    rows = conn.execute(
        "SELECT post FROM x_mentions WHERE id != ? AND ((? != '' AND author_id = ?)"
        " OR (? != '' AND lower(author_username) = ?))",
        (str(target.get("id") or ""), author_id, author_id, username, username),
    ).fetchall()
    parents = set()
    for row in rows:
        try:
            post = json.loads(row["post"] or "{}")
        except (TypeError, ValueError):
            continue
        parent = str(post.get("inReplyToId") or "") if isinstance(post, Mapping) else ""
        if parent:
            parents.add(parent)
    if not parents:
        return False
    marks = ",".join("?" * len(parents))
    return conn.execute(
        f"SELECT 1 FROM x_posts WHERE id IN ({marks}) LIMIT 1", tuple(parents),
    ).fetchone() is not None


def cold_reply(conn: sqlite3.Connection, target: Mapping[str, Any], account: Mapping[str, Any]) -> bool:
    """Whether TARGET is a cold reply in somebody else's thread.

    A direct mention, a reply to one of my posts, or a post in a thread
    rooted at one of mine is a conversation with the account, not cold
    traffic. So is an author who answered one of my posts before. Only the
    remaining case spends the unreserved part of the daily cap. This deliberately
    uses the target X returned, not a model-supplied classification.
    """
    post_id = str(target.get("id") or "")
    me = str(account.get("id") or "")
    if me and str(target.get("inReplyToUserId") or "") == me:
        return False
    parent = str(target.get("inReplyToId") or "")
    if not parent:
        # A post that answers nothing is a direct mention, even when this is
        # the author's first stored mention and the ledger has no history.
        return False
    if answered_author(conn, target):
        return False
    root = str(target.get("conversationId") or "")
    if parent and conn.execute(
            "SELECT 1 FROM x_posts WHERE id = ? AND kind IN ('post', 'reply', 'quote', 'thread')", (parent,)).fetchone():
        return False
    if root and root != post_id and conn.execute(
            "SELECT 1 FROM x_posts WHERE id = ? AND kind IN ('post', 'quote', 'thread')", (root,)).fetchone():
        return False
    return True


def check_reply_cap(conn: sqlite3.Connection, *, cold: bool = False) -> None:
    """Refuses a reply once today's (UTC) are at `reply_cap()`, or a cold
    reply once the unreserved share is spent. Run under the replying lock
    with the pacing, before DRY_RUN, like every rule. `cold` is false for a
    thread continuation and for a conversation with the account; the total
    cap still applies in both cases."""
    cap, sent = reply_cap(), replies_today(conn)
    if sent >= cap:
        raise hand.Refused(
            f"{sent} repl{'y' if sent == 1 else 'ies'} went out today (UTC) and the cap is {cap}. Nothing was "
            "published; replies start again tomorrow.",
            rule="reply_cap",
            sent_today=sent,
            cap=cap,
        )
    reserve = reply_reserve()
    cold_cap = cap - reserve
    if cold and sent >= cold_cap:
        raise hand.Refused(
            f"{sent} replies went out today (UTC), reaching the cold-reply share of {cold_cap}. The last {reserve} "
            "slots are reserved for people already talking to the account. Nothing was published; a direct mention, "
            "a reply in my thread, or an author with an earlier conversation can still use them.",
            rule="cold_reply_share",
            sent_today=sent,
            cap=cold_cap,
            reply_cap=cap,
            reserve=reserve,
        )


def quote_cap() -> int:
    """`X_QUOTES_MAX_PER_DAY`: the one setting for quotes a UTC day, read by
    the posting rule and by `peer-suggest`'s early skip."""
    return int(number_setting("X_QUOTES_MAX_PER_DAY", DEFAULT_QUOTES_MAX_PER_DAY, 0, 12))


def check_daily_cap(conn: sqlite3.Connection, kind: str = "post") -> None:
    """Own posts of `kind`'s lane today (UTC): original posts against
    `X_POSTS_MAX_PER_DAY`, quotes against `X_QUOTES_MAX_PER_DAY`. Run under
    the posting lock with the gap. Replies are not counted."""
    now = hand.now()
    day_start = now - (now % 86400.0)
    if _lane(kind) == "quote":
        cap, sent = quote_cap(), quotes_today(conn)
        if sent >= cap:
            raise hand.Refused(
                f"{sent} quote(s) went out today (UTC) and the cap is {cap}. Nothing was published; "
                "the next quote is tomorrow.",
                rule="quote_cap",
                sent_today=sent,
                cap=cap,
            )
        return
    cap = int(number_setting("X_POSTS_MAX_PER_DAY", DEFAULT_POSTS_MAX_PER_DAY, 0, 24))
    sent = conn.execute(
        f"SELECT count(*) FROM x_posts WHERE {LANE_ROWS['post']} AND created_at >= ?", (day_start,)
    ).fetchone()[0]
    if sent >= cap:
        raise hand.Refused(
            f"{sent} own post(s) went out today (UTC) and the cap is {cap}. Nothing was published; "
            "the next slot is tomorrow.",
            rule="daily_cap",
            sent_today=int(sent),
            cap=cap,
        )


# --- the voice ------------------------------------------------------------------------------

#: A reply is one line: past this many characters it is a lecture.
REPLY_MAX_LENGTH = 180
#: A reply is one or two sentences, the way a person texts back. A third is
#: the chatbot explaining itself (`X_REPLY_MAX_SENTENCES`).
REPLY_MAX_SENTENCES = 2
#: Where one sentence ends and the next begins: a run of . ! ? (an ellipsis
#: is one end) followed by space and more words. "$1.5" has no space after
#: the dot, so a number is never a sentence end.
_SENTENCE_END = re.compile(r"[.!?…]+(?=\s+\S)")
#: The opener before a colon that makes a "verdict: ..." reveal: one to four
#: plain words at the very start, then a colon and a space.
_COLON_REVEAL = re.compile(r"^(?:[a-z][a-z'’]*\s){0,3}[a-z][a-z'’]*:\s", re.IGNORECASE)
_LEADING_HANDLES = re.compile(r"^(?:@\w+\s*)+")
_FIRST_WORD = re.compile(r"[A-Za-z][A-Za-z'’]*")
_AGENT_LABEL = re.compile(r"autonomous\s+ai\s+agent", re.IGNORECASE)
#: A post that asks what the account is: then saying so is the honest answer.
_ASKS_WHAT = re.compile(r"\b(?:ai|a\.i\.|bot|robot|agent|human|real person|llm|automated|machine)\b|\b(?:what|who)\s+(?:are|r)\s+(?:you|u)\b|\bwhat\s+(?:is|are)\s+(?:this|you)\b", re.IGNORECASE)


def _opens_with_emoji(text: str) -> bool:
    try:
        from ..guard.style import _EMOJI_SEQUENCE
    except ImportError:  # no guard installed: publish refuses everything anyway
        return False
    return _EMOJI_SEQUENCE.match(text) is not None


def _capitalised(text: str) -> str | None:
    """The first word when it starts with a capital and is not an acronym
    (GOAT, AI, $TINY are fine; "Tricky", "I" and "The" are not)."""
    word = _FIRST_WORD.search(text)
    if word is None or not word.group()[0].isupper():
        return None
    letters = [c for c in word.group() if c.isalpha()]
    return None if len(letters) >= 2 and all(c.isupper() for c in letters) else word.group()


def sentences(text: str) -> int:
    """How many sentences a draft holds, by its sentence ends (`_SENTENCE_END`)."""
    body = text.strip()
    return (len(_SENTENCE_END.findall(body)) + 1) if body else 0


def check_voice(text: str, kind: str, asked: str = "") -> None:
    """Refuse a draft that reads like a chatbot, by the tics SOUL.md names
    ("tics that out you as a bot"), with the tic in the reason so the
    rewrite fixes it. Taste, measured: each rule here is one the account's
    own replies broke dozens of times (44 of 60 opened with the same emoji,
    29 ran a colon reveal). `kind` is post, quote or reply; `asked` is the
    text of the post a reply answers, which lets it say what it is when that
    post asks (SOUL.md: identify when asked)."""
    if not hand.flag("X_VOICE_CHECK", True):
        return
    body = _LEADING_HANDLES.sub("", text.strip(), count=1).strip()
    problem = None
    if _opens_with_emoji(body):
        problem = "it opens with an emoji, the way a chatbot opens every reply; start on the words"
    elif _COLON_REVEAL.match(body):
        problem = 'it opens on a colon reveal ("verdict: ...", "bottleneck: ..."); just say the thing'
    elif "—" in body or "–" in body:
        problem = "it has an em or en dash; rewrite the sentence without it"
    elif (word := _capitalised(body)) is not None:
        problem = f'it starts with a capital ("{word}"); teeny writes in lowercase'
    if problem is None and kind == "reply":
        if _AGENT_LABEL.search(body) and not _ASKS_WHAT.search(asked or ""):
            problem = 'it calls itself an "autonomous AI agent" nobody asked about; cut the label'
        elif utf16_length(body) > (limit := int(number_setting("X_REPLY_MAX_LENGTH", REPLY_MAX_LENGTH, 80, 25_000))):
            problem = f"it is {utf16_length(body)} characters; a reply is one line, at most {limit}"
        elif (count := sentences(body)) > (most := int(number_setting("X_REPLY_MAX_SENTENCES", REPLY_MAX_SENTENCES, 1, 20))):
            problem = f"it is {count} sentences; a person texts back one or two, at most {most}. keep the best one"
    if problem:
        raise hand.Refused(f"this reads like a chatbot: {problem}. Nothing was published.", rule="voice", rewrite=True)


# --- quotes of somebody else's post ----------------------------------------------------------


#: What an outward quote never carries: a cashtag, `TINY` in capitals, a
#: Solana mint (base58, 32 to 44 characters), an EVM contract address, or
#: pump.fun. Teeny's own token is for its own posts and for whoever asks.
_OUTWARD = (
    ("a cashtag", re.compile(r"(?<![A-Za-z0-9_$])\$[A-Za-z][A-Za-z0-9_]{0,15}")),
    ("TINY", re.compile(r"(?<![A-Za-z0-9_])TINY(?![A-Za-z0-9_])")),
    ("a contract address", re.compile(r"(?<![A-Za-z0-9])0x[0-9a-fA-F]{40}(?![0-9a-fA-F])")),
    ("a mint address", re.compile(r"(?<![1-9A-HJ-NP-Za-km-z])[1-9A-HJ-NP-Za-km-z]{32,44}(?![1-9A-HJ-NP-Za-km-z])")),
    ("pump.fun", re.compile(r"pump\s*\.?\s*fun", re.IGNORECASE)),
)


def check_outward(text: str) -> None:
    """A quote of somebody else's post goes out to their community, so it
    names no ticker, address or launchpad: refused, with a rewrite asked
    for, whatever the guard allowed."""
    for what, pattern in _OUTWARD:
        if pattern.search(text):
            raise hand.Refused(
                f"a quote of somebody else's post carries no ticker, address or launchpad, and this one has {what}. "
                "Nothing was published; say it without.",
                rule="outward_ticker",
                found=what,
                rewrite=True,
            )


def community_only() -> bool:
    """`X_QUOTE_COMMUNITY_ONLY`, default on: a quote of somebody else's post
    goes out only when they are part of my community (`is_community`)."""
    return hand.flag("X_QUOTE_COMMUNITY_ONLY", True)


def _has_table(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone() is not None


def is_community(conn: sqlite3.Connection, author_id: str) -> bool:
    """Whether `author_id` has talked to me: mentioned or replied to me on X
    (x_mentions), or written to me in a DM (x_dm_conversations with an
    inbound message). The ledgers the mentions and DM hands keep; an account
    that only shows up in a trending story is nobody I know."""
    if _has_table(conn, "x_mentions") and conn.execute(
            "SELECT 1 FROM x_mentions WHERE author_id = ? LIMIT 1", (author_id,)).fetchone():
        return True
    if _has_table(conn, "x_dm_conversations") and conn.execute(
            "SELECT 1 FROM x_dm_conversations WHERE participant_id = ? AND last_inbound_at IS NOT NULL LIMIT 1",
            (author_id,)).fetchone():
        return True
    return False


#: The $TINY mint on Solana, as people paste it (TINY_MINT in
#: secrets/teeny.env overrides it, as it does for the wallet).
DEFAULT_TINY_MINT = "2AF7CqwieUjUPALL7icuZtL3X7wENdjUjGBMmfV2pump"
_CASHTAG = re.compile(r"(?<![A-Za-z0-9_])\$tiny(?![A-Za-z0-9_])", re.IGNORECASE)


def tiny_mint() -> str:
    return hand.setting("TINY_MINT", DEFAULT_TINY_MINT) or DEFAULT_TINY_MINT


def talks_tiny(text: str | None) -> bool:
    """Whether TEXT talks about $TINY: the cashtag, or the mint itself."""
    return bool(text) and (bool(_CASHTAG.search(text)) or tiny_mint() in text)


def tiny_search_query(handle: str) -> str:
    """The X search for HANDLE's own posts about $TINY in the last 7 days."""
    return f"from:{handle.lstrip('@')} ($TINY OR {tiny_mint()})"


TINY_SEARCH_DAYS = 7


def _is_their_recent_tiny_post(post: Any, author_id: str) -> bool:
    """A search hit counts only if it is by this very account (a handle can
    change hands, so the author id must match), is at most 7 days old (a
    cached search outlives its window), and talks about $TINY. A hit with no
    readable time is refused."""
    if not isinstance(post, dict) or str(post.get("authorId")) != str(author_id) or not talks_tiny(post.get("text")):
        return False
    try:
        made = datetime.fromisoformat(str(post.get("createdAt")).replace("Z", "+00:00"))
    except ValueError:
        return False
    if made.tzinfo is None:
        made = made.replace(tzinfo=timezone.utc)
    return hand.now() - TINY_SEARCH_DAYS * 86400.0 <= made.timestamp() <= hand.now() + 300


def check_community(conn: sqlite3.Connection, author_id: str, handle: str | None = None, text: str | None = None,
                    search: Any = None) -> None:
    """A quote is for my community, never the general news (2026-12-01: my
    mind quoted trending stories, a quantum-crypto paper and a lab CEO, as
    growth moves). My community is whoever talked to me (`is_community`)
    and whoever talks about $TINY: the post being quoted names it (`text`,
    the cashtag or the mint), or X's search finds the author posting about it
    in the last 7 days (`search(query)` returns those posts). My own posts
    always may be quoted. Off with X_QUOTE_COMMUNITY_ONLY=0."""
    if not community_only() or is_community(conn, author_id) or talks_tiny(text):
        return
    searched = "no handle to search"
    if handle and search is not None:
        try:
            if any(_is_their_recent_tiny_post(p, author_id) for p in search(tiny_search_query(handle)) or []):
                return
            searched = "X's search finds no post of theirs about $TINY in the last 7 days"
        except XPaused:
            raise  # X is paused: not knowing yet is no verdict on the author
        except Exception as exc:  # noqa: BLE001 - a failed search is no proof of community
            searched = f"X's search failed ({type(exc).__name__})"
    who = f"@{handle}" if handle else f"account {author_id}"
    raise hand.Refused(
        f"community only: {who} has never mentioned me, replied to me or written to me, this post does not talk about "
        f"$TINY, and {searched}, so a quote of it is the general news, not my community. Nothing was published. Quote "
        "someone who talks to me or about $TINY, or post about my own progress instead.",
        rule="community",
        author_id=author_id,
    )


def check_peer_rotation(conn: sqlite3.Connection, author_id: str, author_of: Any) -> None:
    """No second quote of `author_id` inside PEER_ROTATION_DAYS. A quote
    recorded before the ledger kept its author is looked up with
    `author_of(post_id)` (the read cache: a quoted post was read before)."""
    now = hand.now()
    since = now - PEER_ROTATION_DAYS * 86400.0
    add_tag_columns(conn)
    rows = conn.execute(
        "SELECT id, quote_of, quote_author, created_at FROM x_posts WHERE kind = 'quote' AND created_at >= ?"
        " ORDER BY created_at DESC",
        (since,),
    ).fetchall()
    for row in rows:
        quoted = row["quote_author"]
        if quoted is None and row["quote_of"]:
            quoted = author_of(row["quote_of"])
        if quoted == author_id:
            posted_at, next_at = iso(row["created_at"]), iso(row["created_at"] + PEER_ROTATION_DAYS * 86400.0)
            raise hand.Refused(
                f"peer rotation: quote {row['id']} ({posted_at}) already quoted this author; the next quote of them "
                f"may go out at {next_at}. Nothing was published; quote somebody else.",
                rule="peer_rotation",
                last_quote_id=row["id"],
                last_quoted_at=posted_at,
                next_at=next_at,
            )


def record_post(
    conn: sqlite3.Connection,
    post_id: str,
    kind: str,
    text: str,
    in_reply_to: str | None = None,
    quote_of: str | None = None,
    media: Sequence[str] = (),
    created_at: float | None = None,
    format: str | None = None,
    experiment: int | None = None,
    anchor: str | None = None,
    thread_of: str | None = None,
    quote_author: str | None = None,
    quote_handle: str | None = None,
    producer: str | None = None,
    storyline: str | None = None,
    shape: str | None = None,
    pitch_id: str | None = None,
) -> None:
    """The own-post ledger. The hand writes it; `cadence` reads it. `format`
    and `experiment` are the lab tags (teeny_hands/tags.py); `anchor` is what
    an own post is about (`check_anchor`), None on a reply. `thread_of` is the
    head's id on a thread continuation (kind `thread`), None elsewhere; `quote_author` is the id of the account a quote
    quoted (`check_peer_rotation`) and `quote_handle` its handle. `producer`, `storyline`, `shape` and
    `pitch_id` say who made it and from what (`studio_tags`)."""
    add_tag_columns(conn)
    conn.execute(
        "INSERT OR REPLACE INTO x_posts"
        " (id, kind, text, in_reply_to, quote_of, media, created_at, format, experiment, anchor, thread_of, quote_author,"
        " quote_handle, producer, storyline, shape, pitch_id)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (post_id, kind, text, in_reply_to, quote_of, json.dumps(list(media)),
         hand.now() if created_at is None else created_at, format, experiment, anchor, thread_of, quote_author,
         quote_handle.lower() if quote_handle else None, producer, storyline, shape, pitch_id),
    )


def record_like(conn: sqlite3.Connection, post_id: str) -> None:
    """The likes ledger: one row per post the account liked, the first time."""
    conn.execute("INSERT OR IGNORE INTO x_likes (post_id, liked_at) VALUES (?, ?)", (post_id, hand.now()))


# --- replies --------------------------------------------------------------------------------


def check_not_own(target: Mapping[str, Any], account_id: str) -> None:
    """Never answer the account's own post: a self-reply is the failure that
    compounds (reply/job.rs:534). Not knowing who wrote it fails closed."""
    author = target.get("authorId")
    if not author or not account_id:
        raise hand.Refused(
            f"could not tell who wrote post {target.get('id')}, so nothing was published", rule="self"
        )
    if author == account_id:
        raise hand.Refused("refused: the account wrote this post; never reply to it", rule="self")


#: How much of a post X counts when it decides whether the post tagged the account.
TAG_WINDOW = 280


def tags_account(text: Any, username: Any) -> bool:
    """Whether `text` tags @username. The one test for "this post summoned the
    account by name", shared by the reply gate and the mentions queue, so a
    mention the queue offers is one the gate will accept."""
    if not username:
        return False
    return bool(re.search(rf"(?<![A-Za-z0-9_])@{re.escape(str(username))}(?![A-Za-z0-9_])", str(text or ""), re.IGNORECASE))


def check_engaged_first(
    conn: sqlite3.Connection,
    target: Mapping[str, Any],
    account: Mapping[str, Any],
    author_of: Any,
    fresh: Any = None,
) -> None:
    """A reply answers only somebody who summoned the account, which is what
    X itself checks: since 2026-02-23 `POST /2/tweets` refuses an API reply
    with a 403 ("Authorization Error") unless the post's author tagged the
    account or quoted one of its posts. So the target must reply to the
    account, tag it in its text, quote one of its posts, or sit in the
    conversation under one of its own posts (the ledger's, else the root's
    author, looked up with `author_of(post_id)`).

    Being a stored mention (`x_mentions`) is not enough by itself. X's
    webhook sends `post.mention.create` for a long post that tags the account
    only past its first 280 characters (the `note_tweet` part, which `text`
    leaves out), and X's reply check does not count that tag: every 403 of
    2026-11-26 and 27 was such a post. The tag has to be in `text`.

    A post that neither tags nor replies to the account may still quote one
    of its posts, and a copy that does not say what it quotes (the webhook's,
    or one read through twitr, which drops quote references) is not proof it
    quotes nothing, so that one post is read again (`fresh(post_id)`) before it is
    refused. `quotedId` of "" says the post was read again and quotes nothing,
    so that answer is not asked for twice; a failed re-read raises."""
    post_id = str(target.get("id") or "")
    me = account.get("id")
    if me and target.get("inReplyToUserId") == me:
        return
    username = account.get("username")
    if tags_account(target.get("text"), username):
        return
    root = target.get("conversationId")
    # The ledger answers without a read, so it goes before the paid quote
    # re-read: a post under one of the account's own posts qualifies even when
    # that re-read would have failed.
    if root and root != post_id:
        if conn.execute("SELECT 1 FROM x_posts WHERE id = ? AND kind IN ('post', 'quote')", (root,)).fetchone():
            return
    quoted = target.get("quotedId")
    if quoted is None and fresh is not None:
        # A read that fails (a rate limit, an outage) raises here and is not
        # caught: the quote is then unknown, not absent, so the reply stays
        # blocked without a permanent refusal and the mention stays pending
        # for a later run.
        again = fresh(post_id)
        quoted = again.get("quotedId") if again else None
    if quoted:
        if conn.execute("SELECT 1 FROM x_posts WHERE id = ?", (quoted,)).fetchone():
            return
        if me and author_of(quoted) == me:
            return
    if root and root != post_id and me and author_of(root) == me:
        return
    raise hand.Refused(
        f"post {post_id} never summoned the account: its text does not tag @{username or 'the account'} (a tag past the "
        "first 280 characters of a long post does not count), it does not reply to the account or quote one of its "
        "posts, and it is not under one of its posts. X refuses an API reply to such a post (403), so nothing was "
        "published; this post cannot be answered by reply.",
        rule="unsolicited",
    )


#: The note on an `x_replies` row X refused with a 403 (`note_reply_refused`).
REFUSED_BY_X = "refused by X: "


def check_not_replied(conn: sqlite3.Connection, in_reply_to: str) -> None:
    """A post gets one reply. A row with a reply id is answered; a row
    without one is a reply whose fate is unknown (X timed out or failed
    mid-call, or the hand died), and is not risked twice."""
    row = conn.execute("SELECT reply_id, note FROM x_replies WHERE in_reply_to = ?", (in_reply_to,)).fetchone()
    if row is None:
        return
    if not row["reply_id"] and str(row["note"] or "").startswith(REFUSED_BY_X):
        raise hand.Refused(
            f"X already refused a reply to post {in_reply_to} ({row['note'][len(REFUSED_BY_X):]}); it refuses the same "
            "post the same way every time, so nothing was sent. Leave this post unanswered.",
            rule="x_refused",
        )
    if row["reply_id"]:
        raise hand.Refused(
            f"already replied to post {in_reply_to} (reply {row['reply_id']}); a post gets one reply",
            rule="replied",
            reply_id=row["reply_id"],
        )
    raise hand.Refused(
        f"a reply to post {in_reply_to} may already have gone out (X did not confirm it); not replying again",
        rule="replied",
    )


def claim_reply(conn: sqlite3.Connection, in_reply_to: str) -> None:
    """Claims the post's one reply, before X is called, so a crash between
    X answering and the record can never lead to a second reply."""
    conn.execute("INSERT INTO x_replies (in_reply_to, claimed_at) VALUES (?, ?)", (in_reply_to, hand.now()))


def release_reply(conn: sqlite3.Connection, in_reply_to: str) -> None:
    """X said no, so nothing went out and the post may be answered later."""
    conn.execute("DELETE FROM x_replies WHERE in_reply_to = ? AND reply_id IS NULL", (in_reply_to,))


def note_reply_refused(conn: sqlite3.Connection, in_reply_to: str, error: str) -> None:
    """X answered a reply with a 403: nothing went out, and X refuses that
    post the same way on every try (the author did not summon the account,
    limits who may reply, or blocks it). The claim stays, marked, so
    `check_not_replied` refuses a retry before it reaches X."""
    conn.execute("UPDATE x_replies SET note = ? WHERE in_reply_to = ?", ((REFUSED_BY_X + error)[:300], in_reply_to))


def note_reply_in_doubt(conn: sqlite3.Connection, in_reply_to: str, note: str) -> None:
    conn.execute("UPDATE x_replies SET note = ? WHERE in_reply_to = ?", (note[:300], in_reply_to))


def record_reply_id(conn: sqlite3.Connection, in_reply_to: str, reply_id: str) -> None:
    """The reply is out: said first, before anything else can fail or stop."""
    conn.execute(
        "UPDATE x_replies SET reply_id = ?, replied_at = ? WHERE in_reply_to = ?",
        (reply_id, hand.now(), in_reply_to),
    )


# --- pacing ---------------------------------------------------------------------------------


def gap_ms(minimum: int, maximum: int, roll: float) -> int:
    """The gap between two published replies, random within
    `minimum..=maximum`: a fixed gap is its own signature. Never below the
    minimum, whatever the range says; a zero minimum turns pacing off."""
    if minimum == 0:
        return 0
    maximum = max(maximum, minimum)
    return round(minimum + roll * (maximum - minimum))


def check_pacing(conn: sqlite3.Connection) -> None:
    """Refuses a reply before the gap since the last one is up, with how long
    to wait. The caller waits, not the hand: a sleeping hand holds the
    replying lock and the job's slot."""
    row = conn.execute("SELECT next_at FROM x_pacing WHERE lane = 'reply'").fetchone()
    if row is None:
        return
    wait = row["next_at"] - hand.now()
    if wait > 0:
        raise hand.Refused(
            f"pacing: the next reply may go out in {wait:.1f}s; wait and try again",
            rule="pacing",
            wait_seconds=round(wait, 3),
            next_at=iso(row["next_at"]),
        )


def advance_pacing(conn: sqlite3.Connection, roll: float) -> None:
    """A reply went out now: the next one waits a fresh random gap, rolled
    here and kept, so every process sees the same one."""
    minimum = int(number_setting("REPLY_MIN_INTERVAL_MS", 30_000, 0, 3_600_000))
    maximum = int(number_setting("REPLY_MAX_INTERVAL_MS", 60_000, 0, 3_600_000))
    now = hand.now()
    conn.execute(
        "INSERT OR REPLACE INTO x_pacing (lane, last_at, next_at) VALUES ('reply', ?, ?)",
        (now, now + gap_ms(minimum, maximum, roll) / 1000.0),
    )
