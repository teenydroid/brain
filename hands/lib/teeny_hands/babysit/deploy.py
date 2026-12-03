"""Deploy on merge: the live checkout (TEENY_ROOT, the one bin/spine runs)
is brought to main after every merge. Queued in state/deploy-pending.json
and run by the sweep, last, every 10 minutes until it is done. Off with
BABYSIT_SELF_MERGE.

Two ways a deploy is queued, one way it runs:

  - the babysitter's own self-merge (actions.merge) queues its merge commit
  - `follow` (BABYSIT_DEPLOY_ALL, default on with BABYSIT_SELF_MERGE): when
    origin/main is ahead of the live checkout because of a merge the
    babysitter did not make (a person's, an agent's, a contributor's), main
    is queued the same way, `via` main. Only a commit a merged pull request
    made, whose required checks (policy.REQUIRED_CHECKS; `frozen` may be
    skipped, it runs on Teeny's own only) were green at that pull request's
    head: check.yml runs on pull requests, so main's own commits carry none.
    Anything else (red, missing, running, a direct push, an unreadable
    answer) is held, one `deploy_held` row per main commit, and asked again
    every sweep. Before 2026-12-03 these merges only raised `deploy_behind`,
    and the box fell 55 commits behind until an operator deployed by hand

The steps, in bin/lib/live_checkout.py's order (the order the evolve loop's
restart took before it stopped merging):

  1 wait     while a generation, evolve-watch, an eval or the mind's beat
             holds its run lock (state/locks/{evolve,evolve-watch,eval,tick}.lock):
             a restart would end the container it runs in, or cut a beat
             short (the hand deploy of 2026-12-03 did). The beat's lock is
             then held through the deploy, so a beat that starts after the
             question finds it held and skips rather than being cut off.
             Also while state/spine-fallback.json is there (the spine is on
             last-good, and deploying would check main out under it again).
             Nothing moves; the next sweep tries again
  2 prepare  tracked edits, a fetch that fails, or a history that cannot
             fast-forward refuse, and say why; the pending deploy stays for
             the operator to clear the way (nothing is reset or forced)
  3 gap      at most one deploy that restarts the spine per
             BABYSIT_DEPLOY_MIN_GAP_MINUTES (default 60); a sooner one waits,
             pending, for a later sweep. One that restarts nothing is not held
  4 last-good  the outgoing commit (state/last-good), when a restart follows,
             so a boot that fails on the merge falls back (bin/spine). With
             BABYSIT_SELF_MERGE_ALL, or for a deploy `follow` queued, on
             every deploy, not only one that restarts
  5 fast-forward  `git merge --ff-only` to the merge
  6 submodules  `git submodule update --init --recursive` for a gitlink the
             merge moved
  7 seed-cron  `bin/seed-cron` when brain/cron.toml or evals/cron.pinned.toml
             changed and no restart follows (bin/spine reseeds at boot)
  8 restart  TERM to bin/spine (state/spine.pid) when the merge touched
             something read at boot (`plan`); compose starts it again and
             the doctor gates the boot

Falling behind is noticed too (`lag`, run by every sweep after the deploy):
when origin/main has commits the live checkout does not, and has had them
for BABYSIT_LAG_GRACE_MINUTES (default 30), one `deploy_behind` row is
written for that main commit, with why it is still behind (held, waiting,
refused, or nothing queued), and the sweep's output and stderr say so. It
only looks (a fetch and two git reads); nothing is deployed by it.

Under DRY_RUN nothing moves and nothing is queued by `follow`: the plan is
recorded and a deploy stays pending. Every step that happens is a
`babysit_actions` row (`deploy_*`), with commits, counts and rule names,
never a path or a word from the pull request; a wait or a refusal is
recorded once per reason, not every sweep.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

from .. import hand
from . import ledger, policy

Json = dict[str, Any]

PENDING = "deploy-pending.json"
#: The runs a restart must never cut off: a generation (bin/evolve run),
#: evolve-watch, and the targeted eval of an evolve PR (or of a self-merge
#: candidate, evalgate.py).
BUSY_LOCKS = ("evolve", "evolve-watch", "eval")
#: And the beat of Teeny's mind (bin/tick --detach; bin/lib/tick.py holds
#: state/locks/tick.lock for the beat): a restart mid-beat cuts off a model
#: turn and the hands it runs. Waited on like the rest, then held through the
#: deploy (`run`) so no beat starts between the question and the TERM.
BEAT = "tick"
#: bin/spine's record of a last-good boot (bin/lib/last_good.py fallback),
#: there until the operator clears it.
FALLBACK = "spine-fallback.json"
DEFAULT_MIN_GAP_MINUTES = 60
LAG = "deploy-lag.json"
DEFAULT_LAG_GRACE_MINUTES = 30
SEED_TIMEOUT = 120

#: Read once, at boot, by bin/spine or the core it starts: a change restarts.
#: bin/lib/prompts.py builds the speaking agents' prompts from the first six
#: and brain/agents/; the core loads its agents and skills at boot;
#: bin/lib/inbound_config.py writes the mentions and mail playbooks into the
#: core's config (`boot_playbooks`); bin/lib/core_config.py reads deploy/
#: and hands/lib/teeny_hands/websites.py; bin/ and spine/ are the spine itself.
BOOT = (
    "brain/SOUL.md", "brain/CONTEXT.md", "brain/DRIVE.md", "brain/CHARTER.md",
    "brain/narrative/ARCS.md",
    "brain/agents/**", "brain/skills/**",
    "hands/lib/teeny_hands/websites.py",
    "bin/**", "deploy/**", "spine/**", "vendor/**", ".gitmodules",
)
#: Read fresh by every run that uses them: bin/act reads its playbook each
#: run (bin/lib/playbook.py), every hand is a process of its own, bin/eval
#: and bin/seed-cron read evals/ when they run. Anything in neither list
#: restarts, so a path nobody thought about is never left half-deployed.
PER_RUN = ("brain/playbooks/**", "brain/narrative/chronicle/**", "brain/cron.toml", "hands/**", "evals/**",
           "docs/**", "README.md")
#: What bin/seed-cron makes the core's cron match.
RESEED = ("brain/cron.toml", "evals/cron.pinned.toml")


def _lib(name: str):
    """A module from this checkout's bin/lib (the code, not TEENY_ROOT)."""
    path = policy.CHECKOUT / "bin" / "lib" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"teeny_babysit_{name}", path)
    if spec is None or spec.loader is None:
        raise hand.HandError(f"bin/lib/{name}.py is missing")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=None)
