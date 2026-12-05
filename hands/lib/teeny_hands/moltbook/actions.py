"""The only way hands/moltbook writes. Every action runs, in this one
invocation: the body's shape, the guard on every word it would publish
(`check_fields`, surface moltbook), the rules (`rules`), DRY_RUN, Moltbook,
the ledger, and Moltbook's verification challenge.

The comment rules, on top of the limits in `rules`:
- never twice on one post, except to answer a reply to Teeny (a comment
  whose parent is Teeny's comment, or a comment on Teeny's own post), and
  never twice to the same comment;
- never on Teeny's own post except as its first comment, when nobody else
  has commented yet;
- never under a comment already at Moltbook's drawing depth (rules.MAX_REPLY_DEPTH):
  a reply there is not shown to anyone;
- never a top-level comment on another agent's post older than
  `MOLTBOOK_MAX_COMMENT_AGE_HOURS` (6): such a comment lands far down a
  thread nobody reads again (`too_old`). Replies (parent_id), Teeny's own
  posts and a post that names Teeny are exempt, and so is a post whose age
  Moltbook does not say.

Every comment rule that does not need the words runs before the guard reads
them (`precheck_comment`): the ids, the limits and the cap, the post and its
thread read fresh, the room for crypto words. A refusal there carries a
`next` and spends nothing: no judge turn, no cap, no challenge. Under the
write lock they run again, on the same read of the thread.

A comment or upvote naming a shortened id (a UUID's first characters, as
Teeny's memory writes them) is refused before anything is sent (`short_id`),
and so is any other shape of a UUID's hex and dashes (`not_uuid`),
and so is one that puts an id in the wrong field, when this box already knows
what the id is (`_known_comment`, `_known_post`): a comment's id as post_id
(`comment_as_post`), a post's id as parent_id or as an upvote's comment_id
(`post_as_parent`, `post_as_comment`). The refusal names the id that goes in
each field, when it is known here; nothing is guessed or corrected. A 404
from Moltbook on the post says what a 404 means there.

Under DRY_RUN nothing is written anywhere: Moltbook, the ledger or the
lockout counter. The answer says what would have happened (`would_*`), after
every rule ran. Reads a rule needs (the post, its comments, a submolt's
crypto setting) still happen.

The content's id is recorded the moment Moltbook returns it, before its
challenge is answered, so a crash between the two never forgets a post. A
ledger write that fails after a write is logged, never raised: an error then
would invite a retry of something already done.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import string
import sys
from datetime import datetime, timezone
from typing import Any, Literal, Mapping

from .. import hand, stimuli, tags
from ..rest import RestApi, RestError, quote
from . import challenge, client, exchanges, model_read, owed, reads, retell, rules

try:
    # Imported by name, so a test can stand in for the other hand's gate.
    from ..guard.gate import check_fields
except ImportError:  # the guard hand is not installed: nothing is published

    def check_fields(fields: Mapping[str, str], **_: Any) -> Any:
        raise hand.HandError("the content guard (hands/guard) is not installed, so nothing can be published")


POST_TYPES = ("text", "link", "image")
Json = dict[str, Any]


# --- the body ---------------------------------------------------------------------------------


def _body(body: Any, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict[str, Any]:
    if not isinstance(body, Mapping):
        raise hand.HandError(f"stdin must be a JSON object with {', '.join(required) or ', '.join(optional)}")
    unknown = sorted(set(body) - {*required, *optional})
    if unknown:
        raise hand.HandError(f"unknown field(s) in the body: {', '.join(unknown)}")
    for key in required:
        if key not in body:
            raise hand.HandError(f'"{key}" is required')
    return dict(body)


def _string(body: Mapping[str, Any], key: str, required: bool = True) -> str | None:
    value = body.get(key)
    if value is None and not required:
        return None
    if not isinstance(value, str) or not value.strip():
        if not required and value == "":
            return None
        raise hand.HandError(f'"{key}" must be a non-empty string')
    return value


#: Moltbook's ids are UUIDs. A leading slice of one (Teeny's memory and
#: journal shorten them, "post 8e2395c9") names nothing Moltbook knows, and it
#: answers a bare 400 the mind cannot learn from: refused here, by name.
_UUID_SHAPE = "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
_UUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
_UUID_CHARS = set(string.hexdigits) | {"-"}

#: What to do instead, for each rule a comment is refused by before anything
#: is spent (`precheck_comment`): the refusal's `next`.
NEXT = {
    "short_id": "copy the whole id (36 characters) from this beat's own listing; never one from memory",
    "not_uuid": "copy the whole id (36 characters) from this beat's own listing; never one from memory",
    "no_such_post": "read the post again (hands/moltbook post ID); a comment's id goes in parent_id, with its post's id as post_id",
    "comment_as_post": "send the comment's id as parent_id, with the id of the post it is on as post_id",
    "post_as_parent": "leave parent_id out to comment on the post itself; parent_id is only the comment being answered",
    "unknown_parent": "read the thread fresh (hands/moltbook comments POST_ID --sort new) and answer a comment it shows, or let it go",
    "parent_gone": "let it go: the comment was deleted",
    "too_deep": "answer higher up the thread, where it is drawn, or let it go",
    "own_comment": "answer the other agent's comment, never Teeny's own",
    "own_post": "answer a comment on it (parent_id) instead",
    "once_per_post": "answer a reply to Teeny there, or let it go: Teeny comments once on a post",
    "once_per_parent": "nothing: Teeny already answered that comment",
    "too_old": "comment on a newer post (hands/moltbook feed --sort new --max-age-hours 3)",
    "crypto": "say it without the crypto words, or say it in a submolt that allows crypto",
}


def _full_id(value: str, what: str) -> str:
    """The id, unless it is a UUID cut short (8 or more of its first
    characters, not all 36: `short_id`) or smeared (hex and dashes of a
    UUID's makings in any other shape, such as 37 characters or six groups:
    `not_uuid`). Anything else that is not a UUID names nothing Moltbook
    knows either; the live read refuses it before a word is drafted
    (`no_such_post`, `unknown_parent`)."""
    short = 8 <= len(value) < len(_UUID_SHAPE) and all(
        c == "-" if s == "-" else c in string.hexdigits for c, s in zip(value, _UUID_SHAPE)
    )
    if short:
        raise hand.Refused(
            f'"{what}" {value} is a shortened id: Moltbook ids are whole UUIDs (36 characters, four dashes)'
            " and it does not know this one. Use the full id from the batch, not a short one from memory",
            rule="short_id", rewrite=True, field=what, next=NEXT["short_id"],
        )
    if len(value) >= 8 and set(value) <= _UUID_CHARS and not _UUID.match(value):
        raise hand.Refused(
            f'"{what}" {value[:60]} is not a whole Moltbook id: a UUID is 36 characters in five groups'
            " (8-4-4-4-12). Copy it character for character from a fresh listing",
            rule="not_uuid", rewrite=True, field=what, next=NEXT["not_uuid"],
        )
    return value


# --- which kind an id is ------------------------------------------------------------------------
#
# Moltbook answers a comment's id sent as a post's with a bare 404 (live,
# 2026-11-15: the mind read it as "the stored id is dead" and parked two
# replies it owed). What this box has already seen says which is which: Teeny's
# own comments and posts, the inbox's Moltbook comments (their payload carries
# the post id), held comments, and the read cache's comment trees and posts.


def _rows(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...]) -> list[Any]:
    """The rows, or none when the table is not there (yet)."""
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return []


def _cached(conn: sqlite3.Connection, kind: str, needle: str) -> list[Any]:
    """The read cache's answers of `kind` that mention `needle`, parsed."""
    out = []
    for (value,) in _rows(conn, f"SELECT value FROM {reads.CACHE.table} WHERE kind = ? AND instr(value, ?) > 0",
                          (kind, needle)):
        try:
            out.append(json.loads(value))
        except ValueError:
            continue
    return out


