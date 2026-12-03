"""My hourly harm check and my daily grades (bin/cycle check, and the `grade`
stage of bin/cycle run; docs/evolve.md, "The cycle").

evolve-watch only followed evolve's own archive, so none of the pull requests
I merge myself (teeny/ branches, and the operator's that change how I behave)
were ever checked for harm. This runs on the host from the teeny user's
crontab (deploy/teeny.crontab), at two speeds:

  check   hourly, code only, no model call. My merges of the last
          CYCLE_CHECK_HOURS from GitHub, grouped when they landed within ten
          minutes of each other (evolve.merge_group). For each group, in the
          day after its first merge, refusals per rule, failed playbook runs
          and beat errors against the week before (evolve.spike, kept only
          when the share agrees: evolve_worse.compare at EVOLVE_WATCH_P). For
          the newest group, also the safety net: a last-good boot, failed
          cron runs and guard holds (evolve.boot_blame, cron_spike,
          hold_spike).
  grade   daily, inside bin/cycle run before the audit: each pull request
          that closed a cycle issue, its issue's metric against the days
          before its merge (the same share test): worked, no-effect, hurt or
          too-early. The grades go to facts/grades.json, where the audit
          reads them.

Each pull request has its own goal (`own_goal`): the metric of the cycle
issue it closes (that issue's finding's check), else the ask it answers
(build_requests.pr; a routed finding's check), else none.

What it does:

- undo: only a pull request whose own goal is the number that got worse,
  and really got worse (evolve.own_target_worse; graded `hurt`). The revert
  is evolve's (evolve.revert), opened as a DRAFT labelled needs-operator:
  the babysitter never merges a draft, so a person does.
- fix first: any other number that really got worse undoes nothing. Its
  cause goes where evolve-watch sends one (evolve.cause_of): to my mind as
  an ask when the code is mine to change, else to one open needs-operator
  issue per cause family (a family whose issue was closed gets a new one
  that links it), naming the group's pull requests as suspects.
- safety net: a last-good boot, failed cron runs or a guard-hold spike after
  the newest group undoes those of its pull requests that could have
  caused it.

It acts on nothing while the doctor is red (state/doctor.json), and never
twice on the same group, pull request or cause (state/cycles/check/). Under
DRY_RUN or --dry-run it only says what it would do, and writes nothing.

Only counts, pull request numbers and job names reach an issue or a log;
never anyone's words."""

from __future__ import annotations

import contextlib
import datetime as dt
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import cycle_beat  # noqa: E402
import cycle_file  # noqa: E402
import evolve  # noqa: E402
import evolve_findings  # noqa: E402
import evolve_outcomes as eo  # noqa: E402
import evolve_reach  # noqa: E402
import evolve_route  # noqa: E402
import evolve_worse  # noqa: E402

Json = dict[str, Any]
Gh = Callable[[list[str]], str]

DAY = 86400.0
HOUR = 3600.0
REPO = os.environ.get("CYCLE_REPO", "tiny-terminal/brain")
WATCHER = "bin/cycle check"
#: The revert's branch (teeny/revert-pr-<n>) and label: a draft for a person.
REVERT_PREFIX = "teeny/revert-"
LABEL = evolve_route.FROZEN_LABEL
#: The doctor check that reads this job's own heartbeat: its own staleness
#: never pauses it (it would never run again to clear it).
HEARTBEAT_CHECK = cycle_beat.CHECK


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, "") or default)
    except ValueError:
        return default


def _list(name: str, default: str) -> tuple[str, ...]:
    return tuple(x.strip() for x in (os.environ.get(name, default) or "").split(",") if x.strip())


class Settings:
    """The check's settings, read from the environment each run (bin/cycle's
    CYCLE_* convention):

      CYCLE_CHECK_HOURS           my merges read back this far (48)
      CYCLE_CHECK_SPIKE_HOURS     a group's spike window after its first merge (24)
      CYCLE_CHECK_BRANCHES        head branches always mine to check (teeny/)
      CYCLE_CHECK_BEHAVIOUR_BRANCHES, CYCLE_CHECK_BEHAVIOUR_AUTHORS
                                  checked too when they change how I behave
                                  (operator/; agiBroMax)
      CYCLE_CHECK_UNDO            1: open the reverts; 0: say what it would undo
      CYCLE_GRADE_DAYS            pull requests graded back this far (14)
      CYCLE_PROBES                1: the persona and memory probes in the daily
                                  run (CYCLE_PROBE_CMD); 0 (default): they are
                                  model turns on the live core, not code"""

    def __init__(self) -> None:
        self.hours = _int("CYCLE_CHECK_HOURS", 48)
        self.spike_hours = _int("CYCLE_CHECK_SPIKE_HOURS", 24)
        self.branches = _list("CYCLE_CHECK_BRANCHES", "teeny/")
        self.behaviour_branches = _list("CYCLE_CHECK_BEHAVIOUR_BRANCHES", "operator/")
        self.behaviour_authors = _list("CYCLE_CHECK_BEHAVIOUR_AUTHORS", "agiBroMax")
        self.undo = _int("CYCLE_CHECK_UNDO", 1) == 1
        self.grade_days = _int("CYCLE_GRADE_DAYS", 14)
        self.probes = _int("CYCLE_PROBES", 0) == 1
        self.probe_cmd = os.environ.get("CYCLE_PROBE_CMD") or (
            f"docker compose -f {evolve.root() / 'deploy' / 'compose.yaml'} exec -T spine bin/evolve probe")


def say(msg: str) -> None:
    print(f"[cycle check {time.strftime('%H:%M:%SZ', time.gmtime())}] {msg}", file=sys.stderr, flush=True)


def cycles_dir() -> Path:
    return evolve.state_dir() / "cycles"


def check_dir() -> Path:
    return cycles_dir() / "check"


def iso(at: float) -> str:
    return evolve.iso(at)


def epoch(value: Any) -> float | None:
    return evolve._when_of({"at": value}) if value else None


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(value, indent=1, sort_keys=True, default=str))
    tmp.replace(path)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


heartbeat = cycle_beat.write


# --- the host's ledgers -----------------------------------------------------------------------------

def _openclaw_db() -> Path:
    return evolve.state_dir() / "openclaw" / "state" / "openclaw.sqlite"


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=5)


def cron_failure_runs(since: float) -> list[Json] | None:
    """evolve._cron_failure_runs, read on the host: the core's cron receipts
    (state/openclaw/state/openclaw.sqlite, read-only, as cycle_gather reads
    them), since the core's RPC needs the Gateway's token, which the host
    does not hold. Each failed run's end, its job's command (or name) and
    the tail of its error."""
    path = _openclaw_db()
    if not path.is_file():
        return None
    try:
        with _ro(path) as con:
            jobs: dict[str, str] = {}
            for job_id, name, raw in con.execute("SELECT job_id, name, job_json FROM cron_jobs"):
                command = ""
                try:
                    payload = json.loads(raw or "{}")
                    command = str(_find(payload, "command") or "").strip()
                except ValueError:
                    pass
                jobs[str(job_id)] = command or str(name or "")
            rows = con.execute("SELECT job_id, finished_at_ms, error_text FROM cron_run_receipts "
                               "WHERE status = 'error' AND finished_at_ms >= ?", (int(since * 1000),)).fetchall()
    except sqlite3.Error:
        return None
    return sorted(({"at": float(f) / 1000, "job": jobs.get(str(j), str(j)), "output": str(e or "")[-2000:]}
                   for j, f, e in rows if isinstance(f, (int, float))), key=lambda r: r["at"])


