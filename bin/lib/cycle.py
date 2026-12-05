"""My evolve cycle (bin/cycle; docs/evolve.md, "The cycle").

Once a day, from the host:

  gather      facts/        read-only snapshots of my state (cycle_gather.py)
  grade       facts/grades.json
                            each pull request that closed a cycle issue, on its
                            issue's metric: worked, no-effect, hurt or too-early;
                            one that hurt its own goal is undone (cycle_check.py)
  audit       audit.md      one turn reviews everything that happened
  synthesize  plan.json     one short turn names the 4-5 things most worth improving
  file        filed.json    each becomes an open issue anyone may pick up (cycle_file.py)
  implement   implemented.json
                            earlier cycles' issues whose claim window passed with
                            nobody on them and no pull request open: each goes to
                            my mind's inbox as an ask (`hand_over_due`). With
                            CYCLE_IMPLEMENT=1 instead, one agent each, a pull
                            request from teeny/evo-<n>-<slug>

Each stage writes one file in state/cycles/<date>/; a run resumes at the first
stage whose file is missing. Every run leaves its heartbeat in
state/cycles/last.json, which the doctor reads (`cycle heartbeats`).

`bin/cycle check` is the hourly harm check over my own merges, code only
(cycle_check.py; its heartbeat is state/cycles/last-check.json).

The prompts are brain/cycle/*.md, mine to improve by pull request; this
runner, the privacy check and the tool fences are frozen (bin/).

Who answers (CYCLE_RUNNER):

  core    (the default) my own core, as bin/evolve's proposer did: each of
          the audit and the plan is one tool-less turn of the `planner` agent
          (brain/agents/planner.toml) through bin/ask, on a thread of its own,
          `cycle-<stage>-<date>-<id>`. The audit reads a compact rendering of
          facts/ in its message (cycle_gather.compact), cut to fit the core's
          64 KiB prompt screen. The cycle runs on the host and the core
          listens only inside the spine, so bin/ask is run there:
          `docker compose -f <root>/deploy/compose.yaml exec -T spine bin/ask`
          (CYCLE_ASK replaces that command; inside a container it is bin/ask)
  claude  Claude Code, as before: a read-only audit with tools, an Opus plan

A stage with tools (implement) always runs on Claude Code.

The audit is private and never leaves the box. Only what cycle_file.py lets
through is published."""

from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import uuid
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
# Where the cycles are kept; bin/cycle-compare points one run at a scratch folder.
CYCLES = Path(os.environ.get("CYCLE_DIR") or STATE / "cycles")
PROMPTS = Path(os.environ.get("CYCLE_PROMPTS", ROOT / "brain" / "cycle"))
REPO = os.environ.get("CYCLE_REPO", "tiny-terminal/brain")
WORK = Path(os.environ.get("CYCLE_WORK", Path.home() / "work" / "brain"))

AUDIT_MODEL = os.environ.get("CYCLE_AUDIT_MODEL", "claude-sonnet-5-5")
SYNTH_MODEL = os.environ.get("CYCLE_SYNTH_MODEL", "claude-opus-5-5")
IMPL_MODEL = os.environ.get("CYCLE_IMPL_MODEL", "claude-opus-5-5")
RUNNERS = ("core", "claude")
#: The tool-less agent the core runner asks (brain/agents/planner.toml).
CORE_AGENT = os.environ.get("CYCLE_CORE_AGENT", "planner")
#: A model for the core's turns (bin/ask --model); empty: the agent's own.
CORE_MODEL = os.environ.get("CYCLE_CORE_MODEL", "")
#: The core holds a prompt over 64 KiB unread (`input.oversized`); this
#: leaves headroom for what bin/ask wraps it in (evolve.MAX_PROPOSER_PROMPT_BYTES).
CORE_PROMPT_BYTES = 60 * 1024
CORE_RETRY_SECS = int(os.environ.get("CYCLE_CORE_RETRY_SECS", "30"))
#: How many times a tool-less turn that hangs is asked, in all. The stage's
#: time is split between the tries, so a stalled answer costs one share of it,
#: not the whole run, and a stage never takes longer than it did with one try.
MODEL_TRIES = max(1, int(os.environ.get("CYCLE_MODEL_TRIES", "2")))
#: The whole system prompt of a tool-less Claude Code turn, in place of
#: Claude Code's own: the turn answers from its message alone.
TOOLLESS_SYSTEM = ("You answer in a single message, from what the message gives you. You have no tools: you cannot "
                   "read files, list folders or run commands, and nothing you write is run. Do exactly what the "
                   "message asks, in the format it asks for.")
