"""A targeted eval before a self-merge (BABYSIT_EVAL_AFFECTED, default off).

bin/evolve measured each of its learnings before it opened the pull request
(bin/lib/evolve.py, "evaluate: targeted non-regression"): `bin/eval affected`
named the tasks the change reaches, held-out ones included, and a lab drafted
and judged only those against main. With the generation loop off (EVOLVE=0)
nothing measures a change any more, so this brings the same question to the
babysitter, for a self-merge candidate on the required checks (audit.py,
gate "checks") whose diff touches brain/: did anything it reaches get worse?

  reach     `affected`: the tasks the pull request's files reach, by the rule
            `bin/eval affected` uses (bin/lib/evals.py affected_tasks, loaded
            from this checkout, the measuring one), over evals/tasks/ and the
            held-out tasks (EVAL_HELDOUT_DIR, else secrets/heldout/). From
            the pull request's file list, so no checkout of its head is made
  none      no task reaches it: `eval_unmeasurable`, a note. It merges as
            before (live outcomes and the rollback watch are its test)
  some      the verdict for this exact head, state/babysit-eval/<head>.json,
            {"verdict": pass | regressed | inconclusive | unmeasurable}, as
            `bin/eval compare --mode nonregression` answers it:
              pass, unmeasurable  `eval_passed`, a note
              regressed           `eval_regressed`, a fail: the audit is
                                  `failing`, nothing merges it, and the pull
                                  request is labelled babysit:eval-regressed
              inconclusive        `eval_inconclusive`, the operator's
              none yet            `eval_unmeasured`, the operator's

What is not wired yet, and why the last line is the operator's rather than a
wait: nothing in the babysitter boots a lab. Measuring a candidate is
bin/evolve's TargetedEvaluator (a lab spine over the candidate's worktree and
one over main, the baseline cache, the judge, the confirm passes): hours of
turns, under the eval lock, which a 10-minute sweep cannot hold, and it lives
in bin/lib/evolve.py, which a person changes. Until a detached runner writes
the verdict file (`write_verdict` is its seam), a change that reaches a task
waits for the operator's approval of its head, with the tasks counted in the
finding, so the switch never merges a prompt change nobody measured.

Every finding is the babysitter's own words: counts, never a held-out task's
id (the audit's report is posted on the pull request, and those ids are kept
out of the public repository). The findings land in the audit's ledger row
(babysit_audits), and `result["eval_affected"]` carries the rest.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

from .. import hand
from . import policy

Json = dict[str, Any]

LABEL = "babysit:eval-regressed"
FOLDER = "babysit-eval"
VERDICTS = ("pass", "regressed", "inconclusive", "unmeasurable")
#: What a change must touch to be measured: the brain (prompts, playbooks).
REACHES = ("brain/**",)
_SHA = re.compile(r"[0-9a-f]{40}")


@lru_cache(maxsize=None)
def _evals():
    """bin/lib/evals.py, bin/eval's own logic, from the measuring checkout."""
    path = policy.CHECKOUT / "bin" / "lib" / "evals.py"
    spec = importlib.util.spec_from_file_location("teeny_babysit_evals", path)
    if spec is None or spec.loader is None:
        raise hand.HandError("bin/lib/evals.py is missing")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def heldout_dir() -> Path:
    """Where bin/eval finds the held-out tasks (EVAL_HELDOUT_DIR, else
    secrets/heldout/)."""
    raw = os.environ.get("EVAL_HELDOUT_DIR") or hand.setting("EVAL_HELDOUT_DIR")
    return Path(raw) if raw else hand.secrets_dir() / "heldout"


def touches(paths: Iterable[str]) -> bool:
    return any(policy._match(p, pattern) for p in paths for pattern in REACHES)


def affected(paths: list[str]) -> Json:
    """{tasks, all, heldout}: the tasks PATHS reach, held-out ones included,
    as `bin/eval affected` names them."""
    evals = _evals()
    every = evals.all_tasks(policy.CHECKOUT / "evals", heldout_dir())
    got = evals.affected_tasks(paths, every)
    held = {t["id"] for t in every if t.get("heldout")}
    tasks = sorted({str(t) for t in got.get("tasks") or []})
    return {"tasks": tasks, "all": bool(got.get("all")), "heldout": sorted(set(tasks) & held)}


def _path(head: str) -> Path:
    return hand.state_dir() / FOLDER / f"{head}.json"


def verdict(head: str) -> Json | None:
    """The measured verdict for HEAD, or None when nothing measured it."""
    if not _SHA.fullmatch(head or ""):
        return None
    try:
        got = json.loads(_path(head).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return got if isinstance(got, dict) and got.get("verdict") in VERDICTS else None


def write_verdict(head: str, value: Json) -> None:
    """The seam a measuring run writes through: VALUE carries `verdict` (one
    of VERDICTS, from `bin/eval compare --mode nonregression`'s report)."""
    if not _SHA.fullmatch(head or "") or value.get("verdict") not in VERDICTS:
        raise hand.HandError("a verdict needs a full head sha and one of " + ", ".join(VERDICTS))
    path = _path(head)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def judge(head: str, paths: list[str]) -> Json | None:
    """{verdict, findings: [(rule, severity, where, detail)], ...} for a
    self-merge candidate at HEAD changing PATHS; None when the gate is off
    or the change touches nothing it measures."""
    if not policy.eval_affected_on() or not touches(paths):
        return None
    try:
        plan = affected(paths)
    except Exception as exc:  # noqa: BLE001 - an eval that cannot be planned never passes
        return {"verdict": "error", "findings": [("eval_affected_failed", "operator", "eval",
                                                  f"the affected tasks could not be named: {type(exc).__name__}")]}
    count = len(plan["tasks"])
    out: Json = {"tasks": count, "heldout": len(plan["heldout"]), "all": plan["all"]}
    if not count:
        return {**out, "verdict": "unmeasurable",
                "findings": [("eval_unmeasurable", "note", "eval", "no eval task reaches this change")]}
    reach = f"{count} task(s) reach it, {len(plan['heldout'])} held out"
    got = verdict(head)
    if got is None:
        return {**out, "verdict": "unmeasured", "findings": [(
            "eval_unmeasured", "operator", "eval",
            f"{reach}; nothing has measured this head (no lab runs for the babysitter yet)")]}
    measured = str(got["verdict"])
    out["verdict"] = measured
    if measured in ("pass", "unmeasurable"):
        out["findings"] = [("eval_passed", "note", "eval", f"{reach}; the targeted eval says {measured}")]
    elif measured == "regressed":
        out["findings"] = [("eval_regressed", "fail", "eval", f"{reach}; the targeted eval says regressed")]
    else:
        out["findings"] = [("eval_inconclusive", "operator", "eval", f"{reach}; the targeted eval is inconclusive")]
    return out


def regressed(result: Json) -> bool:
    return any(f.get("rule") == "eval_regressed" for f in result.get("findings") or [])