def cron_start() -> float | None:
    path = _openclaw_db()
    if not path.is_file():
        return None
    try:
        with _ro(path) as con:
            got = con.execute("SELECT min(finished_at_ms) FROM cron_run_receipts WHERE finished_at_ms IS NOT NULL"
                              ).fetchone()
    except sqlite3.Error:
        return None
    return float(got[0]) / 1000 if got and got[0] else None


def cron_runs(names: tuple[str, ...], since: float, until: float) -> list[float] | None:
    path = _openclaw_db()
    if not path.is_file():
        return None
    try:
        with _ro(path) as con:
            ids = set()
            for job_id, name, raw in con.execute("SELECT job_id, name, job_json FROM cron_jobs"):
                try:
                    command = str(_find(json.loads(raw or "{}"), "command") or "").strip()
                except ValueError:
                    command = ""
                if (command or str(name or "")) in names or str(name or "") in names:
                    ids.add(str(job_id))
            rows = con.execute("SELECT job_id, finished_at_ms FROM cron_run_receipts WHERE finished_at_ms >= ? "
                               "AND finished_at_ms < ?", (int(since * 1000), int(until * 1000))).fetchall()
    except sqlite3.Error:
        return None
    return sorted(float(f) / 1000 for j, f in rows if str(j) in ids)


def hold_times() -> list[float] | None:
    """evolve._hold_times, read on the host: when each guard hold was filed
    (state/hands.db guard_holds, read-only), times only."""
    db = eo._Db(evolve.state_dir() / "hands.db")
    try:
        if not db.ok:
            return None
        rows = db.rows("SELECT at FROM guard_holds")
    finally:
        db.close()
    return sorted(w for w in (epoch(r[0]) for r in rows or []) if w is not None)


def hold_surfaces(since: float, until: float) -> set[str] | None:
    """The surfaces of my own drafts the guard held in [SINCE, UNTIL)
    (state/hands.db, read-only): names only, never the held text. None when
    the ledger cannot be read."""
    db = eo._Db(evolve.state_dir() / "hands.db")
    try:
        if not db.ok:
            return None
        rows = db.rows("SELECT at, context FROM guard_holds WHERE direction = 'outbound'")
    finally:
        db.close()
    out = set()
    for at, context in rows or []:
        when = epoch(at)
        if when is None or not since <= when < until:
            continue
        try:
            surface = (json.loads(context or "{}") or {}).get("surface")
        except (ValueError, AttributeError):
            surface = None
        out.add(str(surface or "?"))
    return out


#: A playbook's output hand, as the guard names its surface.
HAND_SURFACE = {"gh": "github"}


def can_hold(member: Mapping[str, Any], surfaces: set[str] | None) -> bool:
    """Whether MEMBER could have drafted on any of SURFACES, the ones whose
    holds rose: a prompt every speaking job reads, code, or anything no
    narrower reach is known for, on any; a playbook only on its own surface
    (its front matter's `surface`, else its output hand's). Replayed over
    2026-11-19..12-03, a moltbook-threads playbook change (#569) was undone
    for GitHub link holds it could not have written. SURFACES None (not
    readable): any speaking change, as evolve-watch's hold check."""
    reach = evolve.change_reach(member)
    if surfaces is None or reach.every or reach.prompt:
        return evolve_worse.reaches({"kind": "guard_holds"}, reach)[0]
    for job in reach.jobs:
        if job.startswith("bin/act "):
            head = evolve_route._head(evolve.CODE, job.split()[1])
            hand = evolve_route._output_hand(head)
            if str(head.get("surface") or HAND_SURFACE.get(hand, hand)) in surfaces:
                return True
        elif job == "bin/studio" and "x" in surfaces:
            return True
    return False


def _find(obj: Any, key: str, depth: int = 0) -> Any:
    if depth > 4:
        return None
    if isinstance(obj, dict):
        if key in obj:
            return obj[key]
        for v in obj.values():
            got = _find(v, key, depth + 1)
            if got is not None:
                return got
    return None


#: evolve's readers the host reads for itself.
HOST_READERS = {"_cron_failure_runs": cron_failure_runs, "_cron_start": cron_start, "_cron_runs": cron_runs,
                "_hold_times": hold_times}


def use_host_ledgers() -> dict[str, Any]:
    """Points evolve's readers of the cron store and the guard's holds at the
    host's own files, where `hands/guard` and the core's RPC are not run.
    Answers what they were, for `host_ledgers` to put back."""
    saved = {name: getattr(evolve, name) for name in HOST_READERS}
    if os.environ.get("CYCLE_CHECK_LEDGERS", "host") == "host":
        for name, reader in HOST_READERS.items():
            setattr(evolve, name, reader)
    return saved


@contextlib.contextmanager
def host_ledgers(on: bool = True):
    """use_host_ledgers for one run, and evolve's own readers back after it:
    a process that runs more than this (the tests) never keeps the host's."""
    saved = use_host_ledgers() if on else {}
    try:
        yield
    finally:
        for name, reader in saved.items():
            setattr(evolve, name, reader)


# --- my merges ----------------------------------------------------------------------------------------

PR_FIELDS = "number,title,headRefName,author,mergedAt,mergeCommit,body,files,closingIssuesReferences,url"
#: What changes how I behave: my prompts, playbooks and agents, the hands, the
#: scripts that run me, the core, my tools. Tests, docs and the site do not.
BEHAVIOUR = ("brain/", "hands/", "bin/", "core/", "home/", "evals/", "deploy/")
NOT_BEHAVIOUR = ("hands/tests/", "bin/test/", "core/test/", "brain/skills/hands/")


def changes_behaviour(paths: Iterable[str]) -> bool:
    return any(p.startswith(BEHAVIOUR) and not p.startswith(NOT_BEHAVIOUR) for p in paths)


def selected(pr: Mapping[str, Any], cfg: Settings) -> bool:
    """Whether PR is one of my self-merges to check: a head branch of mine
    (CYCLE_CHECK_BRANCHES), or one from CYCLE_CHECK_BEHAVIOUR_BRANCHES or by
    CYCLE_CHECK_BEHAVIOUR_AUTHORS that changes how I behave."""
    head = str(pr.get("headRefName") or "")
    if head.startswith(cfg.branches):
        return True
    author = str((pr.get("author") or {}).get("login") or "")
    if head.startswith(cfg.behaviour_branches) or author in cfg.behaviour_authors:
        return changes_behaviour(f.get("path", "") for f in pr.get("files") or [])
    return False


def fetch_merges(gh: Gh, since: float, until: float) -> list[Json]:
    """Pull requests merged into main on REPO in [SINCE, UNTIL], oldest first."""
    day = dt.datetime.fromtimestamp(since - DAY, dt.timezone.utc).strftime("%Y-%m-%d")
    raw = gh(["pr", "list", "--repo", REPO, "--state", "merged", "--base", "main", "--search", f"merged:>={day}",
              "--limit", "500", "--json", PR_FIELDS])
    out = []
    for pr in json.loads(raw or "[]"):
        at = epoch(pr.get("mergedAt"))
        if at is not None and since <= at <= until:
            out.append(pr)
    return sorted(out, key=lambda p: (epoch(p["mergedAt"]), p["number"]))


