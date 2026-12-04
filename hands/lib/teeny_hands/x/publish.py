"""The one way to publish. Every write runs, in this order and in this one
invocation: the guard (`check_outbound`: links, the slur screen, the content
judge, house style), X's length on what the guard returned (the long-post
limit, `rules.max_post_length`; 280 is a target since 2026-11-22), the
posting rules, `DRY_RUN`, X, and
the record. A job script that forgets a step still cannot post unchecked,
because there is no step to forget. Ported from
crates/teeny-x/src/publisher.rs and the host side of
crates/teeny-agent/src/tools/post.rs and teeny-jobs/src/reply/job.rs.

What goes out is always the guard's text, never the caller's. The one
exception is `approved=True`, which only `hands/guard holds release` passes:
the text is a draft the guard held and an operator then approved, so the
guard is not asked again (it would hold it again); every posting rule,
the length cap and DRY_RUN still apply.

Since 2026-11-22 nothing here refuses a post for having no anchor, for its
emoji or for repeating an earlier post: those were taste, and the guard's
content list (teeny_hands.guard.judge.RULES) is the only content rule.
"""

from __future__ import annotations

import random
import sys
from typing import Any, Mapping

from .. import hand, tags
from . import open_db, twitr
from . import cache, credit, media, mentions, peers
from . import posting_rules as rules
from .client import XApi, XError, XPaused, check_paused
from .model import SearchOptions

try:
    # Imported by name, so a test can stand in for the other hand's gate.
    from ..guard.gate import check_outbound
except ImportError:  # the guard hand is not installed: nothing is published

    def guard_unavailable(text: str, **_: Any) -> Any:
        raise hand.HandError("the content guard (hands/guard) is not installed, so nothing can be published")

    check_outbound = guard_unavailable
else:

    def guard_unavailable(text: str, **_: Any) -> Any:
        raise hand.HandError("the content guard (hands/guard) is not installed, so nothing can be published")


Json = dict[str, Any]


def _guarded(text: str, kind: str, replying_to: str | None = None, context: Mapping[str, Any] | None = None) -> str:
    """The guard's say on `text`; the text to publish when it allows."""
    verdict = check_outbound(
        text,
        surface="x",
        kind=kind,
        replying_to=replying_to,
        context=dict(context or {}),
    )
    if verdict.kind == "allow" and isinstance(verdict.text, str) and verdict.text.strip():
        return verdict.text
    if verdict.kind == "hold":
        # judge_failed: the judge could not judge it, so the tick sends it again
        # next beat (bin/lib/tick.py, RETRIED); a hold it read is never sent again.
        raise hand.Refused("held", category=verdict.category, hold_id=verdict.hold_id,
                           **({"judge_failed": True} if verdict.judge_failed else {}))
    if verdict.kind == "refuse":
        raise hand.Refused(verdict.reason, rewrite=True)
    # An answer this hand does not understand is not an "allow".
    raise hand.HandError(f"the guard answered {verdict.kind!r}, which hands/x does not publish on")


def _draft(body: Any, *, quote: bool) -> tuple[str, list[str], str | None, str | None]:
    """The stdin body: text, media ids, a Giphy id, and for an own post the
    post it quotes and its anchor (read by `post`). Anything else in it is
    refused, so a URL cannot ride in under a field this hand ignores."""
    if not isinstance(body, Mapping):
        raise hand.HandError('stdin must be a JSON object with "text"')
    allowed = {"text", "media_ids", "gif_id"} | ({"quote_of", "anchor", "voice"} if quote else set())
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise hand.HandError(f"unknown field(s) in the body: {', '.join(unknown)}")
    text = body.get("text")
    if not isinstance(text, str) or not text.strip():
        raise hand.HandError('"text" must be a non-empty string')
    media_ids = body.get("media_ids") or []
    if not isinstance(media_ids, list) or not all(isinstance(m, str) and m for m in media_ids):
        raise hand.HandError('"media_ids" must be a list of media ids')
    gif_id = body.get("gif_id")
    if gif_id is not None and not isinstance(gif_id, str):
        raise hand.HandError('"gif_id" must be a string')
    if "voice" in body and not isinstance(body["voice"], bool):
        raise hand.HandError('"voice" must be true or false')
    quote_of = body.get("quote_of")
    if quote_of is not None and not rules.is_x_id(quote_of):
        raise hand.HandError('"quote_of" must be a numeric X post id')
    return text, list(media_ids), gif_id, quote_of


