"""What became of the asks in Teeny's pull requests (teeny_hands.requests).

An ask the mind answered with a pull request is `in_pr`, with its number in
the ledger (bin/teeny pr). Each sweep reads every such pull request once: a
merged one marks its ask `merged`, one closed unmerged marks it `closed`
with the closer's reason, the last thing they said on it, quoted as their
words. `requests.outcome` moves the note and tells whoever asked. Outcomes
not told yet (an inbox that could not be written) are told again here.

The ledger's `pr` is what is read, never a pull request's body: anybody can
write "Ledger ask: N" in a body. The one exception is a workaround's hand fix
(teeny_hands.workarounds): it closes as `merged` when a merged pull request
names it and changes that hand, since a change to a hand merges only by a
person, often from a branch of their own rather than Teeny's draft. A
workaround's pull request that closes, or merges without changing the hand,
leaves its ask waiting on a person again, never `closed`.
"""

from __future__ import annotations

from typing import Any

from .. import hand, requests, workarounds
from ..build import selfclone
from ..gh.client import GitHubError, is_own, split_repo
from .api import PullsApi

Json = dict[str, Any]

#: The most of the closer's last comment kept as the reason.
REASON_CHARS = 300


def _reason(api: PullsApi, owner: str, name: str, number: int) -> str:
    """The closer and what they last said on the pull request, as their
    words; or who closed it, with no comment."""
    try:
        closer = api.closed_by(owner, name, number)
    except GitHubError:
        closer = None
    said = [c for c in api.comments(owner, name, number) if c.get("kind") == "comment" and c.get("body", "").strip()]
    theirs = [c for c in said if closer and c.get("user") == closer]
    if not theirs and not closer:
        theirs = [c for c in said if not (isinstance(c.get("user"), str) and is_own(c["user"]))]
    who = closer or "someone"
    if not theirs:
        return f"closed unmerged by {who}, with no comment"
    words = " ".join(theirs[-1]["body"].split())
    if len(words) > REASON_CHARS:
        words = words[: REASON_CHARS - 3].rstrip() + "..."
    return f"closed unmerged by {who}, who last said (their words): \"{words}\""


def _hand_fixes(api: PullsApi, owner: str, name: str, stand_ins: list[Json]) -> dict[int, int]:
    """ask id -> the pull request that fixed its hand: recently merged,
    naming the ask (`Ledger ask: N`) and changing the hand it names. Who
    opened it does not matter: a change to a hand merges only by a person."""
    keys = {a["id"]: a["key"] for a in stand_ins}
    fixes: dict[int, int] = {}
    for pr in api.merged_pulls(owner, name):
        wanted = [i for i in workarounds.named_asks(pr.get("body")) if i in keys and i not in fixes]
        if not wanted or not isinstance(pr.get("number"), int):
            continue
        files = [f.get("filename") for f in api.files(owner, name, pr["number"])[0]]
        for i in wanted:
            if workarounds.touches_hand(files, keys[i]):
                fixes[i] = pr["number"]
    return fixes


def _ended(api: PullsApi, owner: str, name: str, ask: Json, pr: Json, number: int) -> Json | None:
    """The outcome of an ask whose pull request NUMBER ended, or None while
    it is open. A workaround's hand fix is merged only by a change to that
    hand; otherwise it waits on a person again (requests.release_pr)."""
    stand_in = ask.get("key") if ask.get("source") == requests.WORKAROUND else None
    if pr.get("merged") or pr.get("merged_at"):
        if stand_in and not workarounds.touches_hand([f.get("filename") for f in api.files(owner, name, number)[0]],
                                                     stand_in):
            return requests.release_pr(ask["id"], f"pull request #{number} merged without changing hands/"
                                       f"{stand_in.split(':', 1)[0]}; the hand fix is still owed")
        by = pr.get("merged_by")
        return requests.outcome(ask["id"], "merged", f"pull request #{number} merged" + (f" by {by}" if by else ""),
                                pr=number, by="babysitter")
    if pr.get("state") != "closed":
        return None
    if stand_in:
        return requests.release_pr(ask["id"], _reason(api, owner, name, number) + "; the hand fix is still owed")
    return requests.outcome(ask["id"], "closed", _reason(api, owner, name, number), pr=number, by="babysitter")


def settle(api: PullsApi | None = None) -> Json | None:
    """Marks each in_pr ask whose pull request ended, and each workaround's
    hand fix that merged; None when there is nothing to watch or tell."""
    watched = requests.by_pr("in_pr")
    stand_ins = requests.workarounds()
    owed = requests.tell_owed()
    if not watched and not stand_ins:
        return {"told": owed} if owed else None
    api = api or PullsApi()
    owner, name = split_repo(selfclone.repo())
    settled, errors = [], []
    keys = {a["id"]: a["key"] for a in stand_ins}
    done_ids: set[int] = set()
    if stand_ins:
        try:
            fixes = _hand_fixes(api, owner, name, stand_ins)
        except (GitHubError, hand.HandError) as exc:
            fixes = {}
            errors.append({"workarounds": True, "error": str(exc)[:200]})
        for a in stand_ins:
            if a["id"] not in fixes:
                continue
            number = fixes[a["id"]]
            try:
                done = requests.outcome(a["id"], "merged", f"the hand fix merged in pull request #{number}",
                                        pr=a["pr"] or number, by="babysitter")
                settled.append({"id": a["id"], "pr": number, "status": done["status"]})
                done_ids.add(a["id"])
            except (hand.HandError, hand.Refused) as exc:
                errors.append({"id": a["id"], "pr": number, "error": str(exc)[:200]})
    # A workaround's draft for a person waits needs_person, naming its pull request.
    drafts = [{"id": a["id"], "source": requests.WORKAROUND, "pr": a["pr"]} for a in stand_ins
              if a["status"] == "needs_person" and a["pr"]]
    for ask in watched + drafts:
        if ask["id"] in done_ids:
            continue
        number = int(ask["pr"])
        ask = {**ask, "key": keys.get(ask["id"])}
        try:
            pr = api.pull(owner, name, number)
            done = _ended(api, owner, name, ask, pr, number) if pr is not None else None
            if done is not None:
                settled.append({"id": ask["id"], "pr": number, "status": done["status"]})
        except (GitHubError, hand.HandError, hand.Refused) as exc:
            errors.append({"id": ask["id"], "pr": number, "error": str(exc)[:200]})
    out: Json = {}
    if settled:
        out["settled"] = settled
    if errors:
        out["errors"] = errors
    if owed:
        out["told"] = owed
    return out or None