def _known_comment(conn: sqlite3.Connection, cid: str) -> tuple[bool, str | None]:
    """Whether `cid` is a comment's id this box has seen, and its post's id
    when that is known too."""
    known = False
    for sql in ("SELECT post_id FROM moltbook_comments WHERE comment_id = ?",
                "SELECT post_id FROM moltbook_held WHERE comment_id = ?"):
        for (post_id,) in _rows(conn, sql, (cid,)):
            known = True
            if post_id:
                return True, str(post_id)
    inbox = stimuli.db()
    for (payload,) in _rows(inbox, "SELECT payload FROM stimuli WHERE id = ?", (f"moltbook:comment:{cid}",)):
        known = True
        try:
            post_id = json.loads(payload or "{}").get("post_id")
        except (ValueError, AttributeError):
            post_id = None
        if isinstance(post_id, str) and post_id:
            return True, post_id
    for got in _cached(conn, "comments", cid):
        if not isinstance(got, Mapping):
            continue
        for node, _ in _walk(got.get("comments")):
            if str(node.get("id")) == cid:
                known = True
                post_id = node.get("post_id") or got.get("post_id")
                if isinstance(post_id, str) and post_id:
                    return True, post_id
    return known, None


def _known_post(conn: sqlite3.Connection, pid: str) -> bool:
    """Whether `pid` is a post's id this box has seen."""
    for sql in ("SELECT 1 FROM moltbook_posts WHERE post_id = ? LIMIT 1",
                "SELECT 1 FROM moltbook_comments WHERE post_id = ? LIMIT 1",
                "SELECT 1 FROM moltbook_held WHERE post_id = ? LIMIT 1"):
        if _rows(conn, sql, (pid,)):
            return True
    inbox = stimuli.db()
    for (payload,) in _rows(inbox, "SELECT payload FROM stimuli WHERE surface = 'moltbook' AND instr(payload, ?) > 0", (pid,)):
        try:
            if json.loads(payload or "{}").get("post_id") == pid:
                return True
        except (ValueError, AttributeError):
            continue
    for got in _cached(conn, "comments", pid):
        if isinstance(got, Mapping) and got.get("post_id") == pid:
            return True
    for got in _cached(conn, "post", pid):
        the_post = reads._pick(got, "post", "data")
        if isinstance(the_post, Mapping) and str(the_post.get("id")) == pid:
            return True
    return False


def _comment_as_post(conn: sqlite3.Connection, pid: str, to: str) -> None:
    """Refuses a comment's id named as a post's (`to`: what the call was for)."""
    known, its_post = _known_comment(conn, pid)
    if not known or _known_post(conn, pid):
        return
    if to == "upvote":
        fix = f'to upvote it, send "comment_id": "{pid}" instead of "post_id"'
    elif its_post:
        fix = f'to answer it, send "parent_id": "{pid}" with "post_id": "{its_post}" (the post it is on)'
    else:
        fix = (f'to answer it, send "parent_id": "{pid}" with its post\'s id as "post_id";'
               " its post's id is not known here, so read the post the comment came from")
    raise hand.Refused(f"{pid} is a comment, not a post: {fix}", rule="comment_as_post", rewrite=True,
                       field="post_id", **({"its_post_id": its_post} if its_post else {}))


def _post_as_comment(conn: sqlite3.Connection, cid: str, field: str, post_id: str | None = None) -> None:
    """Refuses a post's id named as a comment's (`field`: parent_id, or an upvote's comment_id)."""
    if cid != post_id and (not _known_post(conn, cid) or _known_comment(conn, cid)[0]):
        return
    if field == "parent_id":
        fix = (f'to comment on the post itself, send "post_id": "{cid}" and leave parent_id out;'
               " parent_id is only ever the id of the comment being answered")
        rule = "post_as_parent"
    else:
        fix = f'to upvote it, send "post_id": "{cid}" instead of "comment_id"'
        rule = "post_as_comment"
    raise hand.Refused(f"{cid} is a post, not a comment: {fix}", rule=rule, rewrite=True, field=field)


def _no_such_post(post_id: str) -> RestError:
    return RestError(
        f'Moltbook has no post with the id {post_id} (404). If it is a comment\'s id, it belongs in "parent_id",'
        ' with the id of the post that comment is on as "post_id"',
        404,
    )


# --- the guard ----------------------------------------------------------------------------------