#: Claude Code's own stall watchdog: a response stream that sends nothing for
#: this long is dropped and asked again. 0 leaves it off.
STREAM_IDLE_MS = int(os.environ.get("CYCLE_STREAM_IDLE_MS", "120000"))
SCREEN_REFUSAL = re.compile(r"prompt flagged for security review|prompt blocked by security policy", re.I)
#: What each new evidence section of the plan's message is clipped to.
CLIP = {"findings": 8000, "learnings": 6000, "tried_before": 8000}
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
    Answers {text, cost_usd, turns, ok}; the cost goes to cost.jsonl.

    Its events stream as they come to <stage>.stream.jsonl beside cost.jsonl,
    each try after a `cycle_try` line, so a turn that hangs still shows how
    far it got: on 2026-12-04 three synthesize turns ran out their 900
    seconds and left nothing to say where they stopped. Claude Code's stall
    watchdog is on (STREAM_IDLE_MS) unless the environment already sets it."""
    cmd = ["claude", "-p", "--output-format", "stream-json", "--verbose", "--model", model,
           "--max-turns", str(max_turns), "--no-session-persistence", "--disallowedTools", *denied()]
    if tools is None:
        # No tools, and none of Claude Code's coding-agent setup either: its
        # own system prompt, and the checkout's CLAUDE.md (AGENTS.md), tell
        # the model it works in a repository. On 2026-12-06 the plan's turn
        # wrote 484 tool calls as plain text, none of which could run, before
        # it answered.
        cmd += ["--tools", "", "--system-prompt", TOOLLESS_SYSTEM, "--safe-mode"]
    else:
        cmd += ["--allowedTools", *tools, "--permission-mode", "dontAsk" if stage == "audit" else "acceptEdits"]
    if budget_usd:
        cmd += ["--max-budget-usd", str(budget_usd)]
    env = dict(os.environ)
    if STREAM_IDLE_MS > 0:
        env.setdefault("CLAUDE_ENABLE_STREAM_WATCHDOG", "1")
        env.setdefault("CLAUDE_STREAM_IDLE_TIMEOUT_MS", str(STREAM_IDLE_MS))
    stream = cost_log.parent / f"{re.sub(r'[^A-Za-z0-9_.-]', '-', stage)}.stream.jsonl"
    started = time.time()
    with stream.open("ab") as fh:
        fh.write((json.dumps({"type": "cycle_try", "stage": stage, "model": model, "timeout": timeout,
                              "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started))}) + "\n").encode())
        fh.flush()
        begin = fh.tell()
        try:
            out = subprocess.run(cmd, input=prompt.encode("utf-8"), cwd=cwd, stdout=fh, stderr=subprocess.PIPE,
                                 timeout=timeout, env=env)
        except subprocess.TimeoutExpired:
            out = None
    with stream.open("rb") as fh:
        fh.seek(begin)
        events = [e for e in map(_event, fh.read().decode("utf-8", "replace").splitlines()) if e]
    result = next((e for e in reversed(events) if e.get("type") == "result"), {})
    answer = {"ok": bool(out and out.returncode == 0 and result and not result.get("is_error")),
              "text": result.get("result") or "", "cost_usd": result.get("total_cost_usd"),
              "turns": result.get("num_turns"), "seconds": round(time.time() - started),
              "error": None if out else "timeout", "events": len(events)}
    if out and out.returncode != 0:
        answer["error"] = (out.stderr.decode("utf-8", "replace") or result.get("subtype") or "")[:300]
    with cost_log.open("a") as fh:
        fh.write(json.dumps({"stage": stage, "runner": "claude", "model": model,
                             **{k: answer[k] for k in ("ok", "cost_usd", "turns", "seconds", "error", "events")}})
                 + "\n")
    return answer


def _event(line: str) -> Json | None:
    try:
        event = json.loads(line)
    except ValueError:
        return None
    return event if isinstance(event, dict) else None


def runner_name() -> str:
    """CYCLE_RUNNER: `core` (the default) or `claude`."""
    name = (os.environ.get("CYCLE_RUNNER") or "core").strip().lower()
    if name not in RUNNERS:
        raise RuntimeError(f"CYCLE_RUNNER is one of {', '.join(RUNNERS)}, not {name!r}")
    return name


def model_run(prompt: str, **kw: Any) -> Json:
    """One stage's turn on the runner CYCLE_RUNNER names. A turn with tools
    runs on Claude Code whatever it says: the core runner is tool-less.

    A tool-less turn whose time runs out is asked again, MODEL_TRIES in all,
    each try given an equal share of the stage's time. A turn with tools is
    never asked twice: it may already have acted."""
    run = claude_run if runner_name() == "claude" or kw.get("tools") is not None else core_run
    tries = MODEL_TRIES if kw.get("tools") is None else 1
    share = {**kw, "timeout": max(1, kw["timeout"] // tries)} if "timeout" in kw else kw
    for n in range(1, tries + 1):
        answer = run(prompt, **share)
        if answer.get("error") != "timeout" or n == tries:
            return answer
        say(f"{kw.get('stage')}: no answer in {share['timeout']}s; asking again ({n + 1} of {tries})")
    return answer


def ask_command() -> list[str]:
    """How to run bin/ask: CYCLE_ASK; inside a container, the checkout's own;
    on the host, inside the spine, where the core listens (its port is not
    published to the host, so the host's bin/ask finds nothing at
    state/core.url)."""
    if os.environ.get("CYCLE_ASK", "").strip():
        return shlex.split(os.environ["CYCLE_ASK"])
    if Path("/.dockerenv").exists():
        return [str(ROOT / "bin" / "ask")]
    return ["docker", "compose", "-f", str(ROOT / "deploy" / "compose.yaml"), "exec", "-T", "spine", "bin/ask"]


def core_cost(started: float, ended: float, agent: str) -> Json:
    """What the core's cost ledger (state/openclaw/cost.jsonl) filed while
    the turn ran. Rows under AGENT are this turn's own. With the model meter
    on, every call is filed as `metered`, whoever made it: then the turn's
    cost is unknown and `window_usd` is everything the box spent meanwhile,
    an upper bound."""
    path = STATE / "openclaw" / "cost.jsonl"
    try:
        with path.open("rb") as fh:
            fh.seek(max(0, path.stat().st_size - 512 * 1024))
            lines = fh.read().decode("utf-8", "ignore").splitlines()
    except OSError:
        return {}
    own, other = [], []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("ts"), (int, float)) \
                and started * 1000 <= row["ts"] <= ended * 1000 + 5000:
            (own if row.get("agent") == agent else other).append(row)
    if own:
        models = sorted({str(r["model"]) for r in own if r.get("model")})
        return {"cost_usd": round(sum(r.get("costUsd") or 0 for r in own), 6), "model": ",".join(models) or None}
    if other:
        return {"window_usd": round(sum(r.get("costUsd") or 0 for r in other), 6), "window_calls": len(other)}
    return {}


def core_run(prompt: str, *, stage: str, cost_log: Path, timeout: int, tools: list[str] | None = None,
             **_claude_only: Any) -> Json:
    """One tool-less turn of CORE_AGENT on my core (bin/ask), on a thread of
    its own, answered like claude_run: {ok, text, cost_usd, turns, seconds,
    error}. A failed turn is asked once more, CORE_RETRY_SECS later, unless
    the core's prompt screen held it (the same message would be held again).
    A message over CORE_PROMPT_BYTES is never sent. The row in cost.jsonl
    names the runner, the agent and the model."""
    if tools is not None:
        raise ValueError("the core runner is tool-less")
    date = cost_log.parent.name
    argv = [*ask_command(), "--agent", CORE_AGENT, "--thread", f"cycle-{stage}-{date}-{uuid.uuid4().hex[:6]}"]
    if CORE_MODEL:
        argv += ["--model", CORE_MODEL]
    size = len(prompt.encode("utf-8"))
    started = time.time()
    text, error, tries = "", None, 0
    if size > CORE_PROMPT_BYTES:
        error = f"the message is {size} bytes, over the core's {CORE_PROMPT_BYTES}: not sent"
    while error is None and tries < 2:
        tries += 1
        try:
            done = subprocess.run(argv, input=prompt, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            error = "timeout"
            break
        except OSError as exc:
            error = f"bin/ask could not start: {exc}"[:300]
            break
        if done.returncode == 0 and done.stdout.strip():
            text = done.stdout.strip()
            break
        said = (done.stderr.strip() or "empty answer")[-300:]
        if SCREEN_REFUSAL.search(done.stderr) or tries == 2:
            error = said
            break
        say(f"{stage}: the core's turn failed ({said[-160:]}); asking once more")
        time.sleep(CORE_RETRY_SECS)
    ended = time.time()
    cost = core_cost(started, ended, CORE_AGENT)
    answer = {"ok": bool(text) and error is None, "text": text, "cost_usd": cost.get("cost_usd"), "turns": tries,
              "seconds": round(ended - started), "error": error}
    with cost_log.open("a") as fh:
        fh.write(json.dumps({"stage": stage, "runner": "core", "agent": CORE_AGENT,
                             "model": CORE_MODEL or cost.get("model") or "the agent's own",
                             **{k: answer[k] for k in ("ok", "cost_usd", "turns", "seconds", "error")},
                             "bytes": size, **{k: cost[k] for k in ("window_usd", "window_calls") if k in cost}})
                 + "\n")
    return answer


_RUNNER_BLOCK = re.compile(r"<!-- runner:(\w+) -->\n?(.*?)<!-- /runner -->\n?", re.DOTALL)


def prompt_file(name: str, runner: str | None = None, **values: str) -> str:
    """brain/cycle/NAME.md with its {{placeholders}} filled. A block between
    `<!-- runner:R -->` and `<!-- /runner -->` is kept only when RUNNER is R
    (with no RUNNER, under CYCLE_RUNNER)."""
    runner = runner or runner_name()
    text = _RUNNER_BLOCK.sub(lambda m: m.group(2) if m.group(1) == runner else "", (PROMPTS / f"{name}.md").read_text())
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    return text


def clip_json(value: Any, limit: int) -> str:
    """VALUE as JSON of at most LIMIT bytes, its longest lists cut first."""
    return cycle_gather._fit(value, limit)


def fit_inputs(values: dict[str, str], fixed: int, budget: int, keep: tuple[str, ...]) -> dict[str, str]:
    """VALUES cut until FIXED plus their bytes is at most BUDGET: the largest
    value not in KEEP loses a fifth at a time."""
    values = dict(values)
    size = lambda v: len(v.encode("utf-8"))  # noqa: E731
    while fixed + sum(size(v) for v in values.values()) > budget:
        cuttable = [k for k in values if k not in keep and size(values[k]) > 200]
        if not cuttable:
            break
        k = max(cuttable, key=lambda k: size(values[k]))
        raw = values[k].encode("utf-8")
        values[k] = raw[: len(raw) * 4 // 5].decode("utf-8", "ignore") + " …(cut to fit)"
    return values


def directive_head(text: str, limit: int = 6000) -> str:
    """DIRECTIVE.md up to the heading after `## The test`: what the tool-less
    audit grades progress against (Claude Code's reads the whole file)."""
    at = text.find("\n## The test")
    end = text.find("\n## ", at + 1) if at >= 0 else -1
    return (text[:end] if end > 0 else text)[:limit].strip()


def unfence(text: str) -> str:
    """A reply wrapped whole in one ``` fence, unwrapped."""
    m = re.fullmatch(r"\s*```[a-zA-Z]*\n(.*)\n```\s*", text, re.DOTALL)
    return m.group(1) if m else text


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
    """Claude Code reads facts/ with its read-only tools. My core's turn has
    none: facts/ is in its message, compacted to what the screen lets in."""
    runner = ctx.get("runner") or runner_name()
    values = {"date": date, "facts": str(day / "facts"), "root": str(ROOT), "repo": REPO, "cycles": str(CYCLES)}
    if runner == "core":
        values["directive"] = directive_head((ROOT / "DIRECTIVE.md").read_text())
        fixed = len(prompt_file("audit", runner, **values, facts_inline="").encode("utf-8"))
        facts = cycle_gather.compact(day / "facts", CORE_PROMPT_BYTES - fixed - 512)
        prompt = prompt_file("audit", runner, **values, facts_inline=facts)
        answer = ctx["claude"](prompt, model=AUDIT_MODEL, cwd=ROOT, tools=None, max_turns=2, timeout=1200,
                               cost_log=day / "cost.jsonl", stage="audit")
    else:
        prompt = prompt_file("audit", runner, **values, facts_inline="")
        answer = ctx["claude"](prompt, model=AUDIT_MODEL, cwd=ROOT, tools=AUDIT_TOOLS, max_turns=80, timeout=3600,
                               cost_log=day / "cost.jsonl", stage="audit", budget_usd=15)
    text = unfence(answer["text"]).strip()
    if not text.startswith("#") or len(text) < 500:
        raise RuntimeError(f"the audit answered no report ({answer.get('error') or 'too short'})")
    (day / "audit.md").write_text(text + "\n")


def stage_synthesize(day: Path, date: str, ctx: Json) -> None:
    runner = ctx.get("runner") or runner_name()
    open_issues = ctx["gh"](["issue", "list", "--repo", REPO, "--state", "open", "--label", "evolve:cycle",
                             "--limit", "100", "--json", "number,title,labels"])
    facts = day / "facts"
    values = {
        "audit": (day / "audit.md").read_text(),
        "directive": (ROOT / "DIRECTIVE.md").read_text()[:12000],
        "frozen": (ROOT / "evals" / "frozen.txt").read_text()[:6000],
        "open_issues": open_issues.strip() or "[]",
        "last_cycle": json.dumps(read_json(facts / "last_cycle.json", {}), indent=1)[:12000],
        **{name: clip_json(read_json(facts / f"{name}.json", {"missing": f"facts/{name}.json did not load"}), limit)
           for name, limit in CLIP.items()},
    }
    if runner == "core":
        fixed = len(prompt_file("synthesize", runner, date=date, **{k: "" for k in values}).encode("utf-8"))
        values = fit_inputs(values, fixed, CORE_PROMPT_BYTES - 512, keep=("audit",))
    prompt = prompt_file("synthesize", runner, date=date, **values)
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
    plan, partial = read_json(day / "plan.json"), read_json(partial_path)
    filed = cycle_file.file_plan(plan, date, REPO, ROOT, STATE / "hands.db",
                                 prev if prev.get("cycle") else None, gh=ctx["gh"], dry_run=ctx["dry_run"],
                                 partial=partial, save=lambda part: write_json(partial_path, part))
    # My mind hears of each issue only after its claim window (stage_implement, hand_over_due).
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


def claimable(issue: Json, now: float, me: str, today: str | None = None, window: bool = True) -> str | None:
    """Why my agents must leave `issue` alone, or None when they may take it. `today` is
    the running cycle's date; with it, an issue labelled with its own cycle's date counts
    its claim window in cycles (CLAIM_SLACK_HOURS). `window=False` asks only whether
    someone has it: for an issue already handed to my mind."""
    labels = {l.get("name") for l in issue.get("labels") or []}
    if "evolve:frozen" in labels:
        return "frozen"
    if issue.get("assignees"):
        return "assigned"
    created = _iso(issue.get("createdAt"))
    hours = CLAIM_HOURS["good first issue" if "good first issue" in labels else "default"]
    filed_in = _cycle_of(labels)
    cycles = _days_between(filed_in, today) if filed_in and today else None
    if not window:
        pass  # handed already: only whether someone has it since
    elif cycles is not None:
        if created is None or cycles * 24 < hours or now - created < (hours - CLAIM_SLACK_HOURS) * 3600:
            return "in its claim window"
    elif created is None or now - created < hours * 3600:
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


def implementing() -> bool:
    """CYCLE_IMPLEMENT=1 turns the implement stage on. Off by default since
    2026-12-03: my mind is the builder now, and picks up what the cycle files
    like anyone else."""
    return os.environ.get("CYCLE_IMPLEMENT", "0").strip() == "1"


def open_cycle_issues(gh: Callable[[list[str]], str]) -> list[Json]:
    return json.loads(gh(["issue", "list", "--repo", REPO, "--state", "open", "--label", "evolve:cycle",
                          "--limit", "100", "--json",
                          "number,title,labels,assignees,createdAt,comments,closedByPullRequestsReferences"])
                      or "[]")


def hand_over_due(date: str, ctx: Json) -> Json:
    """Hands my mind each open cycle issue whose claim window has passed with
    nobody on it: not assigned, not claimed in a comment, no pull request
    linked or open that names it. Until then it is anyone's, and my agents
    stay off it (the issue says so). Each goes once (cycle_file.hand_over);
    a frozen one goes draft-only. The brief is the issue's item in its own
    cycle's plan.json (state/cycles/<cycle>/)."""
    gh, me = ctx["gh"], os.environ.get("GITHUB_USER", "tiny-terminal")
    layers = ctx.get("layers") or cycle_file.Layers(ROOT, STATE / "hands.db")
    out: Json = {"cycle": date, "dry_run": ctx["dry_run"], "handed": [], "left": []}
    for issue in sorted(open_cycle_issues(gh), key=lambda i: i["number"]):
        n = issue["number"]
        labels = [l for l in issue.get("labels") or [] if l.get("name") != "evolve:frozen"]
        found = layers.handed(n)
        if found:
            # Handed, not built yet: a person who took it since keeps it, and my mind lets go.
            if found[1] in ("pending", "picked"):
                taken = claimable({**issue, "labels": labels}, ctx["now"], me, date, window=False) or (
                    "a pull request is open" if linked_prs(gh, n) else None)
                if taken:
                    gone = {"issue": n, "ask": found[0], "withdrawn": taken}
                    if not ctx["dry_run"]:
                        layers.withdraw(found[0], f"a person took #{n} after it was handed over ({taken}): "
                                                  "theirs to build, not mine")
                    out.setdefault("withdrawn", []).append(gone)
            continue
        why = claimable({**issue, "labels": labels}, ctx["now"], me, date) or (
            "a pull request is open" if linked_prs(gh, n) else None)
        filed_in = _cycle_of({l.get("name") for l in labels})
        if not why:
            plan = read_json(CYCLES / filed_in / "plan.json") if filed_in else None
            record = next((r for r in (read_json(CYCLES / filed_in / "filed.json", {}) or {}).get("issues", [])
                           if r.get("number") == n), None) if filed_in else None
            why = None if plan and record else "its cycle's plan.json or filed.json is gone"
        if why:
            out["left"].append({"issue": n, "why": why})
            continue
        out["handed"] += cycle_file.hand_over({"issues": [record]}, plan, REPO, layers, dry_run=ctx["dry_run"])
    return out


def stage_implement(day: Path, date: str, ctx: Json) -> None:
    if not implementing():
        out: Json = {"cycle": date, "off": "CYCLE_IMPLEMENT is not 1: my mind builds what the cycle files",
                     "dry_run": ctx["dry_run"]}
        if cycle_file.to_mind_on():
            out.update(hand_over_due(date, ctx))
        write_json(day / ("implemented.dry.json" if ctx["dry_run"] else "implemented.json"), out)
        new = [h for h in out.get("handed", []) if h.get("ask") or h.get("would_hand")]
        say(f"implement: off (CYCLE_IMPLEMENT=1 turns it on); to my mind: {[h['issue'] for h in new]}, "
            f"{len(out.get('left', []))} still waiting")
        return
    gh = ctx["gh"]
    me = os.environ.get("GITHUB_USER", "tiny-terminal")
    issues = open_cycle_issues(gh)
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

def run(date: str, only: str | None = None, dry_run: bool = False, claude: Claude = model_run,
        gh: Callable[[list[str]], str] = cycle_file.gh_cli, now: float | None = None) -> Json:
    if (CYCLES / "STOP").exists():
        return {"ok": True, "skipped": "state/cycles/STOP is present"}
    day = CYCLES / date
    day.mkdir(parents=True, exist_ok=True)
    ctx = {"claude": claude, "gh": gh, "dry_run": dry_run, "now": time.time() if now is None else now, "date": date,
           "runner": runner_name()}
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


def hand_over_hourly(dry_run: bool, gh: Callable[[list[str]], str] = cycle_file.gh_cli,
                     now: float | None = None) -> Json:
    """The hand-over of the daily run's implement stage (`hand_over_due`), each
    hour too: an issue goes to my mind within the hour its claim window ends,
    and an ask a person took since is withdrawn before my mind builds it. Its
    failure is said, never the harm check's."""
    if not cycle_file.to_mind_on():
        return {"off": "CYCLE_TO_MIND=0"}
    now = time.time() if now is None else now
    date = time.strftime("%Y-%m-%d", time.gmtime(now))
    try:
        out = hand_over_due(date, {"gh": gh, "now": now, "dry_run": dry_run})
    except Exception as exc:  # noqa: BLE001 - said in the check's answer; the next hour tries again
        return {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}
    return {"handed": [h["issue"] for h in out["handed"] if h.get("ask") or h.get("would_hand")],
            "withdrawn": [w["issue"] for w in out.get("withdrawn", [])], "waiting": len(out["left"])}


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
        result["to_mind"] = hand_over_hourly(dry_run)
    print(json.dumps(result, default=str))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