def _dry(text: str, kind: str, **extra: Any) -> Json:
    """What a rehearsal says: the guard's text, after every rule ran."""
    return {"ok": True, "dry_run": True, "would_post": text, "kind": kind, **extra}


def _db():
    # The lanes read the studio's `producer` column (rules.LANE_ROWS), so a
    # ledger from before it gets it before any rule reads it.
    conn = open_db(rules.SCHEMA)
    rules.add_tag_columns(conn)
    return conn


def link_budget() -> Json:
    """Today's link posts against the cap (`rules.link_budget`). A read of
    the ledger: it writes nothing and calls no one."""
    return rules.link_budget(_db())


def slot(quote: bool = False) -> Json:
    """Whether an original post (with `quote`, a quote) would pass its lane's
    gap and day's cap now: {open: true}, or {why} with the refusal it would
    get. A read of the ledger: it writes nothing and calls no one. A post job
    reads it as a required input, so a shut slot skips the run before the
    model turn (bin/act); the outward quote reads `slot --quote`."""
    at = credit.writes_paused()
    if at is not None:
        return {"why": XPaused(at).reason, "rule": credit.RULE}
    conn = _db()
    kind = "quote" if quote else "post"
    try:
        rules.check_gap(conn, kind)
        rules.check_daily_cap(conn, kind)
    except hand.Refused as refused:
        return {"why": refused.reason}
    return {"open": True}


