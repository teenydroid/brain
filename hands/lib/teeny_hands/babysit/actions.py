"""The only way hands/babysit writes. Every write runs, in this one
invocation: the watched-repository check, its switch, a fresh audit, the
rules, DRY_RUN, GitHub, and the ledger (`babysit_actions`).

  triage  the verdict as labels (`babysit:<verdict>`, and `security`,
          `prompt-injection`, `frozen-path` when they apply) and, once per
          head and verdict, the audit as a comment through hands/gh's
          `comment` (the guard, DRY_RUN, the gh ledger). Off unless BABYSIT=1.
          A comment the guard holds or refuses is remembered (`comment_held`,
          per head, verdict and words) and not asked again until one of
          them changes: its hold waits for the operator, and every retry
          was another hold (#368, 2026-11-18: one every sweep).
  merge   a pull request whose fresh audit is `ready`, at the head the
          caller named, into the default branch, under the merge lock and
          BABYSIT_MERGES_PER_DAY. Off unless BABYSIT_MERGE=1. A self-merge
          (Teeny's evolve PR, ready on teeny/eval with no approval; see
          audit.py) is also capped by BABYSIT_SELF_MERGES_PER_DAY, recorded
          as `self_merge`, and queues a deploy of the merge (deploy.py).
          With BABYSIT_SELF_MERGE_ALL (every teeny/ pull request of Teeny's
          merging on green CI), the caps are BABYSIT_MERGES_PER_DAY and
          BABYSIT_SELF_MERGES_PER_DAY at 12 each by default, 48 at most.
          With BABYSIT_EVAL_AFFECTED, a self-change whose targeted eval
          regressed is labelled babysit:eval-regressed (`hold_regressed`,
          evalgate.py); its audit is already failing, so nothing merges it.
  sweep   with BABYSIT_SELF_MERGE_ALL, first the last deploy judged
          (rollback.py) and the report of the babysitter's agent carried out
          (sitter.collect); then both, for every open pull request on the
          watched repositories; then the agent's next pull request laid out
          (sitter.queue); then a merge to main the babysitter did not make
          queued (deploy.follow, BABYSIT_DEPLOY_ALL); then the pending
          deploy, last: a restart ends this process.

The comment is the babysitter's own words: rules, places and check names.
It never quotes the pull request, so a payload is not repeated back where a
model on the other side would read it.
"""

from __future__ import annotations

import hashlib
from typing import Any, Mapping

from .. import hand
from ..gh import actions as gh_actions
from . import audit as auditing
from . import asks, deploy, ended, evalgate, ledger, policy, rollback, sitter
from .api import PullsApi

Json = dict[str, Any]

LABEL_PREFIX = "babysit:"
DEFAULT_MERGES_PER_DAY = 3
DEFAULT_SELF_MERGES_PER_DAY = 2
#: With BABYSIT_SELF_MERGE_ALL every self-change merges itself, so the caps
#: are the day's work rather than a trickle, and the same settings lift them.
ALL_MERGES_PER_DAY = 12
ALL_SELF_MERGES_PER_DAY = 12
ALL_MAX_PER_DAY = 48
MERGE_METHODS = ("merge", "squash", "rebase")

_HEADLINES = {
    "blocked": "blocked: the babysitter will not merge this, approved or not.",
    "failing": "failing: something is red or in conflict.",
    "needs_operator": "needs the operator: an operator has to approve this exact head before it can merge.",
    "needs_review": "needs a review: a maintainer has to approve this exact head before it can merge.",
    "waiting": "waiting: checks are running or GitHub is still working it out.",
    "ready": "ready: approved at this head (or Teeny's own pull request with what stands in for that), green, nothing flagged.",
}


def _body(body: Any, required: tuple[str, ...], optional: tuple[str, ...] = ()) -> dict[str, Any]:
    if not isinstance(body, Mapping):
        raise hand.HandError(f"stdin must be a JSON object with {', '.join(required)}")
    unknown = sorted(set(body) - {*required, *optional})
    if unknown:
        raise hand.HandError(f"unknown field(s) in the body: {', '.join(unknown)}")
    for key in required:
        if key not in body:
            raise hand.HandError(f'"{key}" is required')
    number = body.get("number")
    if "number" in required and (isinstance(number, bool) or not isinstance(number, int) or number < 1):
        raise hand.HandError('"number" must be a pull request number')
    return dict(body)


# --- what the audit says, as labels and words -----------------------------------------------