def _live():
    return _lib("live_checkout")


@lru_cache(maxsize=None)
def _last_good():
    return _lib("last_good")


@lru_cache(maxsize=None)
def boot_playbooks() -> tuple[str, ...]:
    """The playbooks bin/lib/inbound_config.py writes into the core's
    config at boot, from its own table so the two never disagree."""
    return tuple(f"brain/playbooks/{source[2]}.md" for source in _lib("inbound_config").SOURCES)


def plan(paths: list[str]) -> Json:
    """What a change to PATHS needs: a reseed, a restart, and which of
    BOOT's rules (or `unlisted`) make the restart."""
    because: set[str] = set()
    for path in paths:
        hit = next((p for p in (*boot_playbooks(), *BOOT) if policy._match(path, p)), None)
        if hit is None and not any(policy._match(path, p) for p in PER_RUN):
            hit = "unlisted"
        if hit is not None:
            because.add(hit)
    reseed = any(policy._match(path, p) for path in paths for p in RESEED)
    return {"restart": bool(because), "because": sorted(because), "reseed": reseed}


# --- the pending deploy ----------------------------------------------------------------------


def _path() -> Path:
    return hand.state_dir() / PENDING


def _read() -> Json | None:
    try:
        value = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) and isinstance(value.get("sha"), str) else None


