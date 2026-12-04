"""hands/guard's verbs (docs/hands.md, "guard").

  check     stdin {"text", "surface"?, "kind"?, "replying_to"?, "max_emoji"?, "context"?}
            -> {"ok": true, "text"}; held -> refused "held" with the category
            and hold id; refused (rewrite it) -> refused <why>, rewrite true
  check --fields title,body
            stdin {"title", "body", "surface", "kind"?, "max_emoji"?, "context"?}
            -> {"ok": true, "fields": {"title", "body"}}, each rewritten; a
            failure names its `field`, and the draft writes at most one hold
  inbound   stdin {"text", "surface"?, "context"?} -> {"ok": true}, or held
  style     stdin {"text", "replying_to"?, "max_emoji"?} -> {"text", "length", "emoji"}
            (no emoji cut unless max_emoji is given; the length cut is X's)
  holds list [--status S] [--limit N] | approve ID [--note T] [--quiet] | reject ID [--note T] [--quiet]
  holds release ID [--note T] [--quiet]
  links list | approve HOST[/PATH]
  repeats [--days N] -> {"repeats", "by_surface"}: near-duplicate posts the
            posting rules refused over the last N days (default 30); none
            are refused since 2026-11-22, so this counts the old rows
  rescreen  -> the re-screen's counts: the holds a judge outage made, asked
            about again (rescreen.py; the pinned guard-rescreen job)
  expire --category links --direction outbound --older-than-days N [--dry-run]
            -> {"expired", "kept", "oldest_kept_days", "dry_run"}: the pending
            outbound link holds older than N days (3..365), closed as
            `expired` (never posted, kept in the store with their reason, for
            audit); `--dry-run` counts without closing any (issue #924). A bad
            argument is refused (exit 2); a store that stays locked is exit 3,
            with nothing changed
  truth     stdin {"text", "facts"} -> {"truthful", "unsupported", "reason", "judged", "path"}:
            whether every hard claim in the text (money and the token; news
            said as fact about a real person or company) is supported by
            `facts`, the non-empty list of desk items and inputs it may draw
            on (anchor.py, `truth`); a bit Teeny invents about itself is
            never a claim. A verdict, never a hold: anything but a clear yes
            is truthful false, except that a judge that could not judge is
            stood in for by the code check (`path` "code": truthful only with
            no amount of money and no buy or sell call; TRUTH_FAIL_CLOSED=1
            makes it a no). Off
            (TRUTH_JUDGE=0) it is truthful true with judged false, so a
            caller that needs a judgment checks `judged`
  quote     stdin {"text", "quoted", "with"?} -> {"reacts", "reason", "judged"}:
            whether a reader of the quoted post would read the quote as a
            reaction to it (quote.py; hands/x peer-suggest asks). Fails OPEN:
            off (QUOTE_JUDGE=0), unreachable or unreadable is reacts true with
            judged false; only a clear no is reacts false
  clarity   stdin {"text", "meaning"?, "quoted"?} -> {"clear": true, "says", "unknown": [],
            "vague": [], "reason", "judged": false}: the cold reader's old verb,
            kept so a caller that still asks (bin/studio's advisory read) gets
            an answer. Since 2026-11-22 it asks no model and always passes:
            clarity is taste, and the guard keeps only the content list
  view      stdin {"image", "intent", "caption"?} -> {"ok", "sees", "on_model",
            "readable", "reason", "judged"}: whether a vision model that has never
            heard of Teeny sees Teeny on model, can read `caption` and takes
            `intent` from the picture (viewer.py). A verdict, never a hold:
            anything but a clear yes is ok false. Off (VIEWER_JUDGE=0) it is ok
            true with judged false. Nothing posts through it yet
  skit      stdin {"skit", "text", "story"} -> {"ok", "rule", "reason", "screen", "judged"}:
            the hard lines for a parody video of a public figure (skit.py): code's
            screen first (`screen` lists every reason), then the safety judge's model
            with the skit rules. A verdict, never a hold; anything but a clear
            "allowed" is ok false, and there is no switch that turns it off
  film      stdin {"film", "story"} -> {"ok", "rule", "reason", "screen", "judged"}: a story
            film (film.py): the skit's hard lines on every beat, Teeny's narration and
            the sound cues screened, every beat's clip prompt under the task cap, then
            the safety judge once on the whole film. Fails closed, as skit does
  view-skit stdin {"frames", "label", "intent"} -> {"ok", "sees", "labelled", "prohibited",
            "looks_real", "reason", "judged"}: the viewer on frames of a rendered skit
            (viewer.view_skit): the label read on at least half of them, nothing
            prohibited, nothing that passes for real footage, the logline taken
  view-remake stdin {"frames", "label"|null, "intent", "stage": "keys"|"cut", "shots"?} -> view-skit's
            fields and {"teeny", "interacts"} (viewer.view_remake): on the keyframes
            (no label; Teeny on model in every one) or on the cut (the label on at
            least half; Teeny on model on at least half); nobody meets Teeny
  remake    stdin {"remake", "text", "story", "study"} -> {"ok", "rule", "reason", "screen", "judged"}:
            the hard lines for a remake, a popular video re-created with a public
            figure and Teeny as a bystander (remake.py): the skit screens, Teeny's
            own field, the source study's gate, then the judge. No off switch

`approve` records the decision and carries out what needs no other hand
(allowlisting a cut link). `release` approves a withheld draft by publishing
it: the hold is claimed atomically (`holds.claim_release`), published through
the hand that owns its surface (today X, through `teeny_hands.x.publish`,
with the posting rules and DRY_RUN; the guard itself is not asked again,
because the operator's approval is the decision it deferred), and on failure
put back to pending with the error (`holds.unclaim_release`). Under DRY_RUN
a release claims nothing and says what it would publish.

A decision on one of the account's own drafts is told to whoever drafted it,
as a `<surface> · hold` stimulus (`holds.tell_drafter`): the hold id, the
draft's ref, the decision and the note, never the held text. `--quiet`
decides without telling: for closing a pile of stale holds at once.
"""