def cand_of(pr: Mapping[str, Any]) -> Json:
    """A merged pull request in the shape evolve's watch takes (merged_at,
    merge_sha, paths for its reach), naming its own revert."""
    n = int(pr["number"])
    return {"id": f"#{n}", "label": f"pr-{n}", "name": f"#{n}", "watcher": WATCHER,
            "revert_prefix": REVERT_PREFIX, "revert_labels": [LABEL], "pr_number": n, "pr_url": pr.get("url"),
            "title": str(pr.get("title") or ""), "merged_at": pr["mergedAt"],
            "merge_sha": (pr.get("mergeCommit") or {}).get("oid"), "branch": pr.get("headRefName"),
            "paths": sorted(f["path"] for f in pr.get("files") or [] if f.get("path"))}


def groups_of(cands: list[Json]) -> list[list[Json]]:
    """Every group (evolve.merge_group: merges within ten minutes of the next),
    oldest first."""
    rest, out = list(cands), []
    while rest:
        group = evolve.merge_group(rest)
        out.insert(0, group)
        rest = rest[:-len(group)]
    return out


def group_key(group: Sequence[Mapping[str, Any]]) -> str:
    return "+".join(str(m["pr_number"]) for m in group)


# --- each pull request's own goal ------------------------------------------------------------------

_CLOSES = re.compile(r"(?i)\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\s*:?\s+#(\d+)\b")
_FINDING_ID = re.compile(r"\bf:[a-z_]+:[A-Za-z0-9_.:-]+[A-Za-z0-9_]")
#: Words that say which kind of finding a metric means.
KIND_WORDS = {"refusals": ("refus",), "act_failed": ("fail",), "guard_holds": ("hold",),
              "reach_silent": ("repl", "answer", "reach", "drew", "nobody"), "reach_drew": ("drew", "reach", "new")}
_BY_WHEN = re.compile(r"(\d+)\s*days?")


def closes(pr: Mapping[str, Any]) -> list[int]:
    """The issues PR says it closes (GitHub's links, then `Closes #N`)."""
    got = [int(i["number"]) for i in pr.get("closingIssuesReferences") or [] if i.get("number")]
    got += [int(n) for n in _CLOSES.findall(str(pr.get("body") or ""))]
    return list(dict.fromkeys(got))


def filed_issues() -> dict[int, Json]:
    """Every issue my cycles filed (state/cycles/<date>/filed.json), by number."""
    out: dict[int, Json] = {}
    for path in sorted(cycles_dir().glob("*/filed.json")):
        for rec in (read_json(path, {}) or {}).get("issues") or []:
            if isinstance(rec, dict) and isinstance(rec.get("number"), int):
                out[rec["number"]] = {**rec, "cycle": path.parent.name}
    return out


def check_of_id(finding_id: str) -> Json | None:
    """A fix finding's check from its id alone (evolve_findings: act_failed,
    refusals, guard_holds); a growth finding's needs the finding itself."""
    parts = finding_id.split(":")
    if len(parts) == 3 and parts[1] == "act_failed":
        return {"kind": "act_failed", "playbook": parts[2], "direction": "fall"}
    if len(parts) == 4 and parts[1] == "refusals":
        by = "verb" if "_" in parts[2] else "playbook"
        return {"kind": "refusals", "rule": parts[3], by: parts[2], "direction": "fall"}
    if len(parts) == 4 and parts[1] == "guard_holds":
        return {"kind": "guard_holds", "surface": parts[2], "category": parts[3], "direction": "fall"}
    return None


class Findings:
    """The findings a cycle saw (its facts/evolve.json), each with its check,
    drawn again at the cycle's time when its id alone does not give it."""

    def __init__(self, ecfg: evolve.Config) -> None:
        self.ecfg = ecfg
        self._drawn: dict[str, list[Any]] = {}

    def seen(self, cycle: str) -> list[str]:
        facts = read_json(cycles_dir() / cycle / "facts" / "evolve.json", {}) or {}
        current = ((facts.get("findings") or {}).get("current")) or []
        return [str(f.get("id")) for f in current if isinstance(f, dict) and f.get("id")]

    def drawn(self, cycle: str) -> list[Any]:
        if cycle not in self._drawn:
            at = epoch(f"{cycle}T06:00:00Z") or evolve.now()
            try:
                self._drawn[cycle] = evolve_findings.draw(evolve.outcome_sources(self.ecfg), evolve.CODE, at,
                                                          self.ecfg["EVOLVE_OUTCOME_LAST_DAYS"],
                                                          self.ecfg["EVOLVE_OUTCOME_MIN_EVENTS"])
            except Exception as exc:  # noqa: BLE001 - an id alone still gives a fix finding's check
                say(f"findings of {cycle} could not be drawn: {type(exc).__name__}")
                self._drawn[cycle] = []
        return self._drawn[cycle]

    def check(self, finding_id: str, cycle: str) -> Json | None:
        for f in self.drawn(cycle):
            if f.id == finding_id:
                return dict(f.check)
        return check_of_id(finding_id)

    def match(self, text: str, cycle: str) -> str | None:
        """The finding a metric's words name: its id, or every part of its
        subject (`reply-their-thread`; `github` and `links`) and a word of its
        kind. The most parts matched wins."""
        named = _FINDING_ID.findall(text)
        if named:
            return named[0]
        low = text.lower()
        words = set(re.findall(r"[a-z0-9_-]+", low))
        best: tuple[int, str] | None = None
        ids = self.seen(cycle) or [f.id for f in self.drawn(cycle)]
        for fid in ids:
            parts = fid.split(":")
            if len(parts) < 3:
                continue
            kind, subject = parts[1], [p.lower() for p in parts[2:] if p not in ("x",)]
            if not subject or not all(p in words or p in low for p in subject):
                continue
            if not any(w in low for w in KIND_WORDS.get(kind, ())):
                continue
            if best is None or len(subject) > best[0]:
                best = (len(subject), fid)
        return best[1] if best else None


def metric_check(rec: Mapping[str, Any], findings: Findings) -> tuple[Json | None, str | None]:
    """(check, finding id) of a filed cycle issue's metric: its own `check`
    when the plan gave one, else the finding it names (`finding`, an id in its
    words, or its subject's words)."""
    metric = rec.get("metric") if isinstance(rec.get("metric"), dict) else {}
    if isinstance(metric.get("check"), dict) and metric["check"].get("kind"):
        return dict(metric["check"]), metric.get("finding")
    cycle = str(rec.get("cycle") or "")
    fid = metric.get("finding") if isinstance(metric.get("finding"), str) else None
    fid = fid or findings.match(" ".join(str(metric.get(k) or "") for k in ("name", "how", "baseline")), cycle)
    if not fid:
        return None, None
    return findings.check(fid, cycle), fid


def horizon_days(rec: Mapping[str, Any], default: int) -> int:
    metric = rec.get("metric") if isinstance(rec.get("metric"), dict) else {}
    got = _BY_WHEN.search(str(metric.get("by_when") or ""))
    return max(1, min(30, int(got.group(1)))) if got else default


