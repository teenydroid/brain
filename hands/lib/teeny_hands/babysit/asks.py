"""What became of the asks in Teeny's pull requests (teeny_hands.requests).

An ask the mind answered with a pull request is `in_pr`, with its number in
the ledger (bin/teeny pr). Each sweep reads every such pull request once: a
merged one marks its ask `merged`, one closed unmerged marks it `closed`
with the closer's reason, the last thing they said on it, quoted as their
words. `requests.outcome` moves the note and tells whoever asked. Outcomes
not told yet (an inbox that could not be written) are told again here.

The ledger's `pr` is what is read, never a pull request's body: anybody can
write "Ledger ask: N" in a body.
"""

from __future__ import annotations

from typing import Any

from .. import hand, requests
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


def settle(api: PullsApi | None = None) -> Json | None:
    """Marks each in_pr ask whose pull request ended; None when there is
    nothing to watch or tell."""
    watched = requests.by_pr("in_pr")
    owed = requests.tell_owed()
    if not watched:
        return {"told": owed} if owed else None
    api = api or PullsApi()
    owner, name = split_repo(selfclone.repo())
    settled, errors = [], []
    for ask in watched:
        number = int(ask["pr"])
        try:
            pr = api.pull(owner, name, number)
            if pr is None:
                continue
            if pr.get("merged") or pr.get("merged_at"):
                by = pr.get("merged_by")
                done = requests.outcome(ask["id"], "merged", f"pull request #{number} merged"
                                        + (f" by {by}" if by else ""), pr=number, by="babysitter")
            elif pr.get("state") == "closed":
                done = requests.outcome(ask["id"], "closed", _reason(api, owner, name, number), pr=number,
                                        by="babysitter")
            else:
                continue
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