def post(body: Any, x: XApi | None = None, *, approved: bool = False) -> Json:
    """An own post, or a quote: its anchor (for the ledger), guard, length, attachments, then the
    gap of its lane (a quote's own, `rules.check_gap`) under the process-wide posting lock, so two jobs firing in the same
    minute cannot both read the ledger before either is recorded. `approved`:
    a released hold, which skips the guard only.
    The lab tags and the producer's tags (`rules.studio_tags`) are kept
    beside the post, never published."""
    body, tagged = tags.split(body)
    body, made = rules.studio_tags(body)
    text, media_ids, gif_id, quote_of = _draft(body, quote=True)
    anchor = rules.check_anchor(body.get("anchor"), quote_of)
    kind = "quote" if quote_of else "post"
    check_paused()
    voiced_from = None
    if body.get("voice") and not approved:
        voiced_from, text = text, _voiced(text, kind)
    if not approved:
        rules.check_voice(text, kind)
        # The hold keeps what the draft was: its anchor, and whether it
        # carried media, so a re-screen never sends a picture or GIF draft
        # out as words only (rescreen.py, _x_body). `media_known` is always
        # recorded: a hold without it was made before this marker existed,
        # so the re-screen cannot tell whether its draft carried media, and
        # expires it unsent instead of guessing.
        guard_context: dict[str, Any] = {"anchor": anchor, "media_known": True}
        if media_ids:
            guard_context["media_ids"] = media_ids
        if gif_id:
            guard_context["gif_id"] = gif_id
        text = _guarded(text, kind, context=guard_context)
    rules.check_length(text)
    # A quote of somebody else's post is outward: it goes to their community.
    quoted = None
    if quote_of:
        x = x or twitr.client()
        quoted = _quoted(cache.reads(x), quote_of)
    linked = None
    if quoted is not None:
        rules.check_outward(text)
        # X's API refuses a self-serve app's quote of a post it is not
        # mentioned in ("You can only reply to or quote posts where you are
        # mentioned or are the author", 403, every one since 2026-11-21). So a
        # quote of somebody else's post goes out as the words with the post's
        # address at the end, which X shows as the quoted post. A quote of the
        # account's own post still quotes.
        linked = status_url(quoted)
        text = f"{text} {linked}"
        rules.check_length(text)
    live = not hand.dry_run()
    conn = _db()
    rules.check_attachments(conn, media_ids, gif_id, live=live)
    with hand.lock("posting"):
        # A quote has its own lane (posting_rules, "The quote lane"), except a
        # studio slot's, which is that slot's original post.
        lane = rules.lane_of(kind, made.get("producer"))
        rules.check_gap(conn, lane)
        rules.check_daily_cap(conn, lane)
        if quoted is not None:
            reads = cache.reads(x)
            rules.check_community(conn, quoted["authorId"], quoted.get("authorUsername"), quoted.get("text"),
                                  lambda query: reads.search_posts(query, SearchOptions(max_results=10)))
            rules.check_peer_rotation(conn, quoted["authorId"], lambda post_id: _author_of(reads, post_id))
        # The quoted post's address is how a quote goes out, not a link post;
        # a link in the words themselves still counts.
        rules.check_link_budget(conn, rules.quote_words(text, quote_of) if linked else text)
        if not live:
            return _dry(text, kind, **({"voiced_from": voiced_from} if voiced_from else {}))
        x = x or twitr.client()
        # Only a real post fetches and uploads its GIF: a refused or
        # rehearsed one uploads nothing.
        if gif_id:
            media_ids = [media.attach_gif(x, gif_id)]
        post_id = x.create_post(text, quote=None if linked else quote_of, media_ids=media_ids)
        # The post is out. A ledger that cannot record it is logged, not
        # raised: an error here would invite a retry that posts it twice.
        try:
            rules.record_post(conn, post_id, kind, text, quote_of=quote_of, media=media_ids, anchor=anchor,
                              quote_author=quoted["authorId"] if quoted else None,
                              quote_handle=(quoted.get("authorUsername") or None) if quoted else None, **tagged, **made)
        except Exception as exc:  # noqa: BLE001
            print(f"hands/x: published {post_id} but could not record it: {type(exc).__name__}", file=sys.stderr)
        # A quote of a peer (brain/x-peers.txt) is a touch, whoever quoted.
        if quoted is not None:
            try:
                peers.record_touch(quoted, post_id, tagged.get("format"))
            except Exception as exc:  # noqa: BLE001
                print(f"hands/x: published {post_id} but could not record the peer touch: {type(exc).__name__}",
                      file=sys.stderr)
    return {"id": post_id, "kind": kind, "text": text, **({"linked": linked} if linked else {}),
            **({"voiced_from": voiced_from} if voiced_from else {})}


def _voiced(plain: str, kind: str) -> str:
    """My voice gate: with "voice": true, PLAIN (what happened, with the
    facts right) is rewritten by my own fine-tune (hands/tinker draft), and
    the first draft that passes my voice rules and fits a post is what goes
    on to the guard and every rule after it, tried best hook first. Off unless X_VOICE_DRAFTER=1.
    None passing is a refusal, so the caller can post PLAIN without voice."""
    if not hand.flag("X_VOICE_DRAFTER", False):
        raise hand.Refused("my voice drafter is off (X_VOICE_DRAFTER); post the text without \"voice\"", rule="voice_drafter")
    from ..tinker import jobs as tinker  # noqa: PLC0415 - only a voiced post needs it

    asked = hand.number("X_VOICE_DRAFTS", 6, 1, 8)
    # Best hook first: the drafter's judge ranks every draft's opener.
    drafts = tinker.draft({"spark": plain, "n": asked, "pick": asked}).get("drafts") or []
    for draft in drafts:
        try:
            rules.check_voice(draft, kind)
            rules.check_length(draft)
        except hand.Refused:
            continue
        return draft
    raise hand.Refused(f"none of my drafter's {asked} drafts passed my voice rules and the guard; post the text without "
                       "\"voice\", or try again", rule="voice_drafter", drafts=len(drafts))