def labels_for(result: Mapping[str, Any]) -> list[str]:
    rules = {str(f["rule"]) for f in result.get("findings", [])}
    labels = [LABEL_PREFIX + str(result["verdict"]).replace("_", "-")]
    if result.get("injections"):
        labels.append("prompt-injection")
    if rules & {"secret", "secret_path", "injection:bidi_control", "injection:unicode_tags"}:
        labels.append("security")
    if "frozen" in rules:
        labels.append("frozen-path")
    if "eval_regressed" in rules:
        labels.append(evalgate.LABEL)
    return labels


def hold_regressed(result: Mapping[str, Any], api: PullsApi) -> Json | None:
    """A self-change whose targeted eval regressed (evalgate.py): its audit
    is already `failing`, so nothing merges it; this labels it
    babysit:eval-regressed and records `eval_held`, once per head, whether
    or not triage (BABYSIT) is on. None when there is nothing to hold."""
    if not evalgate.regressed(dict(result)):
        return None
    repo, number, sha = str(result["repo"]), int(result["number"]), result.get("head_sha")
    out: Json = {"repo": repo, "number": number, "held": "eval_regressed"}
    if hand.dry_run():
        return {**out, "dry_run": True}
    if evalgate.LABEL not in (result.get("labels") or []):
        owner, name = repo.split("/", 1)
        api.add_labels(owner, name, number, [evalgate.LABEL])
        if isinstance(result.get("labels"), list):
            result["labels"].append(evalgate.LABEL)  # type: ignore[union-attr]
    if not ledger.acted("eval_held", repo, number, sha):
        ledger.record_action("eval_held", repo, number, sha, eval=result.get("eval_affected"),
                             audit_id=result.get("audit_id"))
    return out


def report(result: Mapping[str, Any]) -> str:
    """The audit as a comment: fixed words, rule names, paths and check names."""
    lines = [f"**babysitter** · {_HEADLINES.get(str(result['verdict']), str(result['verdict']))}", ""]
    sha = str(result.get("head_sha") or "")[:12]
    lines.append(f"head `{sha}` · author tier `{result.get('tier')}`")
    if result.get("self_merge") and result.get("sitter"):
        lines.append("no person approved this head: Teeny's own pull request, every required check is green at this "
                     "head, no review bot's or trusted person's thread is open and the babysitter's agent said merge at it "
                     "(`BABYSIT_SELF_MERGE_ALL`)")
    elif result.get("self_merge") and result.get("gate") == "checks":
        lines.append("no person approved this head: Teeny's own pull request, every required check is green "
                     "at this head and nothing else is flagged (`BABYSIT_SELF_MERGE_ALL`)")
    elif result.get("self_merge"):
        lines.append(f"no person approved this head: Teeny's evolve pull request, `{policy.EVAL_CONTEXT}` passed "
                     "at this head and nothing else is flagged (`BABYSIT_SELF_MERGE`, the `self-merge` rung, L5)")
    if result.get("approved_by"):
        lines.append("approved at this head by " + ", ".join(f"`{who}`" for who in result["approved_by"]))
    findings = [f for f in result.get("findings", []) if f.get("severity") != "note"]
    notes = [f for f in result.get("findings", []) if f.get("severity") == "note"]
    if findings:
        lines += ["", "| severity | rule | where |", "|---|---|---|"]
        for f in findings:
            lines.append(f"| {f['severity']} | `{f['rule']}` | `{f['where']}` |")
    if notes:
        lines += ["", "notes: " + ", ".join(f"`{f['rule']}`" for f in notes)]
    if result.get("injections"):
        lines += ["", f"{result['injections']} prompt-injection pattern(s) found and logged. "
                      "the babysitter does not quote them; an operator reads the pull request itself."]
    lines += ["", "_automated audit by hands/babysit: code reads it, code merges it, by rules only the operator changes._"]
    return "\n".join(lines)


# --- triage -----------------------------------------------------------------------------------


def _switch(name: str, what: str) -> None:
    if not hand.flag(name, False):
        raise hand.Refused(f"{what} is off ({name} in secrets/teeny.env)", rule=f"{name.lower()}_off")