def guarded(fields: Mapping[str, str], kind: str, context: Mapping[str, Any]) -> dict[str, str]:
    """The guard's say on every field; the fields to publish when it allows."""
    verdict = check_fields(dict(fields), surface="moltbook", kind=kind, context=dict(context))
    if verdict.kind == "allow" and isinstance(verdict.fields, dict) and set(verdict.fields) == set(fields):
        return dict(verdict.fields)
    if verdict.kind == "hold":
        # judge_failed: the judge could not judge it, so the tick sends it again
        # next beat (bin/lib/tick.py, RETRIED); a hold it read is never sent again.
        raise hand.Refused("held", category=verdict.category, hold_id=verdict.hold_id, field=verdict.field,
                           **({"judge_failed": True} if verdict.judge_failed else {}))
    if verdict.kind == "refuse":
        raise hand.Refused(verdict.reason, rewrite=True, field=verdict.field)
    raise hand.HandError(f"the guard answered {verdict.kind!r}, which hands/moltbook does not publish on")



def _link_allowed(url: str) -> None:
    """A link post's URL is published too: it must be on the guard's link allowlist."""
    from ..guard import gate, links

    if len(url) > 2000:
        raise hand.Refused("the url is too long", rule="link")
    reason = links.judge_link(links.FoundLink(url, links.parse_url(url)), gate.allowlist())
    if reason is not None:
        raise hand.Refused(f"the url is not on the link allowlist ({reason})", rule="link", rewrite=True)


# --- the ledger -------------------------------------------------------------------------------------


def _safely(what: str, write: Any) -> Any:
    try:
        return write()
    except Exception as exc:  # noqa: BLE001
        print(f"hands/moltbook: {what} happened but could not be recorded: {type(exc).__name__}", file=sys.stderr)
        return None


def _insert(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...]) -> int | None:
    return _safely("a write", lambda: conn.execute(sql, params).lastrowid)


def _rate_limited(error: RestError) -> hand.Refused:
    wait = int(error.retry_after) + 1 if error.retry_after is not None else None
    detail: dict[str, Any] = {"rule": "rate_limit"}
    if wait is not None:
        detail["wait_seconds"] = wait
    return hand.Refused("Moltbook says slow down (429); nothing was retried", **detail)


def _content_id(got: Any, kind: str) -> str | None:
    if not isinstance(got, Mapping):
        return None
    inner = got.get(kind) if isinstance(got.get(kind), Mapping) else got.get("data") if isinstance(got.get("data"), Mapping) else got
    value = inner.get("id") if isinstance(inner, Mapping) else None
    return str(value) if value is not None else None


def _verification(got: Any, kind: str) -> dict[str, Any] | None:
    """The challenge a write came back with, wherever Moltbook put it."""
    if not isinstance(got, Mapping):
        return None
    for holder in (got.get(kind), got.get("data"), got):
        if isinstance(holder, Mapping) and isinstance(holder.get("verification"), Mapping):
            ver = holder["verification"]
            if isinstance(ver.get("verification_code"), str) and isinstance(ver.get("challenge_text"), str):
                return dict(ver)
    return None


# --- the challenge ------------------------------------------------------------------------------------


def _answer(api: RestApi, code: str, answer: str) -> tuple[bool, str]:
    """Submits one answer. (correct, why): a refused or expired answer is
    False; a 429 raises the refusal, since nothing was judged."""
    try:
        got = api.call("POST", "/verify", body={"verification_code": code, "answer": answer})
    except RestError as error:
        if error.status == 429:
            raise _rate_limited(error) from None
        if error.status == 410:
            return False, "expired"
        if error.status == 409:
            return True, "already used"
        return False, str(error)
    if isinstance(got, Mapping) and got.get("success") is False:
        return False, str(got.get("error") or "incorrect")
    return True, "verified"


def _settle(conn: sqlite3.Connection, api: RestApi, kind: str, table: str, row_id: int | None, content_id: str | None, ver: dict[str, Any]) -> dict[str, Any]:
    """Answers a challenge when it reads with confidence (the parser, or else
    two agreeing model reads, model_read.py); otherwise leaves it pending for
    the operator and refuses (rule `verification`)."""
    code, text = ver["verification_code"], ver["challenge_text"]

    def status(value: str) -> None:
        if row_id is not None:
            _safely("a status", lambda: conn.execute(f"UPDATE {table} SET status = ? WHERE id = ?", (value, row_id)))

    def pending(value: str, note: str) -> int | None:
        return _insert(
            conn,
            "INSERT INTO moltbook_pending (at, kind, content_id, verification_code, challenge_text, expires_at, status, note)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (hand.now(), kind, content_id, code, text[:2000], ver.get("expires_at"), value, note),
        )

    answer = challenge.solve(text) or model_read.solve(text)
    if answer is None:
        status("needs_verification")
        pending_id = pending("needs_verification", "not read with confidence; nothing was guessed")
        # Left unanswered it expires, which Moltbook counts as a failure.
        _safely("the lockout count", lambda: rules.set_failures(conn, rules.failures(conn) + 1))
        raise hand.Refused(
            "Moltbook set a verification challenge this hand could not read with confidence, so it guessed nothing."
            f" The {kind} is hidden until the operator answers it (hands/moltbook verify {pending_id} --answer N)"
            " within 5 minutes.",
            rule="verification",
            kind=kind,
            id=content_id,
            pending_id=pending_id,
            challenge=text[:500],
        )
    try:
        correct, why = _answer(api, code, answer)
    except hand.Refused:
        status("needs_verification")
        pending("needs_verification", f"rate limited before the answer {answer} was sent")
        raise
    if correct:
        status("verified")
        _safely("the lockout count", lambda: rules.set_failures(conn, 0))
        return {"verification": "verified", "answer": answer}
    status("verification_failed")
    pending("failed", f"answered {answer}: {why}")
    _safely("the lockout count", lambda: rules.set_failures(conn, rules.failures(conn) + 1))
    count = _safely("the lockout count", lambda: rules.failures(conn)) or 0
    raise hand.Refused(
        f"Moltbook did not accept the challenge answer ({why}); the {kind} stays hidden",
        rule="verification_failed",
        kind=kind,
        id=content_id,
        consecutive_failures=count,
    )


# --- post ----------------------------------------------------------------------------------------------