def _write(value: Json) -> None:
    path = _path()
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _clear() -> None:
    try:
        _path().unlink()
    except FileNotFoundError:
        pass


def request(repo: str, number: int, sha: str, numbers: list[int] | None = None, via: str | None = None) -> Json:
    """Queue a deploy of SHA, the merge of NUMBER (and of NUMBERS, the other
    pull requests it brings). A newer merge replaces an older one still
    pending: fast-forwarding to it brings both. VIA is MAIN for a merge
    `follow` found on main rather than one the babysitter made."""
    old = _read() or {}
    value = {"repo": repo, "number": number, "sha": sha, "since": old.get("since", hand.now()),
             "numbers": sorted({*old.get("numbers", []), *(numbers or []), number} - {0})}
    via = via or old.get("via")
    if via:
        value["via"] = via
    _write(value)
    return value


def _once(pending: Json, verb: str, reason: str, **detail: Any) -> None:
    """A wait or refusal row, only when the reason is new for this deploy.
    The pending file says why it is still pending (`waiting`, `refused`)."""
    if pending.get("last") == [verb, reason]:
        return
    pending["last"] = [verb, reason]
    for key in ("waiting", "refused", "dry_run"):
        pending.pop(key, None)
    pending[{"deploy_wait": "waiting", "deploy_refused": "refused"}.get(verb, "dry_run")] = reason
    _write(pending)
    ledger.record_action(verb, pending["repo"], int(pending["number"]), pending["sha"], reason=reason, **detail)


# --- every merge (BABYSIT_DEPLOY_ALL) ----------------------------------------------------------


def follow(api: Any = None) -> Json | None:
    """Queue origin/main when it is ahead of the live checkout and the
    babysitter did not queue it: a person's, an agent's or a contributor's
    merge. Only a commit a merged pull request made, whose required checks
    were green at that pull request's head (`green`); anything else is held,
    one `deploy_held` row per main commit, and `lag` raises the alarm if it
    stays that way. Queues nothing under DRY_RUN; None when there is
    nothing to do."""
    if not policy.deploy_all_on():
        return None
    repo = next((r for r in policy.repos() if policy.is_brain(r)), None)
    if repo is None:
        return None
    live, checkout = _live(), hand.root()
    if not hand.dry_run() and live.git(checkout, "fetch", "-q", "origin", "main").returncode != 0:
        return None  # main is not known now; the next sweep asks again
    main = live.git(checkout, "rev-parse", "-q", "--verify", "origin/main^{commit}").stdout.strip()
    head = live.git(checkout, "rev-parse", "HEAD").stdout.strip()
    if not main or not head or live.git(checkout, "merge-base", "--is-ancestor", main, head).returncode == 0:
        return None
    pending = _read()
    if pending is not None and pending["sha"] == main:
        return None
    out: Json = {"main": main}
    if api is None:
        from .api import PullsApi
        api = PullsApi()
    number, why = green(api, repo, main)
    if why is not None:
        if not ledger.acted("deploy_held", repo, number or 0, main):
            ledger.record_action("deploy_held", repo, number or 0, main, reason=why)
        return {**out, "held": why, "number": number}
    numbers = merged_numbers(checkout, head, main)
    if hand.dry_run():
        return {**out, "dry_run": True, "would_queue": number, "numbers": numbers}
    value = request(repo, int(number or 0), main, numbers=numbers, via=MAIN)
    ledger.record_action("deploy_queued", repo, int(number or 0), main, live=head, numbers=value["numbers"])
    return {**out, "queued": number, "numbers": value["numbers"]}