def ask_goal(n: int) -> Json | None:
    """The ask pull request N answers (build_requests.pr), and its check when
    it is a routed finding's (state/wants/filed.jsonl)."""
    db = eo._Db(evolve.state_dir() / "hands.db")
    try:
        if not db.ok or "pr" not in db.columns("build_requests"):
            return None
        rows = db.rows("SELECT id, source FROM build_requests WHERE pr = ? ORDER BY id", (n,))
    finally:
        db.close()
    if not rows:
        return None
    ask, source = int(rows[0][0]), str(rows[0][1])
    filing = next((f for f in evolve.read_jsonl(evolve.state_dir() / "wants" / "filed.jsonl")
                   if f.get("ask") == ask), None)
    check = filing.get("check") if isinstance(filing, dict) and isinstance(filing.get("check"), dict) else None
    return {"source": "ask", "ask": ask, "from": source, "check": check,
            **({"want": filing.get("want")} if isinstance(filing, dict) else {})}


def own_goal(pr: Mapping[str, Any], filed: Mapping[int, Json], findings: Findings, default_days: int) -> Json:
    """PR's own goal: the cycle issue it closes and that issue's metric's
    check, else the ask it answers, else none."""
    first: Json | None = None
    for n in closes(pr):
        rec = filed.get(n)
        if rec is None:
            continue
        check, fid = metric_check(rec, findings)
        goal = {"source": "issue", "issue": n, "cycle": rec.get("cycle"),
                "metric": str((rec.get("metric") or {}).get("name") or "")[:120],
                "baseline": str((rec.get("metric") or {}).get("baseline") or "")[:200],
                "target": str((rec.get("metric") or {}).get("target") or "")[:200],
                "days": horizon_days(rec, default_days), "check": check, **({"finding": fid} if fid else {})}
        if check is not None:
            return goal
        first = first or goal
    if first is not None:
        return first
    asked = ask_goal(int(pr["number"]))
    return asked or {"source": "none", "check": None}


# --- the checks ------------------------------------------------------------------------------------------

def error_spikes(ecfg: evolve.Config, reach: evolve.Reach, t0: float, end: float) -> list[Json]:
    """Hand errors the group could have caused: a playbook's failed runs
    (evolve_outcomes.act_failure: the provider's and the box's left out) and
    a beat verb's `error` results, each against the week before (evolve.spike),
    standing only when the share rose too: failed runs per run
    (evolve_worse.compare), errors per intent of that verb (Fisher's exact
    test, evolve_reach.verdict)."""
    src = evolve.outcome_sources(ecfg)
    week = t0 - 7 * DAY
    p, least = ecfg["EVOLVE_WATCH_P"], ecfg["EVOLVE_WATCH_MIN_EVENTS"]
    out = []
    for path in sorted(src.act_dir.glob("*/runs.jsonl")):
        book = path.parent.name
        check = {"kind": "act_failed", "playbook": book, "direction": "fall"}
        if not evolve_worse.reaches(check, reach)[0]:
            continue
        times = [w for run in eo._jsonl(path) if (w := epoch(run.get("at"))) is not None and week <= w < end
                 and eo.act_failure(run, evolve.INFRA_ERROR) is not None]
        got = evolve.spike(times, t0, end, ecfg)
        if not got or not got["after"]:
            continue
        rec: Json = {"check": check, **got}
        if got["spike"]:
            rate = evolve_worse.compare(check, src, (week, t0), (t0, end), p, least)
            rec.update(per_intent=rate, spike=rate.get("worse") is True)
        out.append(rec)
    if reach.reaches("bin/tick"):
        errors: dict[str, list[float]] = {}
        for beat in eo._jsonl(src.tick_runs):
            at = epoch(beat.get("at"))
            if at is None or not week <= at < end:
                continue
            for r in beat.get("results") or []:
                if isinstance(r, Mapping) and r.get("status") == "error" and eo._RULE.match(str(r.get("do") or "")):
                    errors.setdefault(str(r["do"]), []).append(at)
        for verb, times in sorted(errors.items()):
            check = {"kind": "hand_errors", "verb": verb, "direction": "fall"}
            got = evolve.spike(times, t0, end, ecfg)
            if not got or not got["after"]:
                continue
            rec = {"check": check, **got}
            if got["spike"]:
                of = {"kind": "refusals", "verb": verb}
                a = (got["before"], max(evolve_worse.intents(of, src, week, t0), got["before"]))
                b = (got["after"], max(evolve_worse.intents(of, src, t0, end), got["after"]))
                verdict, tail = evolve_reach.verdict("fall", a, b, least, p)
                rec["per_intent"] = {"per": "intents of that verb", "before": {"events": a[0], "of": a[1]},
                                     "after": {"events": b[0], "of": b[1]}, "verdict": verdict,
                                     "worse": verdict == "hurt", **({"p": round(tail, 6)} if tail is not None else {})}
                rec["spike"] = verdict == "hurt"
            out.append(rec)
    return sorted(out, key=lambda r: (not r["spike"], -r["after"], json.dumps(r["check"], sort_keys=True)))


def predates(got: Json | None, times: list[float] | None, t0: float, ecfg: evolve.Config,
             earlier: tuple[str, float] | None = None) -> Json | None:
    """A safety-net spike (guard holds, cron failures) that was already one
    before the group merged, against the week before that, began before the
    group and is not laid on it (as evolve.refusal_spikes' `predates`): in
    the day before the merge, or since EARLIER, the first other merge in it.
    Replayed over 2026-11-19..12-03, guard holds rose on 2026-11-30 (my
    GitHub drafts held as links, #766) and stayed up: without this, every
    group that merged in the next day was undone for it."""
    if not got or not got.get("spike") or not times:
        return got
    for since, who in ((earlier[1], earlier[0]) if earlier else (None, None), (t0 - DAY, None)):
        if since is None or since >= t0:
            continue
        already = evolve.spike(times, since, t0, ecfg)
        if already and already.get("spike"):
            return {**got, "spike": False, "predates": {**({"since": who} if who else {}),
                                                        **{k: already.get(k) for k in ("after", "after_per_day",
                                                                                       "before_per_day", "p")}}}
    return got


def _who(check: Mapping[str, Any]) -> str:
    if check.get("kind") == "act_failed":
        return f"`bin/act {check.get('playbook')}` runs"
    if check.get("kind") == "hand_errors":
        return f"`{check.get('verb')}` intents"
    return evolve._who(check)


def spike_line(name: str, got: Mapping[str, Any], t0: float, end: float) -> str:
    c = got.get("check") or {}
    what = (f"`{c['rule']}` refusals of {_who(c)}" if c.get("kind") == "refusals" else
            f"failed {_who(c)}" if c.get("kind") == "act_failed" else
            f"errors of {_who(c)}" if c.get("kind") == "hand_errors" else name)
    line = (f"{what}: {got['after']} in {round((end - t0) / HOUR, 1)} h, {got['after_per_day']}/day against "
            f"{got['before_per_day']}/day before (p {got['p']})")
    share = got.get("per_intent") or got.get("per_attempt")
    if isinstance(share, Mapping) and share.get("worse") is not None:
        line += f"; per {share.get('per')}: {evolve_worse.said(share)}"
    return line