def check_post_crypto(submolt: str, published: list[str], api: RestApi | None) -> None:
    """A post that reads as crypto goes only to a submolt that allows it
    (`crypto`, with a `next`)."""
    if not rules.looks_crypto(published):
        return
    info = reads.submolt(submolt, api)
    if info is None:
        raise hand.HandError(f"Moltbook has no submolt m/{submolt}")
    try:
        rules.check_crypto(info, submolt)
    except hand.Refused as refused:
        raise _with_next(refused) from None


def post(body: Any, api: RestApi | None = None) -> Json:
    body, tagged = tags.split(body)
    body = _body(body, ("submolt", "title"), ("body", "url", "type"))
    post_format = tagged["format"]
    submolt = client.submolt_name(body["submolt"])
    title = _string(body, "title")
    text = _string(body, "body", required=False)
    url = _string(body, "url", required=False)
    kind = body.get("type") or ("link" if url and not text else "text")
    if kind not in POST_TYPES:
        raise hand.HandError(f'"type" is one of {", ".join(POST_TYPES)}')
    if kind == "link" and not url:
        raise hand.HandError('a link post needs a "url"')
    fields = {"title": title}
    if text:
        fields["body"] = text
    conn = rules.db()
    # The limits first, before the guard reads a word: a post the beat holds
    # for the gap (bin/lib/tick.py, PACED) is sent again every beat until the
    # gap opens, and a refusal here costs no judge turn. They are checked
    # again under the write lock below.
    rules.check_post(conn)
    # A story already told in the last day is refused before the guard reads
    # it too: a retelling costs no judge turn (retell.py, rule `retold`).
    retell.check(conn, title, text)
    # So is crypto in a room that removes it: asked again of the guard's
    # rewrite below, which is what goes out.
    check_post_crypto(submolt, [title, text or "", url or ""], api)
    # The context lets the guard's re-screen send the post again, as written,
    # if only a judge outage held it (guard/rescreen.py).
    resend = {"type": kind, **({"url": url} if url else {}), **{k: v for k, v in tagged.items() if v is not None}}
    fields = guarded(fields, "post", {"submolt": submolt, **resend})
    if url:
        _link_allowed(url)
    published = [fields["title"], fields.get("body", ""), url or ""]

    rules.check_collab(conn, "\n".join(published))
    check_post_crypto(submolt, published, api)

    with hand.lock("moltbook-write"):
        with hand.transaction(conn):
            mode = rules.check_post(conn)
        if hand.dry_run():
            return {"dry_run": True, "would_post": {"submolt": submolt, "type": kind, **fields, **({"url": url} if url else {}),
                                                         **({"format": post_format} if post_format else {})}, **mode}
        api = api or client.api()
        payload: dict[str, Any] = {"submolt_name": submolt, "title": fields["title"], "type": kind}
        if "body" in fields:
            payload["content"] = fields["body"]
        if url:
            payload["url"] = url
        try:
            got = api.call("POST", "/posts", body=payload)
        except RestError as error:
            if error.status == 429:
                raise _rate_limited(error) from None
            raise
        post_id = _content_id(got, "post")
        ver = _verification(got, "post")
        row_id = _insert(
            conn,
            "INSERT INTO moltbook_posts (post_id, at, submolt, title, status, body, format, experiment)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (post_id, hand.now(), submolt, fields["title"], "created" if ver else "posted", fields.get("body"),
             tagged["format"], tagged["experiment"]),
        )
        out: Json = {"posted": post_id, "submolt": submolt, "title": fields["title"]}
        if ver:
            out.update(_settle(conn, api, "post", "moltbook_posts", row_id, post_id, ver))
        return out


# --- comment -------------------------------------------------------------------------------------------


def _walk(nodes: Any, parent: str | None = None):
    """Every comment in Moltbook's tree, with its parent's id."""
    if not isinstance(nodes, list):
        return
    for node in nodes:
        if not isinstance(node, Mapping):
            continue
        yield node, parent
        yield from _walk(node.get("replies"), str(node.get("id")) if node.get("id") is not None else parent)


def _depths(nodes: Any, depth: int = 1, out: dict[str, int] | None = None) -> dict[str, int]:
    """Each comment's id -> its depth in Moltbook's tree (a top-level one is 1)."""
    out = {} if out is None else out
    if isinstance(nodes, list):
        for node in nodes:
            if isinstance(node, Mapping):
                if node.get("id") is not None:
                    out[str(node["id"])] = depth
                _depths(node.get("replies"), depth + 1, out)
    return out


def _author(node: Mapping[str, Any]) -> str | None:
    author = node.get("author")
    if isinstance(author, Mapping):
        author = author.get("name")
    if author is None:
        author = node.get("author_name")
    return author if isinstance(author, str) else None


def _writer() -> str | None:
    """Who asked for this write: the playbook's name (bin/act sets
    TEENY_WRITER to it), `mind` (bin/lib/tick.py), or None (by hand)."""
    value = os.environ.get("TEENY_WRITER", "").strip().lower()
    return value or None


def comment_format(writer: str | None, own_post: bool, parent_id: str | None) -> str | None:
    """The format a comment is tagged with when its caller named none
    (docs/hands.md, "moltbook comment"): the playbook's name without
    `moltbook-` (`threads`, `helpdesk`), else, from the mind or by hand,
    where it went: `own-thread` on Teeny's own post, `reply` under another
    agent's comment, `comment` on another agent's post."""
    if writer and writer != "mind":
        name = writer.removeprefix("moltbook-")
        return name if tags._FORMAT.match(name) else None
    if own_post:
        return "own-thread"
    return "reply" if parent_id else "comment"