def green(api: Any, repo: str, sha: str) -> tuple[int | None, str | None]:
    """(the pull request that made SHA, None) when every required check was
    green at its head, else (it or None, why not). check.yml runs on pull
    requests only, so a commit on main carries no checks of its own: what
    put it there is the pull request whose merge commit it is. A commit no
    merged pull request made (a direct push) is never green. `frozen` runs
    on Teeny's own pull requests only, so it may be skipped; every other
    check in policy.REQUIRED_CHECKS must have passed."""
    owner, name = repo.split("/", 1)
    try:
        pulls = api.commit_pulls(owner, name, sha)
    except Exception as exc:  # noqa: BLE001 - an unreadable answer holds the deploy, never runs it
        return None, f"the pull request of {sha[:12]} could not be read: {type(exc).__name__}"
    made = [p for p in pulls if p.get("merge_commit_sha") == sha and p.get("merged_at")]
    if not made:
        return None, "no merged pull request made this commit"
    pr = made[0]
    number = int(pr["number"]) if isinstance(pr.get("number"), int) else None
    head = pr.get("head_sha")
    if not isinstance(head, str) or not head:
        return number, "its pull request names no head"
    try:
        runs = api.check_runs(owner, name, head)
    except Exception as exc:  # noqa: BLE001
        return number, f"the checks could not be read: {type(exc).__name__}"
    missing, running, red = [], [], []
    for check in policy.REQUIRED_CHECKS:
        found = [r for r in runs if r.get("name") == check]
        allowed = ("success", "skipped") if check in SKIPPABLE else ("success",)
        if not found:
            missing.append(check)
        elif any(r.get("status") != "completed" for r in found):
            running.append(check)
        elif any(r.get("conclusion") not in allowed for r in found):
            red.append(check)
    for words, names in (("not green", red), ("still running", running), ("missing", missing)):
        if names:
            return number, f"required checks {words}: {', '.join(names)}"
    return number, None


#: Required checks that may be skipped on a pull request: `frozen` runs only
#: on Teeny's own (check.yml), so a person's or a contributor's skips it.
SKIPPABLE = ("frozen",)
#: A pending deploy `follow` queued from main (not the babysitter's merge).
MAIN = "main"
_MERGE_SUBJECT = re.compile(r"Merge pull request #([0-9]+) ")


def merged_numbers(checkout: Path, old: str, new: str) -> list[int]:
    """The pull requests merged between OLD and NEW, from main's own merge
    commits (GitHub's "Merge pull request #N from ..."): what the deploy
    brings, for rollback.py's paths."""
    got = _live().git(checkout, "log", "--first-parent", "--format=%s", f"{old}..{new}")
    return sorted({int(m.group(1)) for line in got.stdout.splitlines() if (m := _MERGE_SUBJECT.match(line))})


# --- the deploy -----------------------------------------------------------------------------