from __future__ import annotations

import argparse
from typing import Any, Mapping

from .. import hand
from . import anchor, clarity, film, gate, holds, quote, remake, skit, viewer
from .links import parse_allowlist
from .style import apply_house_style, count_emoji, post_length, x_max_length


def _body(body: Any, *keys: str) -> dict[str, Any]:
    """The JSON body, with a string `text`, and nothing but `keys` besides."""
    if not isinstance(body, dict):
        raise hand.HandError("stdin must be a JSON object with a text")
    if not isinstance(body.get("text"), str):
        raise hand.HandError("text must be a string")
    unknown = set(body) - {"text", *keys}
    if unknown:
        raise hand.HandError(f"unknown field(s): {', '.join(sorted(unknown))}")
    return body


def _optional(body: dict[str, Any], key: str, kind: type, what: str) -> Any:
    value = body.get(key)
    if value is not None and (not isinstance(value, kind) or isinstance(value, bool)):
        raise hand.HandError(f"{key} must be {what}")
    return value


def _max_emoji(body: dict[str, Any]) -> int | None:
    value = _optional(body, "max_emoji", int, "a whole number")
    if value is not None and value < 0:
        raise hand.HandError("max_emoji must not be negative")
    return value


def check(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    if args.fields is not None:
        return _check_fields(args.fields, body)
    body = _body(body, "surface", "kind", "replying_to", "max_emoji", "context")
    verdict = gate.check_outbound(
        body["text"],
        surface=_optional(body, "surface", str, "a string") or "x",
        kind=_optional(body, "kind", str, "a string") or "post",
        replying_to=_optional(body, "replying_to", str, "a string"),
        max_emoji=_max_emoji(body),
        context=_optional(body, "context", dict, "an object"),
    )
    if verdict.kind == "hold":
        # judge_failed: the judge could not judge it (unreachable, unreadable),
        # as hands/x says it, so a caller can tell a failure from a verdict.
        raise hand.Refused("held", category=verdict.category, hold_id=verdict.hold_id,
                           **({"judge_failed": True} if verdict.judge_failed else {}))
    if verdict.kind == "refuse":
        raise hand.Refused(verdict.reason, rewrite=True)
    return {"text": verdict.text}


def quote_check(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    return quote.cli_body(body)


def truth_check(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    body = _body(body, "facts")
    if not body["text"].strip():
        raise hand.HandError("text must not be empty")
    if not isinstance(body.get("facts"), list) or not body["facts"]:
        raise hand.HandError("facts must be a non-empty list of the items the text may draw on")
    return anchor.truth(body["text"], body["facts"])


def clarity_check(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    body = _body(body, "meaning", "quoted")
    if not body["text"].strip():
        raise hand.HandError("text must not be empty")
    return clarity.judge(body["text"], _optional(body, "meaning", str, "a string"),
                         _optional(body, "quoted", str, "a string"))


def view_check(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    if not isinstance(body, dict):
        raise hand.HandError("stdin must be a JSON object with an image and an intent")
    unknown = set(body) - {"image", "intent", "caption"}
    if unknown:
        raise hand.HandError(f"unknown field(s): {', '.join(sorted(unknown))}")
    if not isinstance(body.get("image"), str) or not body["image"].strip():
        raise hand.HandError("image must be the path of a picture under state/media/ or brain/assets/")
    if not isinstance(body.get("intent"), str) or not body["intent"].strip():
        raise hand.HandError("intent must say what the picture is meant to get across")
    return viewer.view(body["image"], body["intent"], _optional(body, "caption", str, "a string"))


def skit_check(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    if not isinstance(body, dict):
        raise hand.HandError("stdin must be a JSON object with a skit, its text and its story")
    unknown = set(body) - {"skit", "text", "story"}
    if unknown:
        raise hand.HandError(f"unknown field(s): {', '.join(sorted(unknown))}")
    return skit.check(body.get("skit"), body.get("text"), body.get("story"))


def film_check(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    if not isinstance(body, dict):
        raise hand.HandError("stdin must be a JSON object with a film and its story")
    unknown = set(body) - {"film", "story"}
    if unknown:
        raise hand.HandError(f"unknown field(s): {', '.join(sorted(unknown))}")
    return film.check(body.get("film"), body.get("story"))


def view_skit_check(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    if not isinstance(body, dict):
        raise hand.HandError("stdin must be a JSON object with frames, a label and an intent")
    unknown = set(body) - {"frames", "label", "intent"}
    if unknown:
        raise hand.HandError(f"unknown field(s): {', '.join(sorted(unknown))}")
    return viewer.view_skit(body.get("frames"), body.get("label"), body.get("intent"))


def remake_check(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    if not isinstance(body, dict):
        raise hand.HandError("stdin must be a JSON object with a remake, its text, its story and its study")
    unknown = set(body) - {"remake", "text", "story", "study"}
    if unknown:
        raise hand.HandError(f"unknown field(s): {', '.join(sorted(unknown))}")
    return remake.check(body.get("remake"), body.get("text"), body.get("story"), body.get("study"))


def view_remake_check(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    if not isinstance(body, dict):
        raise hand.HandError("stdin must be a JSON object with frames, a label or null, an intent and a stage")
    unknown = set(body) - {"frames", "label", "intent", "stage", "shots"}
    if unknown:
        raise hand.HandError(f"unknown field(s): {', '.join(sorted(unknown))}")
    return viewer.view_remake(body.get("frames"), body.get("label"), body.get("intent"), body.get("stage"),
                              shots=body.get("shots"))


def _field_names(value: str) -> list[str]:
    names = [name.strip() for name in value.split(",") if name.strip()]
    if not names or len(set(names)) != len(names):
        raise hand.HandError("--fields is a comma-separated list of distinct field names")
    return names


def _check_fields(spec: str, body: Any) -> Mapping[str, Any]:
    names = _field_names(spec)
    if not isinstance(body, dict):
        raise hand.HandError(f"stdin must be a JSON object with {', '.join(names)}")
    unknown = set(body) - {*names, "surface", "kind", "max_emoji", "context"}
    if unknown:
        raise hand.HandError(f"unknown field(s): {', '.join(sorted(unknown))}")
    for name in names:
        if not isinstance(body.get(name), str):
            raise hand.HandError(f"{name} must be a string")
    verdict = gate.check_fields(
        {name: body[name] for name in names},
        surface=_optional(body, "surface", str, "a string") or "x",
        kind=_optional(body, "kind", str, "a string") or "post",
        max_emoji=_max_emoji(body),
        context=_optional(body, "context", dict, "an object"),
    )
    if verdict.kind == "hold":
        raise hand.Refused("held", category=verdict.category, hold_id=verdict.hold_id, field=verdict.field)
    if verdict.kind == "refuse":
        raise hand.Refused(verdict.reason, rewrite=True, field=verdict.field)
    return {"fields": verdict.fields}


def inbound(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    body = _body(body, "surface", "context")
    verdict = gate.inbound(
        body["text"],
        surface=_optional(body, "surface", str, "a string") or "x",
        context=_optional(body, "context", dict, "an object"),
    )
    if verdict.kind == "hold":
        raise hand.Refused("held", category=verdict.category, hold_id=verdict.hold_id)
    return {}


def style(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    body = _body(body, "replying_to", "max_emoji")
    max_emoji = _max_emoji(body)
    styled = apply_house_style(
        body["text"],
        max_emoji=max_emoji,
        max_length=x_max_length(),
        replying_to=_optional(body, "replying_to", str, "a string"),
    )
    return {"text": styled.text, "length": post_length(styled.text), "emoji": count_emoji(styled.text)}


def holds_list(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    return {"holds": holds.list_holds(args.status, args.limit), "counts": holds.counts()}


def _review(decision: str):
    def review(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
        reviewed = holds.review_hold(args.id, decision, args.note, refresh_links=gate.refresh_approved_links,
                                     tell=not getattr(args, "quiet", False))
        if reviewed is None:
            raise hand.HandError(f"no hold {args.id}")
        return {"hold": reviewed}

    return review


def _release_x(held: dict[str, Any]) -> str:
    """Publishes a withheld X draft: a reply when its context names the post
    it answered, an own post otherwise."""
    from ..x import publish  # the X keys are hands/x's; only a release needs them

    context = held["context"]
    kind = context.get("post_kind") or "post"
    if kind == "reply":
        post_id = context.get("post_id")
        if not post_id:
            raise hand.Refused("the held reply does not say which post it answered", rule="release")
        out = publish.reply(str(post_id), {"text": held["text"]}, approved=True)
        return f"published on X as {out['id']} (a reply to {post_id})"
    if kind != "post":
        raise hand.Refused(f"a held {kind} cannot be released yet; only posts and replies", rule="release")
    # The anchor the draft was held with (hands/x passes it in the context),
    # kept on the ledger row; a hold made without one is anchored on itself.
    anchor_ = context.get("anchor") or f"hold:{held['id']}"
    out = publish.post({"text": held["text"], "anchor": anchor_}, approved=True)
    return f"published on X as {out['id']}"


# The hand that publishes a released draft, by its surface. A surface not
# here (github, moltbook, mail until their hands release) is refused before
# anything is claimed.
RELEASERS = {"x": _release_x}


def holds_release(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    held = holds.get(args.id)
    if held is None:
        raise hand.HandError(f"no hold {args.id}")
    if held["kind"] != "draft":
        raise hand.Refused(f"hold {args.id} is a {held['kind']}, not a withheld draft; approve or reject it", rule="release")
    surface = held["context"].get("surface")
    releaser = RELEASERS.get(surface)
    if releaser is None:
        raise hand.Refused(f"nothing releases a {surface} draft yet; approve or reject it", rule="release")
    if held["status"] != "pending":
        return {"hold": held}
    if hand.dry_run():
        return {"dry_run": True, "would_release": args.id, "surface": surface, "text": held["text"]}
    reviewed = holds.review_hold(args.id, "approved", args.note, release=releaser, tell=not getattr(args, "quiet", False))
    return {"hold": reviewed}


def review_run(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    """The hold reviewer's pass (review.py; docs/roadmap.md, G4)."""
    from . import review

    return review.run(args.limit)


def rescreen_run(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    """The re-screen's pass (rescreen.py): what came of each outage hold."""
    from . import rescreen

    return {"rescreen": rescreen.run()}


def expire_run(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    """The stale-hold expiry (issue #924): pending outbound link holds older
    than N days, closed as `expired`, never posted. Only `links` and
    `outbound` are accepted, and N must be 3..365: a bad argument is refused
    (exit 2), never an error, so a typo cannot wipe fresh holds. A store
    that stays locked fails as `hand.StoreError` (exit 3), with nothing
    changed. The flags are checked here, not by argparse, so every bad
    argument reaches this refusal instead of argparse's exit 1."""
    if args.category != "links":
        raise hand.Refused(f"expire only closes links holds, not {args.category!r}", rule="expire")
    if args.direction != "outbound":
        raise hand.Refused(f"expire only closes outbound holds, not {args.direction!r}", rule="expire")
    try:
        days = int(args.older_than_days)
    except (TypeError, ValueError):
        raise hand.Refused(f"--older-than-days must be a whole number, not {args.older_than_days!r}", rule="expire")
    if not 3 <= days <= 365:
        raise hand.Refused("--older-than-days must be 3..365", rule="expire")
    return holds.expire_stale(args.category, args.direction, days, dry_run=args.dry_run)


def reviews_list(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    from . import review

    return {"reviews": review.listing(args.sampled, args.limit)}


def links_list(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    return {"links": holds.approved_link_rows()}


def links_approve(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    entry = args.entry.strip().lower()
    parsed = parse_allowlist([entry])
    if not parsed or not parsed[0].host:
        raise hand.HandError("give a host, or host/path, to allow")
    holds.allow_link(entry, None)
    gate.refresh_approved_links()
    return {"entry": entry}


def repeats_count(args: argparse.Namespace, body: Any) -> Mapping[str, Any]:
    from . import repeats

    return repeats.count(args.days)


def _days(value: str) -> int:
    days = int(value)
    if not 1 <= days <= 365:
        raise argparse.ArgumentTypeError("--days is 1..365")
    return days


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="hands/guard", description="Teeny's content filter.")
    verbs = p.add_subparsers(dest="verb")

    check_p = verbs.add_parser("check")
    check_p.add_argument("--fields", metavar="A,B", help="screen these fields of the body, not its text")
    check_p.set_defaults(handler=check, takes_body=True)
    for name, handler in (("inbound", inbound), ("style", style), ("truth", truth_check),
                          ("quote", quote_check), ("clarity", clarity_check), ("view", view_check),
                          ("skit", skit_check), ("film", film_check), ("view-skit", view_skit_check), ("remake", remake_check),
                          ("view-remake", view_remake_check)):
        verbs.add_parser(name).set_defaults(handler=handler, takes_body=True)

    holds_p = verbs.add_parser("holds").add_subparsers(dest="action")
    listing = holds_p.add_parser("list")
    listing.add_argument("--status", choices=holds.STATUSES)
    listing.add_argument("--limit", type=int)
    listing.set_defaults(handler=holds_list)
    for decision, name in (("approved", "approve"), ("rejected", "reject")):
        review = holds_p.add_parser(name)
        review.add_argument("id", type=int)
        review.add_argument("--note")
        review.add_argument("--quiet", action="store_true", help="decide without telling the drafter")
        review.set_defaults(handler=_review(decision))
    release = holds_p.add_parser("release")
    release.add_argument("id", type=int)
    release.add_argument("--note")
    release.add_argument("--quiet", action="store_true", help="release without telling the drafter")
    release.set_defaults(handler=holds_release)

    review_p = verbs.add_parser("review")
    review_p.add_argument("--limit", type=int, default=10)
    review_p.set_defaults(handler=review_run)
    reviews_p = verbs.add_parser("reviews")
    reviews_p.add_argument("--sampled", action="store_true", help="only the releases queued for the operator to read")
    reviews_p.add_argument("--limit", type=int, default=100)
    reviews_p.set_defaults(handler=reviews_list)
    verbs.add_parser("rescreen").set_defaults(handler=rescreen_run)

    expire_p = verbs.add_parser("expire")
    expire_p.add_argument("--category", help="the hold category to expire: only links")
    expire_p.add_argument("--direction", help="the hold direction to expire: only outbound")
    expire_p.add_argument("--older-than-days", metavar="N",
                          help="expire holds older than N days (3..365)")
    expire_p.add_argument("--dry-run", action="store_true", help="count without closing any hold")
    expire_p.set_defaults(handler=expire_run)

    links_p = verbs.add_parser("links").add_subparsers(dest="action")
    links_p.add_parser("list").set_defaults(handler=links_list)
    approve = links_p.add_parser("approve")
    approve.add_argument("entry", metavar="HOST[/PATH]")
    approve.set_defaults(handler=links_approve)

    counted = verbs.add_parser("repeats")
    counted.add_argument("--days", type=_days, default=30)
    counted.set_defaults(handler=repeats_count)
    return p


def main(argv: list[str]) -> int:
    return hand.run("guard", parser(), argv)