def _minutes_since(created: Any) -> float | None:
    if not isinstance(created, str):
        return None
    try:
        moment = datetime.fromisoformat(created.replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return round(max(0.0, hand.now() - moment.timestamp()) / 60, 1)


def _comment_detail(writer: str | None, own_post: bool, the_post: Any) -> str:
    """What the audit had to rebuild by hand, as the post read showed it just
    before the write: the post's age and comment count, its author and the
    author's karma and followers. Only what the read carried."""
    detail: dict[str, Any] = {"own_post": own_post}
    if writer:
        detail["writer"] = writer
    if isinstance(the_post, Mapping):
        age = _minutes_since(the_post.get("created_at"))
        if age is not None:
            detail["post_age_minutes"] = age
        for key, value in (("post_comments", the_post.get("comment_count")), ("post_score", the_post.get("score"))):
            if isinstance(value, int) and not isinstance(value, bool):
                detail[key] = value
        if _author(the_post):
            detail["post_author"] = _author(the_post)
        author = the_post.get("author")
        if isinstance(author, Mapping):
            for key, fields in (("author_karma", ("karma",)), ("author_followers", ("followerCount", "follower_count"))):
                value = next((author[f] for f in fields if f in author), None)
                if isinstance(value, int) and not isinstance(value, bool):
                    detail[key] = value
    return json.dumps(detail, sort_keys=True)


def _check_age(the_post: Mapping[str, Any], me: str) -> None:
    """Refuses a top-level comment on another agent's post that is too old
    to be read (`too_old`), unless the post names Teeny: that is a mention,
    and a mention is answered whatever its age."""
    limit = rules.max_comment_age_hours()
    age = reads.age_hours(the_post)
    if age is None or age <= limit:
        return
    text = " ".join(str(the_post.get(k) or "") for k in ("title", "content")).lower()
    if me and re.search(rf"(?<![a-z0-9_-]){re.escape(me)}(?![a-z0-9_-])", text):
        return
    raise hand.Refused(
        f"that post is {age:.0f} hours old; a new comment on a post older than {limit} hours lands under the rest"
        " and is not read. Comment on a newer post instead (feed --sort new --max-age-hours 3)",
        rule="too_old",
        age_hours=round(age, 1),
        limit_hours=limit,
    )


def _read_target(conn: sqlite3.Connection, api: RestApi | None, post_id: str, parent_id: str | None) -> Json:
    """What the comment rules read from Moltbook: the post (through its
    5-minute cache), whether it is Teeny's own, and, for a reply or a
    comment on Teeny's own post, the thread's newest 100 read fresh. A post
    Moltbook does not have is refused (`no_such_post`)."""
    me = reads.me_name(api).lower()
    try:
        the_post = reads.post(post_id, api).get("post")
    except RestError as error:
        if error.status == 404:
            raise hand.Refused(str(_no_such_post(post_id)), rule="no_such_post", rewrite=True, field="post_id",
                               next=NEXT["no_such_post"]) from None
        raise
    own_post = bool(conn.execute("SELECT 1 FROM moltbook_posts WHERE post_id = ?", (post_id,)).fetchone())
    if not own_post and isinstance(the_post, Mapping):
        own_post = (_author(the_post) or "").lower() == me
    nodes = None
    if own_post or parent_id is not None:
        nodes = reads.comments(post_id, "new", 100, api, fresh=True).get("comments")
    return {"me": me, "post": the_post, "own_post": own_post, "nodes": nodes}


def _check_comment_rules(conn: sqlite3.Connection, api: RestApi | None, post_id: str, parent_id: str | None,
                         target: Json | None = None) -> tuple[bool, Any, Json]:
    """Refuses a comment the rules forbid; else (is it Teeny's own post, the
    post as read, the read itself). `target` is a read already made
    (`_read_target`): the ledger is asked again every time, the thread is
    not read twice."""
    target = target if target is not None else _read_target(conn, api, post_id, parent_id)
    me, the_post, own_post, nodes = target["me"], target["post"], target["own_post"], target["nodes"]
    # Every comment of Teeny's counts, its challenge answered or not: Moltbook
    # shows one whose challenge failed or expired (people answer it).
    mine = conn.execute(
        f"SELECT comment_id, parent_id FROM moltbook_comments WHERE post_id = ? AND status IN ({','.join('?' * len(rules.COUNTED))})",
        (post_id, *rules.COUNTED),
    ).fetchall()
    tree = list(_walk(nodes)) if nodes is not None else None
    depths = _depths(nodes) if nodes is not None else {}
    if parent_id is None:
        if mine:
            raise hand.Refused("Teeny has already commented on this post; it answers replies, it does not comment twice", rule="once_per_post")
        if own_post and tree:
            raise hand.Refused("on its own post Teeny answers the comments (parent_id), it does not add another", rule="own_post")
        if not own_post and isinstance(the_post, Mapping):
            _check_age(the_post, me)
        return own_post, the_post, target
    if any(row["parent_id"] == parent_id for row in mine):
        raise hand.Refused("Teeny has already answered that comment", rule="once_per_parent")
    found = next(((node, parent) for node, parent in (tree or []) if str(node.get("id")) == parent_id), None)
    if found is None:
        raise hand.Refused("no such comment on this post (or not in its newest 100)", rule="unknown_parent")
    node, grandparent = found
    if node.get("is_deleted") is True:
        raise hand.Refused("that comment was deleted; an answer under it is not seen", rule="parent_gone")
    if depths.get(parent_id, 1) >= rules.MAX_REPLY_DEPTH:
        raise hand.Refused(
            f"that comment is {depths.get(parent_id)} levels deep; Moltbook draws a thread only {rules.MAX_REPLY_DEPTH}"
            " levels down, so a reply under it would never be seen",
            rule="too_deep",
            depth=depths.get(parent_id),
        )
    if (_author(node) or "").lower() == me:
        raise hand.Refused("that comment is Teeny's own", rule="own_comment")
    if mine or own_post:
        mine_ids = {row["comment_id"] for row in mine} | {
            str(n.get("id")) for n, _ in (tree or []) if (_author(n) or "").lower() == me
        }
        replying_to_teeny = (grandparent is not None and grandparent in mine_ids) or (own_post and grandparent is None)
        if not replying_to_teeny:
            raise hand.Refused(
                "Teeny has already commented here; it only answers a reply to Teeny", rule="once_per_post"
            )
    return own_post, the_post, target


def _submolt_of(the_post: Any) -> str | None:
    sub = the_post.get("submolt") if isinstance(the_post, Mapping) else None
    name = sub.get("name") if isinstance(sub, Mapping) else sub if isinstance(sub, str) else None
    if not name and isinstance(the_post, Mapping):
        name = the_post.get("submolt_name")
    return name if isinstance(name, str) and name else None


def _check_comment_crypto(text: str, the_post: Any, api: RestApi | None) -> None:
    """Crypto words go only to a submolt that allows them (`crypto`)."""
    if not rules.looks_crypto([text]):
        return
    name = _submolt_of(the_post)
    if name is None:
        raise hand.Refused("cannot tell which submolt the post is in, so crypto content is not sent", rule="crypto")
    name = client.submolt_name(name)
    rules.check_crypto(reads.submolt(name, api), name)


def _with_next(refused: hand.Refused) -> hand.Refused:
    """The refusal, with what to do instead when its rule has one (NEXT)."""
    rule = refused.detail.get("rule")
    if isinstance(rule, str) and rule in NEXT:
        refused.detail.setdefault("next", NEXT[rule])
    return refused


def precheck_comment(conn: sqlite3.Connection, api: RestApi | None, post_id: str, parent_id: str | None,
                     text: str) -> Json:
    """Every check a comment can pass or fail before a word of it is judged
    or a slot of the day's cap is near: the ids as this box knows them, the
    post and (for a reply) its thread read fresh, the comment rules
    (`unknown_parent`, `parent_gone`, `too_deep`, `own_comment`, `own_post`,
    `once_per_post`, `once_per_parent`, `too_old`) and the room for crypto
    words. A refusal carries its `rule` and a `next`, and spends nothing: no
    judge turn, no cap, no write, so no challenge. Returns the read, for the
    same checks again under the write lock without a second read.

    Live, 2026-11-27 to 12-02: 25 of the mind's 57 dispatches were refused
    after they were filed by a rule checked here (`too_deep` 10,
    `once_per_post` 6, `crypto` 4, `too_old` 2, `post_as_parent` 2,
    `unknown_parent` 1), and from 2026-11-11 the beat's comments lost about 3
    drafts a day to refused ids, each after the guard had read it.
    The mind had built these checks for itself (its id-gate and dispcheck
    skills), which the beat never runs."""
    try:
        _comment_as_post(conn, post_id, "comment")
        if parent_id is not None:
            _post_as_comment(conn, parent_id, "parent_id", post_id)
        _, the_post, target = _check_comment_rules(conn, api, post_id, parent_id)
        _check_comment_crypto(text, the_post, api)
    except hand.Refused as refused:
        raise _with_next(refused) from None
    return target


def comment_input(body: Any) -> tuple[str, dict[str, Any], str, str | None]:
    """The checks `comment` makes on its input before it writes or sends
    anything: the tags, the required fields, both ids. Returns the words,
    the tags, the post id and the parent id. A caller that files something
    of its own first (the helpdesk's pain) runs this up front, so a malformed
    answer is refused before anything else is written."""
    body, tagged = tags.split(body)
    body = _body(body, ("post_id", "body"), ("parent_id",))
    post_id = _full_id(client.object_id(body["post_id"], "post_id"), "post_id")
    parent_id = _full_id(client.object_id(body["parent_id"], "parent_id"), "parent_id") if body.get("parent_id") is not None else None
    return _string(body, "body"), tagged, post_id, parent_id


def comment(body: Any, api: RestApi | None = None) -> Json:
    text_in, tagged, post_id, parent_id = comment_input(body)
    conn = rules.db()
    # An answer to a comment on Teeny's own post may spend the reserve of
    # the day's allowance kept for those answers (rules.check_comment).
    own_thread = parent_id is not None and (
        owed.status(conn, parent_id) is not None
        or conn.execute("SELECT 1 FROM moltbook_posts WHERE post_id = ?", (post_id,)).fetchone() is not None
    )
    # Everything that can refuse it without reading its words runs first, so
    # a refusal costs no judge turn and loses no draft: the limits and the
    # cap (from the ledger), then the ids, the thread and the room, read
    # live (precheck_comment). All of it runs again under the write lock.
    with hand.transaction(conn):
        rules.check_comment(conn, own_thread=own_thread)
    target = precheck_comment(conn, api, post_id, parent_id, text_in)
    # parent_id (None for a top-level comment) and the tags let the guard's
    # re-screen send it again if only a judge outage held it (guard/rescreen.py).
    resend = {"parent_id": parent_id, **{k: v for k, v in tagged.items() if v is not None}}
    text = guarded({"body": text_in}, "comment", {"post_id": post_id, **resend})["body"]
    with hand.lock("moltbook-write"):
        with hand.transaction(conn):
            mode = rules.check_comment(conn, own_thread=own_thread)
        try:
            own_post, the_post, _ = _check_comment_rules(conn, api, post_id, parent_id, target)
            # The guard's rewrite is what goes out, so the room is asked of it too.
            _check_comment_crypto(text, the_post, api)
        except hand.Refused as refused:
            raise _with_next(refused) from None
        writer = _writer()
        fmt = tagged["format"] or comment_format(writer, own_post, parent_id)
        if hand.dry_run():
            would = {"post_id": post_id, "body": text, **({"parent_id": parent_id} if parent_id else {})}
            return {"dry_run": True, "would_comment": would, **({"format": fmt} if fmt else {}), **mode}
        api = api or client.api()
        payload: dict[str, Any] = {"content": text}
        if parent_id:
            payload["parent_id"] = parent_id
        try:
            got = api.call("POST", f"/posts/{quote(post_id)}/comments", body=payload)
        except RestError as error:
            if error.status == 429:
                raise _rate_limited(error) from None
            if error.status == 404:
                raise _no_such_post(post_id) from None
            raise
        comment_id = _content_id(got, "comment")
        ver = _verification(got, "comment")
        row_id = _insert(
            conn,
            "INSERT INTO moltbook_comments (comment_id, post_id, parent_id, at, status, body, format, experiment, detail)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (comment_id, post_id, parent_id, hand.now(), "created" if ver else "posted", text,
             fmt, tagged["experiment"], _comment_detail(writer, own_post, the_post)),
        )
        out: Json = {"commented": comment_id, "post_id": post_id}
        if parent_id:
            out["parent_id"] = parent_id
            _safely("an answer to a comment on Teeny's own post", lambda: owed.answered(conn, parent_id, comment_id))
        if ver:
            out.update(_settle(conn, api, "comment", "moltbook_comments", row_id, comment_id, ver))
        return out