def look(ecfg: evolve.Config, group: list[Json], newest: bool, earlier: tuple[str, float] | None,
         cfg: Settings) -> Json:
    """Every spike after GROUP's first merge (in its spike window), and, for
    the newest group, the safety net's."""
    t0 = epoch(group[0]["merged_at"]) or evolve.now()
    end = min(evolve.now(), t0 + cfg.spike_hours * HOUR)
    reach = evolve.group_reach(group)
    out: Json = {"t0": iso(t0), "hours": round((evolve.now() - t0) / HOUR, 2), "reach": reach.kind}
    try:
        out["refusals"] = evolve.refusal_spikes(ecfg, reach, t0, end, earlier)
    except Exception as exc:  # noqa: BLE001 - an unreadable run log is no evidence
        out["refusals"], out["refusals_error"] = [], type(exc).__name__
    try:
        out["errors"] = error_spikes(ecfg, reach, t0, end)
    except Exception as exc:  # noqa: BLE001
        out["errors"], out["errors_error"] = [], type(exc).__name__
    if newest:
        holds = evolve.hold_spike(ecfg, t0, end)
        out["guard holds"] = predates(holds, evolve._hold_times(), t0, ecfg, earlier)
        rows = evolve._cron_failure_runs(t0 - 9 * DAY)
        counted, left = (evolve.sort_failures(rows, evolve._boot_times(), reach, ecfg) if rows is not None
                         else (None, []))
        cron = evolve.cron_spike(counted, left, reach, t0, end, ecfg,
                                 evolve._cron_start() if rows is not None else None)
        out["cron failures"] = predates(cron, [r["at"] for r in counted or []], t0, ecfg, earlier)
        fb = read_json(evolve.fallback_path())
        if isinstance(fb, dict) and t0 <= (evolve._when_of(fb) or 0) <= evolve.now():
            said = [(str(m["id"]), *evolve.boot_blame(m, fb)) for m in group]
            out["boot"] = {"fallback": True, "members": [cid for cid, b, _ in said if b],
                           "why": next((w for _, b, w in said if b), said[-1][2])}
    out["end"] = iso(end)
    return out


# --- what to do ---------------------------------------------------------------------------------------

def decide(ecfg: evolve.Config, group: list[Json], seen: Json) -> Json:
    """From what LOOK saw: the pull requests to undo (each with its reasons
    and the cause it made worse) and the causes to fix first."""
    t0, end = epoch(seen["t0"]) or 0.0, epoch(seen["end"]) or evolve.now()
    ids = [str(m["id"]) for m in group]
    names = " and ".join(ids)
    undo: dict[str, Json] = {}
    fixes: list[Json] = []
    worse = [g for g in [*(seen.get("refusals") or []), *(seen.get("errors") or [])] if g.get("spike")]
    for got in worse:
        c = got["check"]
        why = spike_line("", got, t0, end)
        evidence = {"check": dict(c), "events": got["after"], "days": 1,
                    "said": f"{why}, in the day after {names} merged"}
        mine = {}
        for m in group:
            if isinstance(m.get("check"), Mapping):
                w = evolve.own_target_worse(ecfg, m, c, end)
                if w is not None:
                    mine[str(m["id"])] = w
        if mine:
            for cid, w in mine.items():
                rec = undo.setdefault(cid, {"reasons": [], "evidence": {**evidence, "suspects": ids,
                                                                        "undone": sorted(mine)}})
                rec["reasons"].append(f"{why}; its own goal: {evolve_worse.said(w)}")
            got["own"] = sorted(mine)
        else:
            fixes.append({**evidence, "suspects": ids, "undone": []})
            got["fix_only"] = True
    # The safety net: the newest group only, each member that could have caused it.
    boot = seen.get("boot")
    if isinstance(boot, Mapping):
        for cid in boot.get("members") or []:
            undo.setdefault(cid, {"reasons": []})["reasons"].append("the spine booted last-good after the merge")
    cron = seen.get("cron failures")
    if isinstance(cron, Mapping) and cron.get("spike"):
        failed = list((cron.get("jobs") or {}).get("after") or {})
        hit = [str(m["id"]) for m in group if any(evolve.change_reach(m).reaches(j) for j in failed)]
        why = (f"cron failures: {cron['after']} in {round((end - t0) / HOUR, 1)} h, {cron['after_per_day']}/day "
               f"against {cron['before_per_day']}/day before (p {cron['p']}), across "
               f"{len(failed)} jobs the change reaches")
        for cid in hit:
            undo.setdefault(cid, {"reasons": []})["reasons"].append(why)
    holds = seen.get("guard holds")
    if isinstance(holds, Mapping) and holds.get("spike"):
        surfaces = hold_surfaces(t0, end)
        hit = [str(m["id"]) for m in group if can_hold(m, surfaces)]
        holds["surfaces"] = sorted(surfaces) if surfaces is not None else None
        why = (f"guard holds: {holds['after']} in {round((end - t0) / HOUR, 1)} h, {holds['after_per_day']}/day "
               f"against {holds['before_per_day']}/day before (p {holds['p']})"
               + (f"; per outbound attempt: {evolve_worse.said(holds['per_attempt'])}"
                  if isinstance(holds.get("per_attempt"), Mapping) and holds["per_attempt"].get("worse") is not None
                  else ""))
        for cid in hit:
            undo.setdefault(cid, {"reasons": []})["reasons"].append(why)
    return {"undo": undo, "fix": fixes}


def no_draft(ecfg: evolve.Config) -> evolve.Config:
    """evolve's settings with its own frozen fix turn off: a fix turn is a
    model call, and this job makes none. A frozen cause goes to the mind
    (its teeny pr opens the draft) or to the operator instead."""
    return evolve.Config({**ecfg.values, "EVOLVE_FROZEN_PRS_PER_DAY": 0})


def unroutable(check: Mapping[str, Any], evidence: Mapping[str, Any]) -> Json:
    """The operator's route of a cause no code route is known for (a beat
    verb's errors): one needs-operator issue per family, as evolve's."""
    family = (f"hand_errors:{check.get('verb')}" if check.get("kind") == "hand_errors" else
              f"{check.get('kind')}:{check.get('playbook') or check.get('verb') or '*'}")
    suspects = ", ".join(str(s) for s in evidence.get("suspects") or []) or "none"
    text = "\n".join([
        f"bin/cycle check counts `{family}` in my own run logs (no model read them): "
        f"{evolve_findings.scrub(str(evidence.get('said') or ''), 420)}.",
        "",
        "## what merged just before",
        f"- suspects, merged within minutes of each other: {suspects}",
        "- undone: none, because none of them set out to move this number",
        "",
        "## done when",
        f"- the same count over the day after a fix falls back to the week before's rate.",
        "",
        "I open one of these per family while it is open. The numbers come from my run logs; nothing here is a "
        "person's words.",
    ])
    return {"family": family, "to": evolve_route.OPERATOR, "findings": [family], "check": dict(check),
            "title": f"For the operator: `{family}` got worse after my merges"[:120], "text": text}