def status_url(post: Mapping[str, Any]) -> str:
    """A post's address on X, by its author's handle when known."""
    handle = str(post.get("authorUsername") or "i")
    return f"https://x.com/{handle}/status/{post['id']}"


def _quoted(reads: Any, quote_of: str) -> Json | None:
    """The post a quote quotes, when somebody else wrote it; None when it is
    the account's own. Not knowing who wrote it fails closed, as a reply's
    target does."""
    target = reads.get_post(quote_of)
    if target is None:
        raise hand.Refused(f"X does not have post {quote_of} (deleted, protected or not visible); nothing was published",
                           rule="target")
    if not target.get("authorId"):
        raise hand.Refused(f"could not tell who wrote post {quote_of}, so nothing was published", rule="target")
    if target["authorId"] == reads.identity()["id"]:
        return None
    return target


def _author_of(reads: Any, post_id: str, *, strict: bool = False) -> str | None:
    """Who wrote an earlier quoted post, for a ledger row that predates
    `quote_author`. A post X no longer shows is nobody's. A failed read is
    nobody's too, unless `strict`: the engaged-first check needs the error,
    so a rate limit is not mistaken for "this post never summoned us"."""
    try:
        post = reads.get_post(post_id)
    except XError:
        if strict:
            raise
        return None
    return post.get("authorId") if post else None


def _thread_draft(body: Any) -> tuple[list[str], list[str], str | None]:
    """The stdin body of a thread: its texts, and the head's media ids and
    Giphy id. Anything else in it is refused, `quote_of` by name: a quote is
    not a thread."""
    if not isinstance(body, Mapping):
        raise hand.HandError('stdin must be a JSON object with "posts"')
    if body.get("quote_of") is not None:
        raise hand.Refused("a quote is not a thread: post it with hands/x post. Nothing was published.", rule="thread")
    unknown = sorted(set(body) - {"posts", "anchor", "media_ids", "gif_id"})
    if unknown:
        raise hand.HandError(f"unknown field(s) in the body: {', '.join(unknown)}")
    posts = body.get("posts")
    if not isinstance(posts, list) or not all(isinstance(t, str) and t.strip() for t in posts):
        raise hand.HandError('"posts" must be a list of non-empty strings')
    _, media_ids, gif_id, _ = _draft({"text": "-", **{k: body[k] for k in ("media_ids", "gif_id") if k in body}}, quote=False)
    return list(posts), media_ids, gif_id