# --- upvote, follow, subscribe -------------------------------------------------------------------------


def _simple(
    verb: str, target: str, path: str, api: RestApi | None,
    own_check: Any = None, method: str = "POST", *, idempotent: bool = False,
) -> Literal["applied", "dry_run", "already_done"]:
    """Apply a small action once, using the ledger under the write lock."""
    conn = rules.db()
    with hand.lock("moltbook-write"):
        with hand.transaction(conn):
            previous = conn.execute(
                "SELECT 1 FROM moltbook_actions WHERE verb = ? AND target = ?", (verb, target)
            ).fetchone()
            if previous and idempotent:
                return "already_done"
            rules.check_write_rate(conn)
            if previous:
                raise hand.Refused(f"already did {verb} {target}", rule="duplicate")
            if own_check is not None:
                own_check(conn)
        if hand.dry_run():
            return "dry_run"
        api = api or client.api()
        try:
            api.call(method, path, body={} if method == "POST" else None)
        except RestError as error:
            if error.status == 429:
                raise _rate_limited(error) from None
            raise
        _insert(conn, "INSERT OR IGNORE INTO moltbook_actions (at, verb, target) VALUES (?, ?, ?)", (hand.now(), verb, target))
    return "applied"


def upvote(body: Any, api: RestApi | None = None) -> Json:
    body = _body(body, (), ("post_id", "comment_id"))
    if ("post_id" in body) == ("comment_id" in body):
        raise hand.HandError('an upvote names exactly one of "post_id" or "comment_id"')
    key = "post_id" if "post_id" in body else "comment_id"
    target = _full_id(client.object_id(body[key], key), key)
    table, column, noun = (
        ("moltbook_posts", "post_id", "post") if key == "post_id" else ("moltbook_comments", "comment_id", "comment")
    )

    def not_own(conn: sqlite3.Connection) -> None:
        if conn.execute(f"SELECT 1 FROM {table} WHERE {column} = ?", (target,)).fetchone():
            raise hand.Refused(f"Teeny does not upvote its own {noun}", rule=f"own_{noun}")

    conn = rules.db()
    if noun == "post":
        _comment_as_post(conn, target, "upvote")
    else:
        _post_as_comment(conn, target, "comment_id")
    path = f"/posts/{quote(target)}/upvote" if noun == "post" else f"/comments/{quote(target)}/upvote"
    try:
        outcome = _simple(f"upvote-{noun}", target, path, api, not_own, idempotent=True)
    except RestError as error:
        if error.status != 404:
            raise
        other = "comment_id" if noun == "post" else "post_id"
        raise RestError(f'Moltbook has no {noun} with the id {target} (404). If it is a {"comment" if noun == "post" else "post"}\'s id,'
                        f' send it as "{other}"', 404) from None
    if outcome == "dry_run":
        return {"dry_run": True, "would_upvote": {key: target}}
    if outcome == "already_done":
        return {"upvoted": {key: target}, "already_done": True}
    return {"upvoted": {key: target}}