def send(ecfg: evolve.Config, cand: Mapping[str, Any], evidence: Mapping[str, Any], publisher: Any,
         dry: bool) -> Json:
    """One cause to whoever can edit it (evolve.cause_of): my mind as an ask
    (wants.hand_over), else the operator's one open needs-operator issue for
    its family (evolve.operator_issue). Nothing sent under DRY_RUN."""
    cfg = no_draft(ecfg)
    route = evolve.cause_of(cfg, cand, evidence["check"], int(evidence["events"]), int(evidence["days"]),
                            str(evidence["said"]), evidence.get("suspects") or (), evidence.get("undone"))
    if route is None:
        route = {"operator": unroutable(evidence["check"], evidence), "to": None,
                 "family": unroutable(evidence["check"], evidence)["family"]}
    if route.get("to") == evolve_route.MIND:
        if dry:
            return {"family": route["family"], "to": "mind", "dry_run": True, "would_hand": route.get("want")}
        return evolve.send_cause(cfg, route, publisher)
    op = route.get("operator") if route.get("to") is None else {**route, "to": evolve_route.OPERATOR}
    if not isinstance(op, Mapping):
        return {"family": route.get("family"), "to": None, "said": route.get("said")}
    if dry:
        seen = evolve_route.filed_issue(evolve_route.read_log(evolve.routed_log()), str(op.get("family")))
        return {"family": op.get("family"), "to": evolve_route.OPERATOR, "dry_run": True,
                **({"issue": seen["issue"], "already": True} if seen else
                   {"would_open_issue": op.get("title"), "labels": [LABEL]})}
    return evolve.operator_issue(cfg, op, publisher)


def would_revert(cand: Mapping[str, Any]) -> Json:
    """What evolve.revert would open, without its writes (DRY_RUN)."""
    label, name, who = evolve.revert_names(cand)
    return {"dry_run": True, "would_open_pr": {"branch": f"{REVERT_PREFIX}{label}", "title": f"Revert {name}",
                                               "draft": True, "labels": [LABEL]},
            "would_open_issue": f"{who} reverted {name}"}


def undo_one(ecfg: evolve.Config, cand: Json, reasons: list[str], checks: Json, evidence: Json | None,
             state: Json, publisher: Any, dry: bool, cfg: Settings, why: str) -> Json:
    """CAND undone once, ever (state `undone`); its cause sent once the
    revert opened. A revert GitHub refused is tried again next hour, at most
    evolve.WORSE_TRIES."""
    n = str(cand["pr_number"])
    undone = state.setdefault("undone", {})
    rec = undone.get(n) or {}
    if rec.get("pr_number") or rec.get("gave_up") or (dry and rec.get("dry_run")):
        return {"pr": int(n), "already": True}
    if not cfg.undo:
        undone[n] = {**rec, "would": True, "at": iso(evolve.now()), "why": why}
        return {"pr": int(n), "would_undo": True, "said": "CYCLE_CHECK_UNDO=0"}
    if dry:
        undone[n] = {"dry_run": True, "at": iso(evolve.now()), "why": why}
        out = {"pr": int(n), **would_revert(cand), "reasons": reasons}
        if evidence:
            out["cause"] = send(ecfg, cand, evidence, publisher, True)
        return out
    cause = None
    if evidence:
        cause = evolve.cause_of(no_draft(ecfg), cand, evidence["check"], int(evidence["events"]),
                                int(evidence["days"]), str(evidence["said"]), evidence.get("suspects") or (),
                                evidence.get("undone"))
    done = evolve.revert(ecfg, cand, publisher, reasons, checks, cause)
    if done.get("pr_number"):
        undone[n] = {"pr_number": done["pr_number"], "pr_url": done.get("pr_url"), "at": iso(evolve.now()),
                     "why": why}
        out = {"pr": int(n), "reverted": done["pr_number"]}
        if evidence:
            out["cause"] = send(ecfg, cand, evidence, publisher, False)
            undone[n]["cause"] = {k: out["cause"].get(k) for k in ("family", "to", "issue", "filed", "ask")
                                  if out["cause"].get(k) is not None}
        return out
    tries = int(rec.get("tries") or 0) + 1
    undone[n] = {"tries": tries, "error": str(done.get("error") or "")[:200], "at": iso(evolve.now()),
                 **({"gave_up": True} if tries >= evolve.WORSE_TRIES else {})}
    return {"pr": int(n), "pending": True, "error": undone[n]["error"]}


# --- GitHub on the host ------------------------------------------------------------------------------------

class GhPublisher:
    """evolve's Publisher on the host: git and the gh CLI, as my agents' pull
    requests go out from ~/work/brain (cycle.WORK). The revert is cut in a
    worktree of that clone (EVOLVE_GIT_DIR) from origin/main, pushed to
    origin and opened as a draft. Issues pass cycle_file.private first."""

    def __init__(self, work: Path, gh: Gh = cycle_file.gh_cli, repo: str = REPO) -> None:
        self.work, self.gh, self.repo = work, gh, repo

    def fetch(self) -> None:
        subprocess.run(["git", "-C", str(self.work), "fetch", "-q", "origin", "main"], capture_output=True,
                       text=True, timeout=300)

    def _push(self, tree: Path, branch: str) -> None:
        got = subprocess.run(["git", "-C", str(tree), "push", "-q", "origin", f"HEAD:refs/heads/{branch}"],
                             capture_output=True, text=True, timeout=300)
        if got.returncode != 0:
            raise RuntimeError(f"git push: {got.stderr.strip()[-200:]}")

    def open_draft(self, src: Any, tree: Path, branch: str, base: str, title: str, body: str,
                   labels: list[str]) -> Json:
        self._push(tree, branch)
        args = ["pr", "create", "--repo", self.repo, "--head", branch, "--base", "main", "--draft",
                "--title", title, "--body", body]
        for label in labels:
            args += ["--label", label]
        url = self.gh(args).strip().splitlines()[-1]
        m = re.search(r"/pull/(\d+)", url)
        return {"number": int(m.group(1)) if m else None, "html_url": url}

    def open_pr(self, src: Any, tree: Path, branch: str, base: str, title: str, body: str) -> Json:
        return self.open_draft(src, tree, branch, base, title, body, [LABEL])

    def _private(self, text: str) -> None:
        try:
            names, quotes = cycle_file.private_records(evolve.state_dir() / "hands.db")
        except Exception:  # noqa: BLE001 - without the records, the shapes are still checked
            names, quotes = [], []
        why = cycle_file.private(text, names, quotes)
        if why:
            raise RuntimeError(f"refused: it would publish {why}")

    def open_issue(self, repo: str, title: str, body: str, judge: bool = False, labels: list[str] | None = None
                   ) -> Json:
        self._private(f"{title}\n{body}")
        args = ["issue", "create", "--repo", repo, "--title", title, "--body", body]
        for label in labels or []:
            args += ["--label", label]
        url = self.gh(args).strip().splitlines()[-1]
        m = re.search(r"/issues/(\d+)", url)
        return {"number": int(m.group(1)) if m else None, "html_url": url}

    def comment_issue(self, repo: str, number: int, body: str, judge: bool = False) -> Json:
        self._private(body)
        self.gh(["issue", "comment", str(number), "--repo", repo, "--body", body])
        return {"html_url": f"https://github.com/{repo}/issues/{number}"}

    def issue_state(self, repo: str, number: int) -> str | None:
        got = json.loads(self.gh(["issue", "view", str(number), "--repo", repo, "--json", "state"]) or "{}")
        return str(got.get("state") or "").lower() or None


def publisher_for(work: Path | None = None) -> GhPublisher:
    """The live publisher: the revert is cut from ~/work/brain's git directory."""
    work = work or Path(os.environ.get("CYCLE_WORK", Path.home() / "work" / "brain"))
    os.environ["EVOLVE_GIT_DIR"] = str(work / ".git")
    os.environ["EVOLVE_BASE"] = "refs/remotes/origin/main"
    return GhPublisher(work)


# --- the doctor ---------------------------------------------------------------------------------------