def triage_result(result: Mapping[str, Any], api: PullsApi) -> Json:
    """Labels and the comment for an audit already made."""
    repo, number, sha = str(result["repo"]), int(result["number"]), result.get("head_sha")
    if result.get("verdict") == "closed":
        return {"repo": repo, "number": number, "skipped": "closed"}
    owner, name, _ = policy.watched(repo)
    want = labels_for(result)
    have = [str(label) for label in result.get("labels", [])]
    stale = [label for label in have if label.startswith(LABEL_PREFIX) and label not in want]
    add = [label for label in want if label not in have]
    key = f"{sha}:{result['verdict']}"
    commented = ledger.acted("comment", repo, number, key)
    out: Json = {"repo": repo, "number": number, "verdict": result["verdict"]}
    if hand.dry_run():
        return {**out, "dry_run": True, "would_label": add, "would_unlabel": stale,
                "would_comment": not commented, "body": report(result)}
    for label in stale:
        api.remove_label(owner, name, number, label)
    if add:
        api.add_labels(owner, name, number, add)
    if add or stale:
        ledger.record_action("label", repo, number, sha, added=add, removed=stale)
    out.update(labelled=add, unlabelled=stale)
    if not commented:
        text = report(result)
        held_key = f"{key}:{hashlib.sha256(text.encode()).hexdigest()[:16]}"
        if ledger.acted("comment_held", repo, number, held_key):
            # The guard said no to these words at this head already, and its
            # hold waits for the operator: asking again only adds a hold.
            out["comment_held"] = True
            return out
        try:
            posted = gh_actions.comment({"repo": repo, "number": number, "body": text}, api.gh)
        except hand.Refused as refused:
            if _guard_said_no(refused):
                ledger.record_action("comment_held", repo, number, held_key, reason=refused.reason,
                                     hold_id=refused.detail.get("hold_id"), category=refused.detail.get("category"))
            raise
        ledger.record_action("comment", repo, number, key, url=posted.get("html_url"))
        out["commented"] = posted.get("html_url")
    return out


def _guard_said_no(refused: hand.Refused) -> bool:
    """Whether a refused comment was the guard's verdict on its words (a hold,
    or a refusal such as a link off the list), which the same words at the
    same head would get again. Not when the judge failed to answer: that is
    an outage, and the next run asks again."""
    return "hold_id" in refused.detail and not refused.detail.get("judge_failed")


def triage(body: Any, api: PullsApi | None = None) -> Json:
    body = _body(body, ("repo", "number"))
    _, _, repo = policy.watched(str(body["repo"]))
    _switch("BABYSIT", "triage")
    api = api or PullsApi()
    result = auditing.audit(repo, body["number"], api)
    return {**triage_result(result, api), "audit": result}


# --- merge ------------------------------------------------------------------------------------


def merges_per_day() -> int:
    if policy.self_merge_all_on():
        return hand.number("BABYSIT_MERGES_PER_DAY", ALL_MERGES_PER_DAY, 1, ALL_MAX_PER_DAY)
    return hand.number("BABYSIT_MERGES_PER_DAY", DEFAULT_MERGES_PER_DAY, 1, 10)


def self_merges_per_day() -> int:
    if policy.self_merge_all_on():
        return hand.number("BABYSIT_SELF_MERGES_PER_DAY", ALL_SELF_MERGES_PER_DAY, 1, ALL_MAX_PER_DAY)
    return hand.number("BABYSIT_SELF_MERGES_PER_DAY", DEFAULT_SELF_MERGES_PER_DAY, 1, 10)


def merge(body: Any, api: PullsApi | None = None) -> Json:
    body = _body(body, ("repo", "number", "head_sha"))
    owner, name, repo = policy.watched(str(body["repo"]))
    number, sha = int(body["number"]), body["head_sha"]
    if not isinstance(sha, str) or len(sha) != 40:
        raise hand.HandError('"head_sha" must be the full 40-character head the caller audited')
    _switch("BABYSIT_MERGE", "merging")
    method = (hand.setting("BABYSIT_MERGE_METHOD", "merge") or "merge").lower()
    if method not in MERGE_METHODS:
        method = "merge"
    api = api or PullsApi()
    # The sitter's lock too: no answer of the agent's resolves or reopens a
    # thread between the audit's reads of it and the merge.
    with hand.lock("babysit-merge"), hand.lock("sitter"):
        done = ledger.count_since(("merge", "self_merge"), hand.day_start())
        if done >= merges_per_day():
            raise hand.Refused(f"{done} merges today already (BABYSIT_MERGES_PER_DAY)", rule="daily_cap")
        result = auditing.audit(repo, number, api)
        if result["verdict"] != "ready":
            raise hand.Refused(f"the audit says {result['verdict']}, not ready", rule="not_ready",
                               verdict=result["verdict"], findings=result["findings"])
        if result["head_sha"] != sha:
            raise hand.Refused("the head moved since the caller's audit", rule="head_moved")
        default = (api.gh.repo(owner, name) or {}).get("default_branch")
        if not default or result.get("base") != default:
            raise hand.Refused("the babysitter merges into the default branch only", rule="base")
        self_merge = bool(result.get("self_merge"))
        if self_merge:
            selfs = ledger.count_since("self_merge", hand.day_start())
            if selfs >= self_merges_per_day():
                raise hand.Refused(f"{selfs} self-merges today already (BABYSIT_SELF_MERGES_PER_DAY)",
                                   rule="self_merge_cap")
        if hand.dry_run():
            return {"dry_run": True, "would_merge": repo, "number": number, "head_sha": sha, "method": method,
                    "approved_by": result["approved_by"], "self_merge": self_merge, "would_deploy": self_merge}
        merged = api.merge(owner, name, number, sha, method)
        if merged.get("merged"):
            ledger.record_action("self_merge" if self_merge else "merge", repo, number, sha,
                                 merge_sha=merged.get("sha"), method=method, approved_by=result["approved_by"],
                                 eval=result.get("eval"), audit_id=result.get("audit_id"))
            if self_merge and merged.get("sha"):
                deploy.request(repo, number, str(merged["sha"]))
        return {"repo": repo, "number": number, "merged": bool(merged.get("merged")), "merge_sha": merged.get("sha"),
                "approved_by": result["approved_by"], "self_merge": self_merge}