def thread(body: Any, x: XApi | None = None) -> Json:
    """A thread: the first text an own post, each later one a reply to the one
    before, so readers see one thread. Every text goes through the guard and
    the length cap before anything is sent; one held or too
    long refuses the whole thread. It is one own post for the gap and the day's
    cap (checked once, for the head) and for the link budget, and its
    continuations are not replies, so they skip the reply pacing, the
    one-reply rule and `check_not_own`. If X fails part way, what went out
    stays, is recorded, and is reported (`sent`, `ids`) in the error; nothing
    is retried or deleted. The producer's tags go on the head's row."""
    body, tagged = tags.split(body)
    body, made = rules.studio_tags(body)
    texts, media_ids, gif_id = _thread_draft(body)
    rules.check_thread_size(len(texts))
    anchor = rules.check_anchor(body.get("anchor"), None)
    check_paused()
    texts = [_guarded(t, "post", context={"anchor": anchor, "thread_index": i}) for i, t in enumerate(texts)]
    for text in texts:
        rules.check_length(text)
    live = not hand.dry_run()
    conn = _db()
    rules.check_attachments(conn, media_ids, gif_id, live=live)
    with hand.lock("posting"):
        rules.check_gap(conn, "post")
        rules.check_daily_cap(conn, "post")
        rules.check_link_budget(conn, "\n".join(texts))
        if not live:
            return {"ok": True, "dry_run": True, "would_post": texts, "kind": "thread", "posts": len(texts)}
        # The ledger's one-time migration happens before anything is sent.
        rules.add_tag_columns(conn)
        x = x or twitr.client()
        if gif_id:
            media_ids = [media.attach_gif(x, gif_id)]
        ids: list[str] = []
        for index, text in enumerate(texts):
            try:
                post_id = x.create_post(text, reply_to=ids[-1] if ids else None, media_ids=media_ids if not ids else ())
            except XError as error:
                if isinstance(error, XPaused) and not ids:
                    raise  # nothing went out: the whole thread is for later
                stopped = XError(
                    f"thread stopped: post {index + 1} of {len(texts)} was not sent ({error}); "
                    f"{len(ids)} went out and stay up, nothing is retried or deleted",
                    error.status,
                )
                stopped.detail.update(
                    sent=len(ids), of=len(texts), ids=ids, failed_at=index + 1, in_doubt=_in_doubt(error),
                    **({"head_id": ids[0]} if ids else {}),
                )
                raise stopped from error
            # The post is out. A ledger that cannot record it is logged, not
            # raised: an error here would invite a retry that posts it twice.
            try:
                if ids:
                    rules.record_post(conn, post_id, "thread", text, in_reply_to=ids[-1], thread_of=ids[0])
                else:
                    rules.record_post(conn, post_id, "post", text, media=media_ids, anchor=anchor, **tagged, **made)
            except Exception as exc:  # noqa: BLE001
                print(f"hands/x: published {post_id} but could not record it: {type(exc).__name__}", file=sys.stderr)
            ids.append(post_id)
    return {"id": ids[0], "kind": "thread", "sent": len(ids), "ids": ids, "posts": texts}


def _in_doubt(error: XError) -> bool:
    """Whether a failed post may still have gone out. A 4xx is X saying no;
    a 5xx, no answer, or a 2xx without an id leaves it unknown."""
    return error.status is None or error.status >= 500


def _quote_read(x: Any) -> Any:
    """The re-read `check_engaged_first` makes of a stored mention that does
    not say what it quotes: always the X API (twitr's post shape drops quote
    references), and kept in the post cache with `quotedId` set (to "" when it
    quotes nothing), so a retry does not pay for it again."""
    api = getattr(x, "x_api", x)

    def fresh(post_id: str) -> Json | None:
        post = api.get_post(post_id)
        if post is not None:
            post = {**post, "quotedId": post.get("quotedId") or ""}
            cache.remember([post])
        return post

    return fresh