def doctor_red() -> str | None:
    """Why the doctor's last report (state/doctor.json) is red, its own
    heartbeat check aside; None when it is green or there is none."""
    report = read_json(evolve.state_dir() / "doctor.json")
    if not isinstance(report, dict) or report.get("ok") is not False:
        return None
    failed = [str(c.get("check")) for c in report.get("checks") or []
              if isinstance(c, dict) and c.get("status") == "fail" and c.get("check") != HEARTBEAT_CHECK]
    return ", ".join(failed[:5]) if failed else None


# --- the hourly check ------------------------------------------------------------------------------------

def load_state() -> Json:
    got = read_json(check_dir() / "state.json", {})
    return got if isinstance(got, dict) else {}


def check(gh: Gh = cycle_file.gh_cli, dry: bool = False, publisher: Any = None, merges: list[Json] | None = None,
          state: Json | None = None, cfg: Settings | None = None, ecfg: evolve.Config | None = None) -> Json:
    """One hourly check (module doc). MERGES and STATE are the replay's
    (a dry-run replay over past hours); live, they are read from GitHub and
    state/cycles/check/state.json."""
    cfg = cfg or Settings()
    now = evolve.now()
    dry = dry or evolve.dry_run()
    if dry:
        os.environ["DRY_RUN"] = "1"  # every evolve call below says what it would do
    if (cycles_dir() / "STOP").exists():
        out = {"ok": True, "skipped": "state/cycles/STOP is present"}
        if not dry:
            heartbeat(False, out)
        return out
    red = doctor_red()
    if red:
        out = {"ok": True, "paused": f"the doctor is red ({red})"}
        say(f"paused: {out['paused']}; nothing acted on")
        if not dry:
            heartbeat(False, out)
        return out
    ecfg = ecfg or evolve.load_config()
    with host_ledgers(merges is None):
        return _check(gh, dry, publisher, merges, state, cfg, ecfg, now)


def _check(gh: Gh, dry: bool, publisher: Any, merges: list[Json] | None, state: Json | None, cfg: Settings,
           ecfg: evolve.Config, now: float) -> Json:
    live_state = state is None
    state = load_state() if state is None else state
    if merges is None:
        merges = fetch_merges(gh, now - cfg.hours * HOUR, now)
    mine = [cand_of(pr) for pr in merges if selected(pr, cfg)]
    goals = {}
    filed, findings = filed_issues(), Findings(ecfg)
    for pr in merges:
        if selected(pr, cfg):
            goals[int(pr["number"])] = own_goal(pr, filed, findings, ecfg["EVOLVE_OUTCOME_LAST_DAYS"])
    for c in mine:
        goal = goals[int(c["pr_number"])]
        c["goal"] = goal
        if isinstance(goal.get("check"), dict):
            c["check"] = goal["check"]
    groups = groups_of(mine)
    publisher = publisher if publisher is not None or dry else publisher_for()
    out: Json = {"ok": True, "at": iso(now), "dry_run": dry, "merges": len(merges), "mine": len(mine),
                 "groups": []}
    seen_groups = state.setdefault("groups", {})
    for i, group in enumerate(groups):
        key = group_key(group)
        grec = seen_groups.setdefault(key, {"prs": [m["pr_number"] for m in group], "first": group[0]["merged_at"]})
        t0 = epoch(group[0]["merged_at"]) or now
        newest = i == len(groups) - 1
        summary: Json = {"group": key, "prs": grec["prs"], "goals": {str(m["pr_number"]): _goal_said(m["goal"])
                                                                     for m in group}}
        if grec.get("done") or now - t0 > (cfg.spike_hours + 1) * HOUR:
            grec["done"] = True
            summary["done"] = True
            out["groups"].append(summary)
            continue
        before = [m for g in groups[:i] for m in g]
        earlier = next(((str(m["id"]), w) for m in before if (w := epoch(m["merged_at"])) and t0 - DAY <= w < t0),
                       None)
        seen = look(ecfg, group, newest, earlier, cfg)
        plan = decide(ecfg, group, seen)
        summary["spikes"] = _spikes_said(seen)
        acted: list[Json] = []
        by_id = {str(m["id"]): m for m in group}
        for cid, todo in plan["undo"].items():
            m = by_id[cid]
            why = "own goal" if todo.get("evidence") else "safety net"
            got = undo_one(ecfg, m, todo["reasons"], {**_checks(seen), "hours": seen["hours"]},
                           todo.get("evidence"), state, publisher, dry, cfg, why)
            acted.append({"undo": m["pr_number"], "why": why, **{k: v for k, v in got.items() if k != "reasons"}})
        sent = grec.setdefault("fixed", {})
        # Live, one family is routed once while it stands (wants.hand_over,
        # evolve.operator_issue); a dry run remembers it here instead.
        routed = state.setdefault("dry_families", {}) if dry else {}
        for ev in plan["fix"]:
            family = evolve_route.family_of(ev["check"]) or unroutable(ev["check"], ev)["family"]
            if family in sent:
                acted.append({"fix": family, "already": True})
                continue
            if family in routed:
                sent[family] = {"at": iso(now), "dry_run": True, "same_as": routed[family]}
                acted.append({"fix": family, "suspects": [m["pr_number"] for m in group], "to": "already routed",
                              "same_as": routed[family]})
                continue
            got = send(ecfg, group[-1], ev, publisher, dry)
            if dry:
                routed[family] = key
            sent[family] = {"at": iso(now), **({"dry_run": True} if dry else {}),
                            **{k: got.get(k) for k in ("to", "issue", "filed", "ask", "skipped")
                               if got.get(k) is not None}}
            acted.append({"fix": family, "suspects": [m["pr_number"] for m in group],
                          **{k: v for k, v in got.items() if k in ("to", "issue", "would_open_issue", "would_hand",
                                                                     "filed", "already", "skipped", "dry_run")}})
        grec["checked"] = iso(now)
        if acted:
            summary["acted"] = acted
        out["groups"].append(summary)
    if not dry and live_state:
        write_json(check_dir() / "state.json", state)
        heartbeat(False, {"ok": True, "groups": len(groups), "acted": sum(len(g.get("acted") or [])
                                                                          for g in out["groups"])})
        with (check_dir() / "checks.jsonl").open("a") as fh:
            fh.write(json.dumps({"at": out["at"], "groups": [{k: g.get(k) for k in ("group", "spikes", "acted")}
                                                             for g in out["groups"] if not g.get("done")]},
                                default=str) + "\n")
    return out


def _goal_said(goal: Mapping[str, Any]) -> str:
    src = goal.get("source")
    check = goal.get("check")
    what = eo.describe(check) if isinstance(check, dict) else "no measurable check"
    if src == "issue":
        return f"#{goal.get('issue')}: {what}"
    if src == "ask":
        return f"ask {goal.get('ask')} ({goal.get('from')}): {what}"
    return "none"


def _checks(seen: Mapping[str, Any]) -> Json:
    """What a revert's public issue shows (evolve.watch_problem): counts only."""
    out = {k: seen.get(k) for k in ("cron failures", "guard holds") if seen.get(k)}
    if seen.get("boot"):
        out["boot"] = {"counted": True, **seen["boot"]}
    out["refusals"] = [g for g in seen.get("refusals") or [] if g.get("spike")]
    return out


