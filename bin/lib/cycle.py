"""My evolve cycle (bin/cycle; docs/evolve.md, "The cycle").

Once a day, from the host:

  gather      facts/        read-only snapshots of my state (cycle_gather.py)
  grade       facts/grades.json
                            each pull request that closed a cycle issue, on its
                            issue's metric: worked, no-effect, hurt or too-early;
                            one that hurt its own goal is undone (cycle_check.py)
  audit       audit.md      a read-only agent reviews everything that happened
  synthesize  plan.json     one short Opus turn names the 4-5 things most worth improving
  file        filed.json    each becomes an open issue anyone may pick up (cycle_file.py)
  implement   implemented.json
                            earlier cycles' issues nobody claimed: one agent each,
                            a pull request from teeny/evo-<n>-<slug>

Each stage writes one file in state/cycles/<date>/; a run resumes at the first
stage whose file is missing. Every run leaves its heartbeat in
state/cycles/last.json, which the doctor reads (`cycle heartbeats`).

`bin/cycle check` is the hourly harm check over my own merges, code only
(cycle_check.py; its heartbeat is state/cycles/last-check.json). The prompts are brain/cycle/*.md, mine to
improve by pull request; this runner, the privacy check and the tool fences
are frozen (bin/).

The audit is private and never leaves the box. Only what cycle_file.py lets
through is published."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import cycle_check  # noqa: E402
import cycle_file  # noqa: E402
import cycle_gather  # noqa: E402

Json = dict[str, Any]

ROOT = Path(os.environ.get("TEENY_ROOT", HERE.parents[1]))
STATE = Path(os.environ.get("TEENY_STATE", ROOT / "state"))
SECRETS = Path(os.environ.get("TEENY_SECRETS", ROOT / "secrets"))
CYCLES = STATE / "cycles"
PROMPTS = Path(os.environ.get("CYCLE_PROMPTS", ROOT / "brain" / "cycle"))
REPO = os.environ.get("CYCLE_REPO", "tiny-terminal/brain")
WORK = Path(os.environ.get("CYCLE_WORK", Path.home() / "work" / "brain"))

AUDIT_MODEL = os.environ.get("CYCLE_AUDIT_MODEL", "claude-sonnet-5-5")
SYNTH_MODEL = os.environ.get("CYCLE_SYNTH_MODEL", "claude-opus-5-5")
IMPL_MODEL = os.environ.get("CYCLE_IMPL_MODEL", "claude-opus-5-5")
IMPL_MAX = int(os.environ.get("CYCLE_IMPL_MAX", "5"))
IMPL_PARALLEL = int(os.environ.get("CYCLE_IMPL_PARALLEL", "2"))
# How long a person has to claim an issue before my agents take it.
CLAIM_HOURS = {"good first issue": 72, "default": 24}
# An issue from an earlier cycle's file stage counts its window in whole cycles: one filed by
# 2026-12-01's run is open to my agents at 2026-12-02's. Its clock alone would make it wait a
# second day: the file stage runs after the audit, so at the next run's implement stage it is a
# few minutes short of 24 hours (#781). The clock still has to show all but this much, so a run
# that filed late (resumed in the evening, say) doesn't hand its issues over hours later.
CLAIM_SLACK_HOURS = 6
CLAIM_DAYS = 7  # a claim with no pull request lapses after this

STAGES = ("gather", "grade", "audit", "synthesize", "file", "implement")
OUTPUT = {"gather": "facts/index.json", "grade": "facts/grades.json", "audit": "audit.md",
          "synthesize": "plan.json", "file": "filed.json", "implement": "implemented.json"}

# The auditor reads; it never writes, fetches or reads a secret.
AUDIT_TOOLS = ["Read", "Grep", "Glob", "Bash(sqlite3 -readonly:*)", "Bash(ls:*)", "Bash(wc:*)",
               "Bash(git log:*)", "Bash(git show:*)", "Bash(git diff:*)", "Bash(gh issue list:*)",
               "Bash(gh issue view:*)", "Bash(gh pr list:*)", "Bash(gh pr view:*)"]
IMPL_TOOLS = ["Read", "Grep", "Glob", "Edit", "Write", "Bash"]


def denied() -> list[str]:
    """What no stage may touch: the secrets, and (but for the auditor's
    reads) the live checkout."""
    return [f"Read(/{SECRETS}/**)", f"Edit(/{SECRETS}/**)", f"Write(/{SECRETS}/**)",
            f"Grep(/{SECRETS}/**)", "WebFetch", "WebSearch", "NotebookEdit", "Bash(git push --force:*)",
            "Bash(git push -f:*)", "Bash(git commit --no-verify:*)", "Bash(git commit -n:*)"]


def say(msg: str) -> None:
    print(f"[cycle {time.strftime('%H:%M:%SZ', time.gmtime())}] {msg}", file=sys.stderr, flush=True)


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, default=str))
    tmp.replace(path)


def read_json(path: Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


# --- claude -------------------------------------------------------------------

Claude = Callable[..., Json]


def claude_run(prompt: str, *, model: str, cwd: Path, tools: list[str] | None, max_turns: int,
               timeout: int, cost_log: Path, stage: str, budget_usd: float | None = None) -> Json:
    """One headless Claude Code session. `tools` None means none at all.
    Answers {text, cost_usd, turns, ok}; the cost goes to cost.jsonl."""
    cmd = ["claude", "-p", "--output-format", "json", "--model", model, "--max-turns", str(max_turns),
           "--no-session-persistence", "--disallowedTools", *denied()]
    if tools is None:
        cmd += ["--tools", ""]
    else:
        cmd += ["--allowedTools", *tools, "--permission-mode", "dontAsk" if stage == "audit" else "acceptEdits"]
    if budget_usd:
        cmd += ["--max-budget-usd", str(budget_usd)]
    started = time.time()
    try:
        out = subprocess.run(cmd, input=prompt, cwd=cwd, capture_output=True, text=True, timeout=timeout)
        raw = out.stdout
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout.decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        out = None
    try:
        result = json.loads(raw.strip().splitlines()[-1]) if raw.strip() else {}
    except ValueError:
        result = {}
    answer = {"ok": bool(out and out.returncode == 0 and not result.get("is_error")),
              "text": result.get("result") or "", "cost_usd": result.get("total_cost_usd"),
              "turns": result.get("num_turns"), "seconds": round(time.time() - started),
              "error": None if out else "timeout"}
    if out and out.returncode != 0:
        answer["error"] = (out.stderr or result.get("subtype") or "")[:300]
    with cost_log.open("a") as fh:
        fh.write(json.dumps({"stage": stage, "model": model, **{k: answer[k] for k in
                                                                 ("ok", "cost_usd", "turns", "seconds", "error")}})
                 + "\n")
    return answer


def prompt_file(name: str, **values: str) -> str:
    text = (PROMPTS / f"{name}.md").read_text()
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def last_json(text: str) -> Any:
    """The last top-level JSON object in a reply (a fenced block or bare)."""
    fenced = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    for candidate in reversed(fenced):
        try:
            return json.loads(candidate)
        except ValueError:
            pass
    for start in [i for i, c in enumerate(text) if c == "{"]:
        depth = 0
        for j in range(start, len(text)):
            depth += {"{": 1, "}": -1}.get(text[j], 0)
            if depth == 0:
                try:
                    obj = json.loads(text[start:j + 1])
                except ValueError:
                    break
                if isinstance(obj, dict) and "items" in obj:
                    return obj
                break
    return None


# --- stages -------------------------------------------------------------------

def stage_gather(day: Path, date: str, ctx: Json) -> None:
    index = cycle_gather.gather(ROOT, STATE, day / "facts", date)
    say(f"gather: {index['sections']}")


def stage_grade(day: Path, date: str, ctx: Json) -> None:
    """Each pull request that closed a cycle issue, graded on that issue's
    metric (cycle_check.grade), in facts/ where the audit reads it."""
    try:
        got = cycle_check.grade(gh=ctx["gh"], dry=ctx["dry_run"])
    except Exception as exc:  # noqa: BLE001 - the audit goes ahead without grades
        got = {"error": f"{type(exc).__name__}: {str(exc)[:300]}", "grades": [], "acted": [], "counts": {}}
    write_json(day / ("facts/grades.dry.json" if ctx["dry_run"] else "facts/grades.json"), got)
    say(f"grade: {got['counts']}" + (f", acted {got['acted']}" if got["acted"] else ""))


def stage_audit(day: Path, date: str, ctx: Json) -> None:
    prompt = prompt_file("audit", date=date, facts=str(day / "facts"), root=str(ROOT), repo=REPO,
                         cycles=str(CYCLES))
    answer = ctx["claude"](prompt, model=AUDIT_MODEL, cwd=ROOT, tools=AUDIT_TOOLS, max_turns=80, timeout=3600,
                           cost_log=day / "cost.jsonl", stage="audit", budget_usd=15)
    if not answer["text"].strip().startswith("#") or len(answer["text"]) < 500:
        raise RuntimeError(f"the audit answered no report ({answer.get('error') or 'too short'})")
    (day / "audit.md").write_text(answer["text"].strip() + "\n")


def stage_synthesize(day: Path, date: str, ctx: Json) -> None:
    open_issues = ctx["gh"](["issue", "list", "--repo", REPO, "--state", "open", "--label", "evolve:cycle",
                             "--limit", "100", "--json", "number,title,labels"])
    prompt = prompt_file(
        "synthesize", date=date, audit=(day / "audit.md").read_text(),
        directive=(ROOT / "DIRECTIVE.md").read_text()[:12000],
        frozen=(ROOT / "evals" / "frozen.txt").read_text()[:6000],
        open_issues=open_issues.strip() or "[]",
        last_cycle=json.dumps(read_json(day / "facts" / "last_cycle.json", {}), indent=1)[:12000])
    answer = ctx["claude"](prompt, model=SYNTH_MODEL, cwd=day, tools=None, max_turns=2, timeout=900,
                           cost_log=day / "cost.jsonl", stage="synthesize", budget_usd=10)
    plan = last_json(answer["text"])
    if plan is None:
        (day / "synthesize.reply.md").write_text(answer["text"])
        raise RuntimeError("the synthesizer answered no plan (its reply is in synthesize.reply.md)")
    write_json(day / "plan.json", plan)


def stage_file(day: Path, date: str, ctx: Json) -> None:
    prev = read_json(day / "facts" / "last_cycle.json", {}) or {}
    partial_path = day / "filed.partial.json"
    filed = cycle_file.file_plan(read_json(day / "plan.json"), date, REPO, ROOT, STATE / "hands.db",
                                 prev if prev.get("cycle") else None, gh=ctx["gh"], dry_run=ctx["dry_run"],
                                 partial=read_json(partial_path), save=lambda part: write_json(partial_path, part))
    if ctx["dry_run"]:
        write_json(day / "filed.dry.json", filed)
        say(f"file (dry run): {len(filed['issues'])} issue(s) in filed.dry.json, "
            f"{len(filed['refused'])} refused, {len(filed['duplicates'])} duplicate(s)")
        return
    write_json(day / "filed.json", filed)
    say(f"file: issues {[i.get('number') for i in filed['issues']]}, tracking #{filed.get('tracking')}")


_CLAIM = re.compile(r"\b(?:i'?ll|i will|let me|i'?m|i am|can i|could i|may i)\b.{0,40}?"
                    r"\b(?:take|taking|work|working|pick|grab|do|handle|tackle)\b|\bclaim", re.IGNORECASE)


def _cycle_of(labels: set[Any]) -> str | None:
    for name in labels:
        m = re.fullmatch(r"cycle:(\d{4}-\d{2}-\d{2})", str(name or ""))
        if m:
            return m.group(1)
    return None


def _days_between(earlier: str, later: str) -> int | None:
    from datetime import date
    try:
        return (date.fromisoformat(later) - date.fromisoformat(earlier)).days
    except ValueError:
        return None


def claimable(issue: Json, now: float, me: str, today: str | None = None) -> str | None:
    """Why my agents must leave `issue` alone, or None when they may take it. `today` is
    the running cycle's date; with it, an issue labelled with its own cycle's date counts
    its claim window in cycles (CLAIM_SLACK_HOURS)."""
    labels = {l.get("name") for l in issue.get("labels") or []}
    if "evolve:frozen" in labels:
        return "frozen"
    if issue.get("assignees"):
        return "assigned"
    created = _iso(issue.get("createdAt"))
    window = CLAIM_HOURS["good first issue" if "good first issue" in labels else "default"]
    filed_in = _cycle_of(labels)
    cycles = _days_between(filed_in, today) if filed_in and today else None
    if cycles is not None:
        if created is None or cycles * 24 < window or now - created < (window - CLAIM_SLACK_HOURS) * 3600:
            return "in its claim window"
    elif created is None or now - created < window * 3600:
        return "in its claim window"
    for c in issue.get("comments") or []:
        who = (c.get("author") or {}).get("login", "")
        at = _iso(c.get("createdAt")) or 0
        if who and who != me and _CLAIM.search(c.get("body") or "") and now - at < CLAIM_DAYS * 86400:
            return f"claimed by a person"
    if issue.get("closedByPullRequestsReferences"):
        return "a pull request is linked"
    return None


def _iso(value: Any) -> float | None:
    if not value:
        return None
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def linked_prs(gh: Callable[[list[str]], str], n: int) -> list[int]:
    found = json.loads(gh(["pr", "list", "--repo", REPO, "--state", "open", "--search", f"#{n} in:body",
                           "--json", "number,body,headRefName"]) or "[]")
    pat = re.compile(rf"#{n}\b")
    return [p["number"] for p in found
            if pat.search(p.get("body") or "") or p.get("headRefName", "").startswith(f"teeny/evo-{n}-")]


def slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:40].rstrip("-") or "change"


def implement_one(issue: Json, day: Path, ctx: Json) -> Json:
    n = issue["number"]
    # The issue waited in the queue: a person may have claimed it since stage_implement chose it.
    fresh = json.loads(ctx["gh"](["issue", "view", str(n), "--repo", REPO, "--json",
                                  "title,body,comments,labels,assignees,createdAt,closedByPullRequestsReferences,state"]))
    if fresh.get("state") != "OPEN":
        return {"issue": n, "outcome": "no_pr", "why": "the issue is closed"}
    why = claimable({**fresh, "number": n}, ctx["now"], os.environ.get("GITHUB_USER", "tiny-terminal"),
                    ctx.get("date")) or (
        "a pull request is open" if linked_prs(ctx["gh"], n) else None)
    if why:
        return {"issue": n, "outcome": "no_pr", "why": why}
    branch = f"teeny/evo-{n}-{slug(issue['title'])}"
    wt = WORK.parent / f"brain-evo-{n}"
    git = lambda *a, cwd=WORK: subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True,  # noqa: E731
                                              timeout=600)
    git("fetch", "-q", "origin", "main")
    if wt.exists():
        git("worktree", "remove", "--force", str(wt))
    git("branch", "-D", branch)
    made = git("worktree", "add", "-b", branch, str(wt), "origin/main")
    if made.returncode != 0:
        return {"issue": n, "outcome": "error", "error": made.stderr[:300]}
    git("submodule", "update", "--init", "--recursive", "-q", cwd=wt)
    full = fresh
    prompt = prompt_file("implement", issue=str(n), repo=REPO, branch=branch, worktree=str(wt),
                         title=full.get("title", ""), body=(full.get("body") or "")[:12000],
                         comments=json.dumps([{"author": (c.get("author") or {}).get("login"),
                                               "body": (c.get("body") or "")[:2000]}
                                              for c in full.get("comments") or []])[:8000])
    answer = ctx["claude"](prompt, model=IMPL_MODEL, cwd=wt, tools=IMPL_TOOLS, max_turns=150, timeout=3600,
                           cost_log=day / "cost.jsonl", stage=f"implement:{n}", budget_usd=25)
    prs = json.loads(ctx["gh"](["pr", "list", "--repo", REPO, "--head", branch, "--state", "open",
                                "--json", "number,url"]) or "[]")
    git("worktree", "remove", "--force", str(wt))
    git("branch", "-D", branch)
    if prs:
        return {"issue": n, "outcome": "pr_opened", "pr": prs[0]["number"], "url": prs[0]["url"],
                "cost_usd": answer.get("cost_usd")}
    return {"issue": n, "outcome": "no_pr", "why": answer["text"][-600:], "cost_usd": answer.get("cost_usd")}


def stage_implement(day: Path, date: str, ctx: Json) -> None:
    gh = ctx["gh"]
    me = os.environ.get("GITHUB_USER", "tiny-terminal")
    issues = json.loads(gh(["issue", "list", "--repo", REPO, "--state", "open", "--label", "evolve:cycle",
                            "--limit", "100", "--json",
                            "number,title,labels,assignees,createdAt,comments,closedByPullRequestsReferences"])
                        or "[]")
    take, left = [], []
    for issue in sorted(issues, key=lambda i: i["number"]):
        why = claimable(issue, ctx["now"], me, ctx.get("date")) or ("a pull request is open" if linked_prs(gh, issue["number"])
                                                    else None)
        (left if why else take).append({"issue": issue["number"], "why": why} if why else issue)
    take = take[:IMPL_MAX]
    out: Json = {"cycle": date, "left": left, "dry_run": ctx["dry_run"]}
    if ctx["dry_run"]:
        out["would_take"] = [i["number"] for i in take]
        write_json(day / "implemented.dry.json", out)
        say(f"implement (dry run): would take {out['would_take']}")
        return
    with ThreadPoolExecutor(max_workers=max(1, IMPL_PARALLEL)) as pool:
        out["results"] = list(pool.map(lambda i: _safe_implement(i, day, ctx), take))
    write_json(day / "implemented.json", out)
    say(f"implement: {[(r['issue'], r['outcome']) for r in out['results']]}")


def _safe_implement(issue: Json, day: Path, ctx: Json) -> Json:
    try:
        return implement_one(issue, day, ctx)
    except Exception as exc:  # noqa: BLE001 - one issue failing must not lose the others
        return {"issue": issue["number"], "outcome": "error", "error": f"{type(exc).__name__}: {str(exc)[:300]}"}


STAGE_FNS = {"gather": stage_gather, "grade": stage_grade, "audit": stage_audit, "synthesize": stage_synthesize,
             "file": stage_file, "implement": stage_implement}


# --- the run --------------------------------------------------------------------

def run(date: str, only: str | None = None, dry_run: bool = False, claude: Claude = claude_run,
        gh: Callable[[list[str]], str] = cycle_file.gh_cli, now: float | None = None) -> Json:
    if (CYCLES / "STOP").exists():
        return {"ok": True, "skipped": "state/cycles/STOP is present"}
    day = CYCLES / date
    day.mkdir(parents=True, exist_ok=True)
    ctx = {"claude": claude, "gh": gh, "dry_run": dry_run, "now": time.time() if now is None else now, "date": date}
    done = []
    for stage in STAGES:
        if only and stage != only:
            continue
        if not only and (day / OUTPUT[stage]).exists():
            continue
        say(f"{stage}: start")
        try:
            STAGE_FNS[stage](day, date, ctx)
        except Exception as exc:  # noqa: BLE001 - recorded; the next run resumes here
            write_json(day / "error.json", {"stage": stage, "error": f"{type(exc).__name__}: {str(exc)[:500]}",
                                            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
            say(f"{stage}: failed: {exc}")
            return {"ok": False, "stage": stage, "error": str(exc)[:500], "done": done}
        done.append(stage)
    (day / "error.json").unlink(missing_ok=True)
    return {"ok": True, "cycle": date, "done": done}


def status() -> Json:
    days = sorted(d for d in CYCLES.iterdir() if d.is_dir()) if CYCLES.is_dir() else []
    if not days:
        return {"cycles": 0}
    day = days[-1]
    costs = [json.loads(l) for l in (day / "cost.jsonl").read_text().splitlines()] \
        if (day / "cost.jsonl").exists() else []
    return {"cycles": len(days), "latest": day.name,
            "stages": {s: (day / OUTPUT[s]).exists() for s in STAGES},
            "error": read_json(day / "error.json"),
            "cost_usd": round(sum(c.get("cost_usd") or 0 for c in costs), 2),
            "tracking": (read_json(day / "filed.json", {}) or {}).get("tracking"),
            "stopped": (CYCLES / "STOP").exists()}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="bin/cycle")
    verbs = parser.add_subparsers(dest="verb", required=True)
    r = verbs.add_parser("run")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--stage", choices=STAGES)
    r.add_argument("--date", default=time.strftime("%Y-%m-%d", time.gmtime()))
    verbs.add_parser("status")
    c = verbs.add_parser("check")
    c.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.verb == "status":
        print(json.dumps(status()))
        return 0
    if args.verb == "check":
        return check_main(args.dry_run)
    CYCLES.mkdir(parents=True, exist_ok=True)
    with (CYCLES / ".lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps({"ok": True, "kind": "busy"}))
            return 0
        result = run(args.date, args.stage, args.dry_run)
    if not args.dry_run:
        cycle_check.heartbeat(True, {k: result.get(k) for k in ("ok", "cycle", "done", "stage", "skipped")
                                     if result.get(k) is not None})
    print(json.dumps(result))
    return 0 if result.get("ok") else 1


def check_main(dry_run: bool) -> int:
    """bin/cycle check: one hourly harm check (cycle_check.check), one at a
    time (state/cycles/check/.lock), apart from the daily run's lock."""
    folder = CYCLES / "check"
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".lock").open("w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps({"ok": True, "kind": "busy"}))
            return 0
        try:
            result = cycle_check.check(dry=dry_run)
        except Exception as exc:  # noqa: BLE001 - said, and the heartbeat says it failed
            result = {"ok": False, "error": f"{type(exc).__name__}: {str(exc)[:300]}"}
            if not dry_run and not cycle_check.evolve.dry_run():
                cycle_check.heartbeat(False, result)
    print(json.dumps(result, default=str))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