def reply(to: str, body: Any, x: XApi | None = None, *, approved: bool = False) -> Json:
    """A reply to post `to`: guard (told whom it answers), length, never the
    account's own post, attachments, then under the replying lock one reply
    per post and the pacing. The reply id is recorded the moment X returns
    it, before the ledger or anything else that can fail."""
    if not rules.is_x_id(to):
        raise hand.HandError(f"--to {rules.x_id_problem(to)}")
    body, tagged = tags.split(body)
    text, media_ids, gif_id, _ = _draft(body, quote=False)
    # A reply already sent or refused by X is turned away before any read,
    # paid or cached: a retry after a 403 costs nothing.
    conn = open_db(rules.SCHEMA + mentions.SCHEMA)
    rules.check_not_replied(conn, to)
    check_paused()
    x = x or twitr.client()
    reads = cache.reads(x)
    target = reads.get_post(to)
    if target is None:
        raise hand.Refused(f"X does not have post {to} (deleted, protected or not visible); nothing was published", rule="target")
    account = reads.identity()
    if not approved:
        rules.check_voice(text, "reply", asked=str(target.get("text") or ""))
        text = _guarded(
            text,
            "reply",
            replying_to=target.get("authorUsername"),
            context={
                "post_id": to,
                "conversation_id": target.get("conversationId"),
                "author_username": target.get("authorUsername"),
            },
        )
    rules.check_length(text)
    rules.check_not_own(target, account["id"])
    live = not hand.dry_run()
    rules.check_engaged_first(conn, target, account, lambda post_id: _author_of(reads, post_id, strict=True), _quote_read(x))
    rules.check_attachments(conn, media_ids, gif_id, live=live)
    # Classify from X's target and the local ledgers, before the lock: the
    # reserve must not depend on a model saying whether a reply is cold.
    cold = rules.cold_reply(conn, target, account)
    with hand.lock("replying"):
        rules.check_not_replied(conn, to)
        rules.check_pacing(conn)
        rules.check_reply_cap(conn, cold=cold)
        rules.check_link_budget(conn, text)
        if not live:
            return _dry(text, "reply", in_reply_to=to)
        if gif_id:
            media_ids = [media.attach_gif(x, gif_id)]
        with hand.transaction(conn):
            rules.claim_reply(conn, to)
        try:
            reply_id = x.create_post(text, reply_to=to, media_ids=media_ids)
        except XError as error:
            if _in_doubt(error):
                rules.note_reply_in_doubt(conn, to, str(error))
            elif error.status == 403:
                # X refuses this post, and will again: keep the claim, marked,
                # so a retry is refused here instead of probing X.
                rules.note_reply_refused(conn, to, str(error))
                raise hand.Refused(
                    f"{error} for a reply to post {to}: X refuses an API reply unless the post's author tagged the "
                    "account in its text or quoted one of its posts, and refuses this post the same way on every "
                    "try. Nothing was published; leave this post unanswered. Other replies are unaffected.",
                    rule="x_refused",
                    status=403,
                ) from None
            else:
                rules.release_reply(conn, to)
            raise
        # The reply is out: say so before anything else can fail or stop, so
        # nothing from here on can ever answer this post a second time. If
        # even that write fails, the claim row still stands and refuses a
        # second reply; the failure is logged, never raised, because an error
        # now would invite a retry of a reply that is already out.
        for step, record in (
            ("reply id", lambda: rules.record_reply_id(conn, to, reply_id)),
            ("pacing", lambda: rules.advance_pacing(conn, random.random())),
            ("ledger", lambda: rules.record_post(conn, reply_id, "reply", text, in_reply_to=to, media=media_ids, **tagged)),
        ):
            try:
                record()
            except Exception as exc:  # noqa: BLE001
                print(f"hands/x: replied {reply_id} but could not record the {step}: {type(exc).__name__}", file=sys.stderr)
    return {"id": reply_id, "in_reply_to": to, "kind": "reply", "text": text}


def follow_up(to: str, body: Any, x: XApi | None = None) -> Json:
    """Continues one of the account's own posts as a thread: a reply to `to`,
    which must be in the own-post ledger (`x_posts`), so it never answers
    anyone else and reads nothing from X. The rules of `reply` otherwise
    hold: the guard, the length, one reply per post (so a thread grows one
    step per call, each on its newest post), the pacing and links. Not an
    own post: no gap, no daily cap. hands/giveaway
    threads a round's judge pick, countdown and winners under its post."""
    if not rules.is_x_id(to):
        raise hand.HandError(f"--to {rules.x_id_problem(to)}")
    body, tagged = tags.split(body)
    text, media_ids, gif_id, _ = _draft(body, quote=False)
    conn = _db()
    rules.add_tag_columns(conn)
    own = conn.execute("SELECT id FROM x_posts WHERE id = ?", (to,)).fetchone()
    if own is None:
        raise hand.Refused(
            f"post {to} is not one of the account's own recorded posts; follow-up only continues those, nothing was published",
            rule="not_own",
        )
    check_paused()
    me = hand.x_handle()
    text = _guarded(text, "reply", replying_to=me, context={"post_id": to, "thread": True})
    rules.check_length(text)
    live = not hand.dry_run()
    rules.check_attachments(conn, media_ids, gif_id, live=live)
    with hand.lock("replying"):
        rules.check_not_replied(conn, to)
        rules.check_pacing(conn)
        rules.check_reply_cap(conn)
        rules.check_link_budget(conn, text)
        if not live:
            return _dry(text, "reply", in_reply_to=to)
        x = x or twitr.client()
        if gif_id:
            media_ids = [media.attach_gif(x, gif_id)]
        with hand.transaction(conn):
            rules.claim_reply(conn, to)
        try:
            reply_id = x.create_post(text, reply_to=to, media_ids=media_ids)
        except XError as error:
            if _in_doubt(error):
                rules.note_reply_in_doubt(conn, to, str(error))
            else:
                rules.release_reply(conn, to)
            raise
        for step, record in (
            ("reply id", lambda: rules.record_reply_id(conn, to, reply_id)),
            ("pacing", lambda: rules.advance_pacing(conn, random.random())),
            ("ledger", lambda: rules.record_post(conn, reply_id, "reply", text, in_reply_to=to, media=media_ids, **tagged)),
        ):
            try:
                record()
            except Exception as exc:  # noqa: BLE001
                print(f"hands/x: followed up {reply_id} but could not record the {step}: {type(exc).__name__}", file=sys.stderr)
    return {"id": reply_id, "in_reply_to": to, "kind": "reply", "text": text}