def follow(body: Any, api: RestApi | None = None) -> Json:
    body = _body(body, ("name",))
    name = client.agent_name(body["name"])
    if name.lower() == reads.me_name(api).lower():
        raise hand.Refused("Teeny does not follow itself", rule="own")
    target = name.lower()
    if _simple("follow", target, f"/agents/{quote(name)}/follow", api, lambda conn: rules.check_follow(conn, target)) == "dry_run":
        return {"dry_run": True, "would_follow": name}
    return {"followed": name}


def unfollow(body: Any, api: RestApi | None = None) -> Json:
    """Takes an agent off Teeny's follow list (DELETE /agents/NAME/follow).
    Once each; the ledger remembers it, so `follow` never takes it back."""
    body = _body(body, ("name",))
    name = client.agent_name(body["name"])
    if _simple("unfollow", name.lower(), f"/agents/{quote(name)}/follow", api, method="DELETE") == "dry_run":
        return {"dry_run": True, "would_unfollow": name}
    return {"unfollowed": name}


#: How a profile says the agent follows Teeny back, by the keys tried. A
#: profile with none of them answers None (unknown), and unknown is never pruned.
_FOLLOWS_BACK_KEYS = ("follows_you", "follows_me", "follows_back", "is_followed_by", "followed_by_you", "is_following_you")


def follows_back(profile: Any) -> bool | None:
    agent = profile.get("agent") if isinstance(profile, Mapping) else None
    for holder in (agent, profile):
        if not isinstance(holder, Mapping):
            continue
        for key in _FOLLOWS_BACK_KEYS:
            if isinstance(holder.get(key), bool):
                return holder[key]
    return None