# --- the sweep (the job) -------------------------------------------------------------------------


def sweep(max_results: int = 20, api: PullsApi | None = None) -> Json:
    """Every open pull request on the watched repositories: audited always,
    triaged when BABYSIT=1, merged when BABYSIT_MERGE=1 and it is ready. One
    pull request's error does not stop the rest. Then the pending deploy of
    a self-merge, last of all: its restart ends this process's container,
    and every row is written by then."""
    api = api or PullsApi()
    # The last deploy judged first (BABYSIT_SELF_MERGE_ALL; rollback.py), so a
    # bad one holds this run's merges of what it changed.
    try:
        judged = rollback.check(api)
    except (hand.Refused, hand.HandError) as exc:
        judged = {"error": str(exc)}
    def agent(step: Any) -> Any:
        try:
            return step()
        except Exception as exc:  # noqa: BLE001 - nothing of the agent's may stop the sweep
            return {"error": f"{type(exc).__name__}: {exc}"[:300]}

    # What the agent left is carried out before the audits, so a merge it
    # decided is this sweep's.
    collected = agent(lambda: sitter.collect(api))
    listed = auditing.queue(None, max_results, api)
    triaged, merged, errors, evals_held = [], [], [], []
    for result in listed["pulls"]:
        if "verdict" not in result:
            errors.append(result)
            continue
        try:
            if policy.eval_affected_on():
                held = hold_regressed(result, api)
                if held is not None:
                    evals_held.append(held)
            if hand.flag("BABYSIT", False):
                triaged.append(triage_result(result, api))
            if hand.flag("BABYSIT_MERGE", False) and result["verdict"] == "ready":
                merged.append(merge({"repo": result["repo"], "number": result["number"],
                                     "head_sha": result["head_sha"]}, api))
        except hand.Refused as refused:
            # A pull request gone by the merge's own audit is skipped like any 404.
            errors.append(auditing.skip(result["repo"], result["number"], refused, api)
                          or {"repo": result["repo"], "number": result["number"], "refused": refused.reason,
                              **{k: v for k, v in refused.detail.items() if k in ("rule", "verdict")}})
        except hand.HandError as exc:
            errors.append(auditing.skip(result["repo"], result["number"], exc, api)
                          or {"repo": result["repo"], "number": result["number"], "error": str(exc)})
    out: Json = {"counts": listed["counts"], "audited": len(listed["pulls"]), "triaged": triaged, "merged": merged,
                 "errors": errors}
    if evals_held:
        out["eval_held"] = evals_held
    if judged is not None:
        out["rollback"] = judged
    laid = agent(lambda: sitter.queue(listed["pulls"], api))
    if collected is not None or laid is not None:
        out["sitter"] = {"collected": collected, "queued": laid}
    # What became of each ask whose pull request ended, told to whoever asked
    # (teeny_hands.requests); before the deploy, whose restart ends this run.
    settled = agent(lambda: asks.settle(api))
    if settled is not None:
        out["asks"] = settled
    # A pull request a person merged or closed, recorded for the mind's wake
    # digest (ended.py); the babysitter's own merges are already rows.
    gone = agent(lambda: ended.record(api, listed["pulls"]))
    if gone is not None:
        out["ended"] = gone
    # A merge the babysitter did not make (a person's, an agent's, a
    # contributor's) queued like its own (BABYSIT_DEPLOY_ALL), then run.
    followed = agent(lambda: deploy.follow(api))
    if followed is not None:
        out["follow"] = followed
    try:
        out["deploy"] = deploy.run()
    except hand.HandError as exc:
        out["deploy"] = {"error": str(exc)}
    try:
        behind = deploy.lag(followed.get("held") if isinstance(followed, dict) else None)
    except (hand.HandError, OSError, ValueError) as exc:
        behind = {"error": str(exc)}
    if behind:
        out["lag"] = behind
    return out