def run() -> Json | None:
    """The pending deploy, as far as it can go now; None with none pending."""
    pending = _read()
    if pending is None:
        return None
    sha, repo, number = pending["sha"], pending["repo"], int(pending["number"])
    out: Json = {"sha": sha, "number": number}
    if not policy.self_merge_on():
        return {**out, "skipped": "BABYSIT_SELF_MERGE is off; the deploy waits"}
    live, state, checkout = _live(), hand.state_dir(), hand.root()
    if not policy.is_brain(repo):
        _clear()
        return {**out, "skipped": "only tiny-terminal/brain is the live checkout"}

    if hand.dry_run():
        have = live.git(checkout, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0
        steps = plan(_changed(checkout, "HEAD", sha)) if have else None
        _once(pending, "deploy_dry_run", "dry_run", plan=steps)
        return {**out, "dry_run": True, "would_fetch": not have, "plan": steps}

    busy = [name for name in (*BUSY_LOCKS, BEAT) if live.lock_held(state, name)]
    if busy:
        _once(pending, "deploy_wait", "busy:" + ",".join(busy))
        return {**out, "waiting": busy}
    if (state / FALLBACK).exists():
        # The spine is on last-good because main did not boot. Going on would
        # put main back under it (prepare checks main out again) and record
        # that as last-good; the operator clears the file once main is good.
        _once(pending, "deploy_wait", "fallback")
        return {**out, "waiting": ["fallback"]}
    # The beat's lock, held from here through the restart: a beat that
    # starts now finds it held and skips (bin/lib/tick.py), so the TERM
    # never lands in the middle of one. The restart ends this process, and
    # the lock with it.
    with live.hold(state, BEAT) as ours:
        if not ours:
            _once(pending, "deploy_wait", "busy:" + BEAT)
            return {**out, "waiting": [BEAT]}
        return _deploy(pending, out)


def _deploy(pending: Json, out: Json) -> Json:
    """The deploy itself, with nothing running that a restart would cut off."""
    sha, repo, number = pending["sha"], pending["repo"], int(pending["number"])
    live, state, checkout = _live(), hand.state_dir(), hand.root()
    every = policy.self_merge_all_on() or pending.get("via") == MAIN
    if live.git(checkout, "merge-base", "--is-ancestor", sha, "HEAD").returncode == 0:
        _clear()
        return {**out, "deployed": sha, "already": True}
    head, error = live.prepare(checkout, sha)
    if error:
        _once(pending, "deploy_refused", error)
        return {**out, "refused": error}

    paths = _changed(checkout, head, sha)
    steps = plan(paths)
    if steps["restart"] and _restarted_within(min_gap_minutes()):
        _once(pending, "deploy_wait", "gap")
        return {**out, "waiting": ["gap"]}
    if steps["restart"] or every:
        # The outgoing commit, which is running now. With every self-change
        # merging itself, or for a merge the babysitter did not make
        # (`follow`), recorded on every deploy, not only one that
        # restarts: a boot for any reason (a crash, compose, the next
        # restart's) that fails on a merge which restarted nothing falls back
        # to the commit just before it, not to whatever the last restart left.
        _last_good().record(checkout, state, head, f"pr-{number}")
    error = live.fast_forward(checkout, sha)
    if error:
        _once(pending, "deploy_refused", error)
        return {**out, "refused": error}
    ledger.record_action("deploy_ff", repo, number, sha, **{"from": head, "files": len(paths),
                                                           "numbers": pending.get("numbers", [number])})
    out.update(deployed=sha, restart=steps["restart"], because=steps["because"], reseed=False)

    modules = _gitlinks(checkout, head, sha)
    if modules:
        done = live.git(checkout, "submodule", "update", "--init", "--recursive")
        ledger.record_action("deploy_submodules", repo, number, sha, ok=done.returncode == 0, count=len(modules))
        if done.returncode != 0:
            # The checkout is at the merge with stale submodules: the boot
            # would run the old code, so no restart until a person looks.
            _once(pending, "deploy_refused", "git submodule update failed")
            return {**out, "refused": "git submodule update failed"}

    if steps["reseed"] and not steps["restart"]:
        ok, detail = _seed_cron(checkout)
        ledger.record_action("deploy_seed_cron", repo, number, sha, ok=ok, detail=detail)
        out["reseed"] = True
        if not ok:
            out["reseed_error"] = detail

    _clear()
    if steps["restart"]:
        # Recorded before the TERM: the restart ends this process's container.
        ledger.record_action("deploy_restart", repo, number, sha, because=steps["because"])
        error = live.term_spine(state)
        if error:
            ledger.record_action("deploy_restart_failed", repo, number, sha, reason=error)
            out["restart_error"] = error
    return out


def lag(held: str | None = None) -> Json | None:
    """Whether the live checkout has fallen behind origin/main for longer
    than the grace. None when it is level or still inside the grace; else
    {"behind": n, "main": sha, "why": ...}. A row is written once per main
    commit. Never deploys. HELD is why `follow` did not queue main this
    sweep; with none, why the pending deploy is still pending."""
    if not policy.self_merge_on():
        return None
    live, checkout, state = _live(), hand.root(), hand.state_dir()
    marker = state / LAG
    if not hand.dry_run() and live.git(checkout, "fetch", "-q", "origin", "main").returncode != 0:
        return None  # main is not known now; say nothing and keep the marker
    main = live.git(checkout, "rev-parse", "-q", "--verify", "origin/main^{commit}").stdout.strip()
    head = live.git(checkout, "rev-parse", "HEAD").stdout.strip()
    if not main or not head or main == head or \
            live.git(checkout, "merge-base", "--is-ancestor", main, head).returncode == 0:
        marker.unlink(missing_ok=True)
        return None
    behind = live.git(checkout, "rev-list", "--count", f"{head}..{main}").stdout.strip()
    ff = live.git(checkout, "merge-base", "--is-ancestor", head, main).returncode == 0
    try:
        seen = json.loads(marker.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        seen = {}
    if not isinstance(seen, dict):
        seen = {}
    if seen.get("main") != main:
        # The clock runs on only while the commit it started on is still missing.
        old = str(seen.get("main", ""))
        kept = bool(old) and live.git(checkout, "merge-base", "--is-ancestor", old, head).returncode != 0
        seen = {"main": main, "since": seen["since"] if kept else hand.now()}
    waited = hand.now() - float(seen["since"])
    if waited < hand.number("BABYSIT_LAG_GRACE_MINUTES", DEFAULT_LAG_GRACE_MINUTES, 1, 24 * 60) * 60:
        _put(marker, seen)
        return None
    out: Json = {"main": main, "live": head, "behind": int(behind or 0), "diverged": not ff,
                 "minutes": int(waited // 60), "why": _why(held)}
    if not ledger.acted("deploy_behind", "tiny-terminal/brain", 0, main):
        ledger.record_action("deploy_behind", "tiny-terminal/brain", 0, main, live=head, behind=out["behind"],
                             diverged=not ff, minutes=out["minutes"], why=out["why"])
        print(f"hands/babysit: the live checkout ({head[:12]}) is {out['behind']} commit(s) behind origin/main "
              f"({main[:12]}) for {out['minutes']} min ({out['why']}); clear the way, or deploy it by hand "
              "while no tick, evolve or eval lock is held", file=sys.stderr)
    _put(marker, seen)
    return out


def _why(held: str | None) -> str:
    """Why the live checkout is still behind, in the babysitter's words."""
    if held:
        return f"held: {held}"
    pending = _read()
    if pending is None:
        return "nothing is queued" + ("" if policy.deploy_all_on() else " (BABYSIT_DEPLOY_ALL is off)")
    for key in ("refused", "waiting", "dry_run"):
        if pending.get(key):
            return f"{key}: {pending[key]}"
    return "queued"


def _put(path: Path, value: Json) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def min_gap_minutes() -> int:
    return hand.number("BABYSIT_DEPLOY_MIN_GAP_MINUTES", DEFAULT_MIN_GAP_MINUTES, 1, 24 * 60)


def _restarted_within(minutes: int) -> bool:
    return ledger.count_since("deploy_restart", hand.now() - minutes * 60) > 0


def _changed(checkout: Path, old: str, new: str) -> list[str]:
    got = _live().git(checkout, "diff", "--name-only", "--no-renames", old, new)
    return [line for line in got.stdout.splitlines() if line]


def _gitlinks(checkout: Path, old: str, new: str) -> list[str]:
    """The submodules the merge moved (mode 160000 on either side)."""
    got = _live().git(checkout, "diff", "--raw", "--no-renames", old, new)
    out = []
    for line in got.stdout.splitlines():
        meta, _, path = line.partition("\t")
        modes = meta.split()[:2]
        if any(m.lstrip(":") == "160000" for m in modes):
            out.append(path)
    return out


def _seed_cron(checkout: Path) -> tuple[bool, str]:
    try:
        done = subprocess.run([str(checkout / "bin" / "seed-cron")], cwd=checkout, capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=SEED_TIMEOUT,
                              env={**os.environ, "TEENY_ROOT": str(checkout)})
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, type(exc).__name__
    return done.returncode == 0, f"exit {done.returncode}"