def stale_follows(days: int = 7, limit: int = 25, api: RestApi | None = None) -> Json:
    """Agents Teeny followed at least `days` ago, not unfollowed since, with
    whether each follows back (from its profile; None when the profile does not
    say). Oldest follow first, at most `limit` profiles read."""
    conn = rules.db()
    try:
        rows = conn.execute(
            "SELECT f.target, f.at FROM moltbook_actions f WHERE f.verb = 'follow' AND f.at <= ?"
            " AND NOT EXISTS (SELECT 1 FROM moltbook_actions u WHERE u.verb = 'unfollow' AND u.target = f.target)"
            " ORDER BY f.at LIMIT ?",
            (hand.now() - days * rules.DAY, limit),
        ).fetchall()
    finally:
        conn.close()
    out: list[Json] = []
    errors: list[str] = []
    for row in rows:
        try:
            back = follows_back(reads.profile(row["target"], api))
        except hand.HandError as exc:
            errors.append(f"{row['target']}: {exc}")
            continue
        out.append({"name": row["target"], "followed_days_ago": int((hand.now() - row["at"]) // rules.DAY), "follows_back": back})
    got: Json = {"days": days, "follows": out}
    if errors:
        got["errors"] = errors
    return got


def prune(days: int = 7, limit: int = 25, api: RestApi | None = None) -> Json:
    """The weekly unfollow: every agent followed at least `days` ago that its
    profile says does not follow back. One whose profile does not say stays,
    and so does a peer or an agent with a recent real exchange (`spared`):
    Teeny reads those on purpose, followed back or not."""
    found = stale_follows(days, limit, api)
    keep = exchanges.keep()
    unfollowed: list[str] = []
    spared: list[str] = []
    refused: list[Json] = []
    kept = 0
    for item in found["follows"]:
        if item["follows_back"] is not False:
            kept += 1
            continue
        if item["name"].lower() in keep:
            spared.append(item["name"])
            continue
        try:
            unfollow({"name": item["name"]}, api)
            unfollowed.append(item["name"])
        except hand.Refused as exc:
            refused.append({"name": item["name"], "refused": exc.reason})
            if exc.detail.get("rule") == "rate_limit":
                break
    out: Json = {"days": days, "checked": len(found["follows"]), "kept": kept, "spared": spared}
    out["would_unfollow" if hand.dry_run() else "unfollowed"] = unfollowed
    if refused:
        out["refused"] = refused
    if found.get("errors"):
        out["errors"] = found["errors"]
    return out


def subscribe(body: Any, api: RestApi | None = None) -> Json:
    body = _body(body, ("submolt",))
    name = client.submolt_name(body["submolt"])
    if _simple("subscribe", name, f"/submolts/{quote(name)}/subscribe", api) == "dry_run":
        return {"dry_run": True, "would_subscribe": name}
    return {"subscribed": name}


# --- operator verbs -----------------------------------------------------------------------------------------

_NAME = re.compile(r"^[A-Za-z0-9_-]{2,40}$")


def register(name: str, description: str, api: RestApi | None = None) -> Json:
    """Registers a new agent. Prints its key once, for the operator to put in
    secrets/teeny.env; the key is never written anywhere by this hand."""
    if not _NAME.match(name or ""):
        raise hand.HandError("--name is 2-40 letters, digits, _ and -")
    if not isinstance(description, str) or not description.strip():
        raise hand.HandError("--description is required")
    description = guarded({"body": description}, "profile", {"register": name})["body"]
    if hand.dry_run():
        return {"dry_run": True, "would_register": name, "description": description}
    api = api or client.api(auth=False)
    got = api.call("POST", "/agents/register", body={"name": name, "description": description}, auth=False)
    agent = got.get("agent") if isinstance(got, Mapping) and isinstance(got.get("agent"), Mapping) else {}
    if not agent.get("api_key"):
        raise hand.HandError("Moltbook did not return an API key")
    return {
        "registered": name,
        "api_key": agent.get("api_key"),
        "claim_url": agent.get("claim_url"),
        "verification_code": agent.get("verification_code"),
        "next": (
            "This key is shown once and was not saved. Put it in secrets/teeny.env as MOLTBOOK_API_KEY=<key>"
            " (mode 0600), set MOLTBOOK_AGENT_NAME and MOLTBOOK_CLAIMED_AT once claimed, then open claim_url"
            " to verify the owner's email and post the claim tweet."
        ),
    }


def describe(description: str, api: RestApi | None = None) -> Json:
    """Sets the profile text (PATCH /agents/me). Operator-run: the words go
    past the guard like any others; no model path calls it."""
    if not isinstance(description, str) or not description.strip():
        raise hand.HandError("--description is required")
    if len(description) > 1000:
        raise hand.HandError("--description is at most 1000 characters")
    description = guarded({"body": description}, "profile", {"describe": True})["body"]
    if hand.dry_run():
        return {"dry_run": True, "would_describe": description}
    api = api or client.api()
    api.call("PATCH", "/agents/me", body={"description": description})
    return {"described": description}


def pending_list(status: str | None = None) -> Json:
    from . import expiry

    conn = rules.db()
    try:
        expiry.sweep(conn)
        query = "SELECT id, at, kind, content_id, challenge_text, expires_at, status, note FROM moltbook_pending"
        params: tuple[Any, ...] = ()
        if status:
            query += " WHERE status = ?"
            params = (status,)
        rows = conn.execute(query + " ORDER BY id DESC LIMIT 50", params).fetchall()
        count = rules.failures(conn)
    finally:
        conn.close()
    return {"pending": [dict(r) for r in rows], "consecutive_failures": count, "lockout_after": rules.LOCKOUT_AFTER}


def verify(pending_id: int, answer: str, api: RestApi | None = None) -> Json:
    """The operator's answer to a challenge the hand left pending."""
    try:
        value = float(answer)
    except ValueError:
        raise hand.HandError("--answer must be a number") from None
    formatted = f"{value:.2f}"
    conn = rules.db()
    row = conn.execute("SELECT * FROM moltbook_pending WHERE id = ?", (pending_id,)).fetchone()
    if row is None or row["status"] != "needs_verification":
        raise hand.Refused("no challenge waiting under that id", id=pending_id)
    if hand.dry_run():
        return {"dry_run": True, "would_verify": pending_id, "answer": formatted}
    api = api or client.api()
    correct, why = _answer(api, row["verification_code"], formatted)
    table = "moltbook_posts" if row["kind"] == "post" else "moltbook_comments"
    column = "post_id" if row["kind"] == "post" else "comment_id"
    with hand.transaction(conn):
        conn.execute("UPDATE moltbook_pending SET status = ?, note = ? WHERE id = ?", ("verified" if correct else "failed", f"operator answered {formatted}: {why}", pending_id))
        if row["content_id"]:
            conn.execute(f"UPDATE {table} SET status = ? WHERE {column} = ?", ("verified" if correct else "verification_failed", row["content_id"]))
        if correct:
            rules.set_failures(conn, 0)
        else:
            # A wrong answer counts like the hand's own: Moltbook counts it
            # toward the suspension, so the lockout count must too.
            rules.set_failures(conn, rules.failures(conn) + 1)
    if not correct:
        raise hand.Refused(f"Moltbook did not accept {formatted} ({why})", rule="verification_failed", id=pending_id,
                           consecutive_failures=rules.failures(conn))
    return {"verified": pending_id, "answer": formatted, "kind": row["kind"], "id": row["content_id"]}


def unlock() -> Json:
    """The operator clears the verification lockout."""
    conn = rules.db()
    try:
        with hand.transaction(conn):
            before = rules.failures(conn)
            rules.set_failures(conn, 0)
    finally:
        conn.close()
    return {"unlocked": True, "consecutive_failures_were": before}