#: The switch for `like`, off unless set. X's developer guidelines
#: (https://docs.x.com/developer-guidelines, reviewed 2026-11-12): "Likes must
#: be directly initiated by the authenticated user"; automated liking "by
#: keyword, hashtag, user, or schedule" is prohibited. Every caller of this
#: verb is a model (bin/act's `like` output, the mind's `like` intent), so
#: none of its likes is user-initiated (docs/roadmap.md, P1).
LIKES_FLAG = "X_LIKES"


def like(post_id: str, x: XApi | None = None) -> Json:
    """Likes a post as the account. Refused (`likes_off`) unless X_LIKES is
    on, under DRY_RUN too, so a rehearsal shows what the live run would do.
    Nothing is said, so there is no guard; under DRY_RUN nothing reaches X,
    not even "who am I". A like that went out is written to `x_likes`."""
    if not rules.is_x_id(post_id):
        raise hand.HandError("the post to like must be a numeric X post id")
    if not hand.flag(LIKES_FLAG, False):
        raise hand.Refused(
            "likes are off: X's developer guidelines prohibit automated likes (a like must be initiated by the "
            "person who owns the account), and every like here is chosen by a model; nothing was liked",
            rule="likes_off",
        )
    if hand.dry_run():
        return {"dry_run": True, "would_like": post_id}
    check_paused()
    x = x or twitr.client()
    x.like_post(post_id, user_id=cache.reads(x).identity()["id"])
    # The like is out: a ledger that cannot record it is logged, not raised.
    try:
        rules.record_like(_db(), post_id)
    except Exception as exc:  # noqa: BLE001
        print(f"hands/x: liked {post_id} but could not record it: {type(exc).__name__}", file=sys.stderr)
    return {"liked": post_id}


def unsay(post_id: str, confirm: bool, x: XApi | None = None) -> Json:
    """Deletes one of the account's own posts. Without `confirm` it only
    shows what would go, so a deletion is always a second, deliberate call."""
    if not rules.is_x_id(post_id):
        raise hand.HandError("the post to unsay must be a numeric X post id")
    x = x or twitr.client()
    reads = cache.reads(x)
    post = reads.get_post(post_id)
    if post is None:
        raise hand.Refused(f"X does not have post {post_id}; nothing to unsay", rule="target")
    if post.get("authorId") != reads.identity()["id"]:
        raise hand.Refused(f"post {post_id} is not the account's own; only its own posts can be unsaid", rule="self")
    if not confirm:
        return {"preview": True, "would_delete": post_id, "post": post}
    if hand.dry_run():
        return {"dry_run": True, "would_delete": post_id}
    return {"id": post_id, "deleted": x.delete_post(post_id)}