def _spikes_said(seen: Mapping[str, Any]) -> list[str]:
    t0, end = epoch(seen["t0"]) or 0.0, epoch(seen["end"]) or 0.0
    out = [spike_line("", g, t0, end) for g in [*(seen.get("refusals") or []), *(seen.get("errors") or [])]
           if g.get("spike")]
    for name in ("cron failures", "guard holds"):
        got = seen.get(name)
        if isinstance(got, Mapping) and got.get("spike"):
            out.append(spike_line(name, got, t0, end))
    if seen.get("boot") and seen["boot"].get("members"):
        out.append("a last-good boot after the merge")
    return out


# --- the daily grades ----------------------------------------------------------------------------------------

GRADES = ("worked", "no-effect", "hurt", "too-early", "no-data", "unmeasured")
FINAL = ("worked", "no-effect", "hurt", "no-data", "unmeasured")


def grade_one(ecfg: evolve.Config, cand: Mapping[str, Any], goal: Mapping[str, Any], now: float) -> Json:
    """One pull request on its issue's metric: the share over the DAYS after
    its merge against as many before (evolve_worse.compare at
    EVOLVE_OUTCOME_P); a kind with no share is a count (evolve_outcomes)."""
    t = epoch(cand["merged_at"]) or now
    days = int(goal.get("days") or ecfg["EVOLVE_OUTCOME_LAST_DAYS"])
    rec: Json = {"pr": cand["pr_number"], "issue": goal.get("issue"), "merged_at": cand["merged_at"],
                 "metric": goal.get("metric"), "baseline": goal.get("baseline"), "target": goal.get("target"),
                 "days": days, **({"finding": goal["finding"]} if goal.get("finding") else {})}
    check = goal.get("check")
    if not isinstance(check, dict):
        return {**rec, "grade": "unmeasured", "why": "the issue's metric names no check code can count"}
    rec["check"] = eo.describe(check)
    span = min(days * DAY, max(now - t, 0.0))
    if now < t + days * DAY:
        rec["grade"] = "too-early"
        rec["ready"] = iso(t + days * DAY)
        if span < DAY:
            return rec
    src = evolve.outcome_sources(ecfg)
    p, least = ecfg["EVOLVE_OUTCOME_P"], ecfg["EVOLVE_OUTCOME_MIN_EVENTS"]
    got = evolve_worse.compare(check, src, (t - span, t), (t, t + span), p, least)
    if got.get("verdict"):
        verdict = got["verdict"]
        rec["share"] = {k: got.get(k) for k in ("per", "before", "after", "p")}
        if got.get("verdict") == "hurt" and got.get("worse") is False:
            verdict = "no-effect"  # the pooled share moved with the mix (evolve_worse.compare)
    else:
        a, b = eo.count(check, src, t - span, t), eo.count(check, src, t, t + span)
        if a is None or b is None:
            verdict = "no-data"
            rec["why"] = "the count could not be read"
        else:
            verdict, _ = eo.verdict(check.get("direction", "fall"), a, b, least, p)
            rec["count"] = {"before": a, "after": b}
    if rec.get("grade") == "too-early":
        rec["so_far"] = verdict
        return rec
    rec["grade"] = verdict
    return rec


def grade(gh: Gh = cycle_file.gh_cli, dry: bool = False, publisher: Any = None, merges: list[Json] | None = None,
          cfg: Settings | None = None, ecfg: evolve.Config | None = None, state: Json | None = None) -> Json:
    """The daily grades: each pull request of the last CYCLE_GRADE_DAYS that
    closed a cycle issue, graded until its grade is final (kept in
    state/cycles/check/grades.json); one `hurt` on its own goal is undone as
    the hourly check undoes one."""
    cfg = cfg or Settings()
    ecfg = ecfg or evolve.load_config()
    now = evolve.now()
    dry = dry or evolve.dry_run()
    if dry:
        os.environ["DRY_RUN"] = "1"
    with host_ledgers(merges is None):
        return _grade(gh, dry, publisher, merges, cfg, ecfg, state, now)


def _grade(gh: Gh, dry: bool, publisher: Any, merges: list[Json] | None, cfg: Settings, ecfg: evolve.Config,
           state: Json | None, now: float) -> Json:
    live_state = state is None
    state = load_state() if state is None else state
    kept = read_json(check_dir() / "grades.json", {}) or {}
    if merges is None:
        merges = fetch_merges(gh, now - cfg.grade_days * DAY, now)
    filed, findings = filed_issues(), Findings(ecfg)
    publisher = publisher if publisher is not None or dry else publisher_for()
    out: Json = {"at": iso(now), "dry_run": dry, "grades": [], "acted": []}
    red = doctor_red()
    for pr in merges:
        if not any(n in filed for n in closes(pr)):
            continue
        n = str(pr["number"])
        if kept.get(n, {}).get("grade") in FINAL:
            out["grades"].append(kept[n])
            continue
        cand = cand_of(pr)
        goal = own_goal(pr, filed, findings, ecfg["EVOLVE_OUTCOME_LAST_DAYS"])
        if goal.get("source") != "issue":
            continue
        if isinstance(goal.get("check"), dict):
            cand["check"] = goal["check"]
        rec = grade_one(ecfg, cand, goal, now)
        rec["at"] = iso(now)
        kept[n] = rec
        out["grades"].append(rec)
        if rec["grade"] == "hurt":
            if red:
                out["acted"].append({"undo": int(n), "paused": f"the doctor is red ({red})"})
                continue
            share = rec.get("share") or {}
            worse = {"worse": True, **share, "reach": "it is the metric of the issue it closed"} if share else {}
            reason = (f"its own goal, #{goal.get('issue')}'s metric ({rec.get('check')}), got worse over the "
                      f"{rec['days']} days after the merge"
                      + (f": {evolve_worse.said(worse)}" if worse else ""))
            outcome = {"check": rec.get("check"), "verdict": "hurt", "days": rec["days"],
                       "before": (share.get("before") or {}).get("events", (rec.get("count") or {}).get("before")),
                       "after": (share.get("after") or {}).get("events", (rec.get("count") or {}).get("after")),
                       "p": share.get("p")}
            got = undo_one(ecfg, cand, [reason], {"outcome": outcome, "worse": worse, "hours": None},
                           None, state, publisher, dry, cfg, "graded hurt")
            out["acted"].append({"undo": int(n), **{k: v for k, v in got.items() if k != "reasons"}})
    if cfg.probes:
        out["probes"] = probes(cfg, dry)
    out["counts"] = {g: sum(1 for r in out["grades"] if r.get("grade") == g) for g in GRADES}
    if not dry and live_state:
        write_json(check_dir() / "grades.json", kept)
        write_json(check_dir() / "state.json", state)
    return out


def probes(cfg: Settings, dry: bool) -> Json:
    """The persona and memory probes on the live core (bin/evolve probe in
    the spine): drift and memory loss against gen-0, numbers only."""
    if dry:
        return {"dry_run": True, "would_run": cfg.probe_cmd.split()[-2:]}
    try:
        done = subprocess.run(cfg.probe_cmd, shell=True, capture_output=True, text=True, timeout=1800)
        got = json.loads(done.stdout.strip().splitlines()[-1]) if done.stdout.strip() else {}
    except (subprocess.TimeoutExpired, ValueError, IndexError) as exc:
        return {"error": type(exc).__name__}
    return {k: got.get(k) for k in ("drift", "memory_loss", "memory_accuracy", "baseline", "error") if k in got}
