"""Stage 0 of my evolve cycle (bin/cycle; docs/evolve.md, "The cycle"):
read-only snapshots of what happened, for the auditor to start from.

Every section is independent: one that fails records its error and the rest
go on, because an audit with a hole in it is still worth more than none.
Nothing here writes anywhere but the cycle's own facts/ directory. SQLite is
opened read-only (`mode=ro`), the hands are run only on their read verbs, and
`gh` only lists.

The snapshots are summaries, not dumps: the auditor has read-only tools of
its own and digs where a number looks wrong (sources.md tells it where)."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

Json = dict[str, Any]

REPO = os.environ.get("CYCLE_REPO", "tiny-terminal/brain")
HOURS = 48


def ro(path: Path) -> sqlite3.Connection:
    """A read-only connection; it never creates the file."""
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)


def run(cmd: list[str], cwd: Path | None = None, timeout: int = 120) -> str:
    out = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    if out.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd[:3])} exited {out.returncode}: {out.stderr.strip()[:300]}")
    return out.stdout


def run_json(cmd: list[str], cwd: Path | None = None, timeout: int = 120) -> Any:
    return json.loads(run(cmd, cwd=cwd, timeout=timeout) or "null")


def cron(state: Path, now: float) -> Json:
    """Every cron job's runs in the last HOURS: how many, how many failed, the
    newest error."""
    db = state / "openclaw" / "state" / "openclaw.sqlite"
    since = int((now - HOURS * 3600) * 1000)
    with ro(db) as con:
        names = dict(con.execute("SELECT job_id, name FROM cron_jobs").fetchall())
        rows = con.execute(
            "SELECT job_id, status, error_text, started_at_ms FROM cron_run_receipts "
            "WHERE started_at_ms >= ? ORDER BY started_at_ms", (since,)).fetchall()
    jobs: dict[str, Json] = {}
    for job_id, status, error, _ in rows:
        job = jobs.setdefault(names.get(job_id, job_id), {"runs": 0, "failed": 0, "last_error": None})
        job["runs"] += 1
        if status not in ("ok", "skipped"):
            job["failed"] += 1
            job["last_error"] = (error or status or "")[:300]
    failing = {k: v for k, v in jobs.items() if v["failed"]}
    return {"hours": HOURS, "jobs": len(jobs), "runs": len(rows),
            "failed_runs": sum(v["failed"] for v in jobs.values()),
            "failing": dict(sorted(failing.items(), key=lambda kv: -kv[1]["failed"]))}


def mind(state: Path, now: float) -> Json:
    """My mind's wakes in the last HOURS: per session, the model, how many
    events and tool calls, and the errors it hit."""
    db = state / "openclaw" / "agents" / "mind" / "agent" / "openclaw-agent.sqlite"
    since = now - HOURS * 3600
    sessions: dict[str, Json] = {}
    with ro(db) as con:
        rows = con.execute(
            "SELECT session_id, event_json, created_at FROM transcript_events "
            "WHERE event_json IS NOT NULL ORDER BY session_id, seq").fetchall()
    for sid, raw, created in rows:
        at = _epoch(created)
        if at is not None and at < since:
            continue
        try:
            event = json.loads(raw)
        except (TypeError, ValueError):
            continue
        s = sessions.setdefault(sid, {"events": 0, "tool_calls": 0, "errors": 0, "models": set(),
                                      "first": created, "last": created})
        s["events"] += 1
        s["last"] = created
        blob = json.dumps(event)[:20000]
        model = _find(event, "model")
        if isinstance(model, str):
            s["models"].add(model)
        s["tool_calls"] += blob.count('"toolCall"') + blob.count('"tool_use"')
        if '"isError": true' in blob or '"is_error": true' in blob:
            s["errors"] += 1
    wakes = [{"session": sid[:12], **{k: (sorted(v) if isinstance(v, set) else v) for k, v in s.items()}}
             for sid, s in sessions.items()]
    return {"hours": HOURS, "wakes": len(wakes), "sessions": wakes[-40:]}


def _epoch(value: Any) -> float | None:
    if isinstance(value, (int, float)):
        return value / 1000 if value > 1e11 else float(value)
    if isinstance(value, str):
        try:
            from datetime import datetime
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return None
    return None


def _find(obj: Any, key: str, depth: int = 0) -> Any:
    if depth > 4:
        return None
    if isinstance(obj, dict):
        if key in obj and isinstance(obj[key], str):
            return obj[key]
        for value in obj.values():
            found = _find(value, key, depth + 1)
            if found:
                return found
    elif isinstance(obj, list):
        for value in obj[:20]:
            found = _find(value, key, depth + 1)
            if found:
                return found
    return None


def writes(state: Path, now: float) -> Json:
    """What my hands wrote in the last HOURS, by table and status (posts,
    comments, dispatches, DMs). Only counts: no text."""
    since = now - HOURS * 3600
    out: Json = {"hours": HOURS}
    with ro(state / "hands.db") as con:
        tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        for table in sorted(tables):
            if not table.startswith(("moltbook_", "x_", "reddit_", "mail_", "guard_", "stats")):
                continue
            cols = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
            when = next((c for c in ("created_at", "sent_at", "at", "posted_at", "updated_at") if c in cols), None)
            if when is None or "status" not in cols:
                continue
            try:
                rows = con.execute(
                    f"SELECT status, count(*) FROM {table} WHERE {when} >= ? GROUP BY status",
                    (since,)).fetchall()
            except sqlite3.Error:
                continue
            if rows:
                out[table] = dict(rows)
    return out


def tail(path: Path, lines: int) -> str:
    try:
        return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])
    except OSError as exc:
        return f"(unreadable: {exc})"


def notes(state: Path, now: float) -> Json:
    home = state / "home" / "notes"
    inbox = sorted((home / "inbox").glob("*.md"), key=lambda p: p.stat().st_mtime)[-15:] \
        if (home / "inbox").is_dir() else []
    return {"journal_tail": tail(home / "JOURNAL.md", 120),
            "inbox": [{"file": p.name, "age_h": round((now - p.stat().st_mtime) / 3600, 1),
                       "head": tail(p, 15)} for p in inbox]}


def github(now: float) -> Json:
    since = time.strftime("%Y-%m-%d", time.gmtime(now - HOURS * 3600))
    fields = "number,title,author,labels,createdAt,updatedAt"
    return {
        "open_issues": run_json(["gh", "issue", "list", "--repo", REPO, "--state", "open", "--limit", "60",
                                 "--json", fields + ",assignees"]),
        "open_prs": run_json(["gh", "pr", "list", "--repo", REPO, "--state", "open", "--limit", "40",
                              "--json", fields + ",headRefName,statusCheckRollup"]),
        "merged_prs": run_json(["gh", "pr", "list", "--repo", REPO, "--state", "merged", "--limit", "60",
                                "--search", f"merged:>={since}", "--json", "number,title,author,mergedAt,headRefName"]),
    }


def last_cycle(cycles: Path, today: str) -> Json:
    """The newest earlier cycle: what it filed, and where each issue stands now."""
    earlier = sorted(d for d in cycles.iterdir() if d.is_dir() and d.name < today and (d / "filed.json").exists()) \
        if cycles.is_dir() else []
    if not earlier:
        return {"cycle": None}
    prev = earlier[-1]
    filed = json.loads((prev / "filed.json").read_text())
    issues = []
    for item in filed.get("issues", []):
        n = item.get("number")
        if not n:
            continue
        try:
            now = run_json(["gh", "issue", "view", str(n), "--repo", REPO, "--json",
                            "state,stateReason,closedAt,assignees,comments,closedByPullRequestsReferences"])
        except Exception as exc:  # noqa: BLE001 - one issue gone must not lose the rest
            now = {"error": str(exc)[:200]}
        prs = [{"number": p.get("number"), "url": p.get("url")}
               for p in (now.get("closedByPullRequestsReferences") or [])]
        issues.append({**item, "state": now.get("state"), "reason": now.get("stateReason"),
                       "closed_at": now.get("closedAt"), "prs": prs,
                       "assignees": [a.get("login") for a in now.get("assignees") or []],
                       "comments": len(now.get("comments") or [])})
    return {"cycle": prev.name, "tracking": filed.get("tracking"), "issues": issues}


SOURCES = """# Where to look (all read-only)

Paths are relative to the live checkout ({root}).

- state/openclaw/state/openclaw.sqlite: cron_jobs (name, job_id), cron_run_receipts (job_id, status, error_text, started_at_ms)
- state/openclaw/agents/mind/agent/openclaw-agent.sqlite: transcript_events (session_id, seq, event_json, created_at): my mind's wakes
- state/hands.db: what my hands did (moltbook_*, x_*, stats, people_promises, ...). Counts and statuses; never quote a person's words in public
- state/home/notes/: my mind's notes (JOURNAL.md, TASKS.md, LEARNINGS.md, inbox/)
- state/evolve/: the old generation loop (archive.jsonl, evolve.log, watch.log, halts.jsonl)
- state/doctor.json: the doctor's last verdict; state/doctor-failures.jsonl
- state/cycles/: earlier cycles (audit.md, plan.json, filed.json, implemented.json)
- DIRECTIVE.md, brain/SOUL.md, docs/: what I am trying to be
- `gh issue list/view`, `gh pr list/view` on {repo}
"""


def gather(root: Path, state: Path, out: Path, today: str, now: float | None = None,
           sections: dict[str, Callable[[], Any]] | None = None) -> Json:
    """Writes facts/<section>.json and facts/sources.md; answers the index."""
    now = time.time() if now is None else now
    out.mkdir(parents=True, exist_ok=True)
    hands = lambda *a: run_json([str(root / "hands" / a[0]), *a[1:]], cwd=root)  # noqa: E731
    sections = sections if sections is not None else {
        "doctor": lambda: json.loads((state / "doctor.json").read_text()),
        "cron": lambda: cron(state, now),
        "mind": lambda: mind(state, now),
        "writes": lambda: writes(state, now),
        "notes": lambda: notes(state, now),
        "stats": lambda: hands("stats", "report"),
        "goals": lambda: hands("goals", "list"),
        "evolve": lambda: run_json([str(root / "bin" / "evolve"), "status"], cwd=root, timeout=180),
        "github": lambda: github(now),
        "last_cycle": lambda: last_cycle(state / "cycles", today),
    }
    index: Json = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "sections": {}}
    for name, fn in sections.items():
        try:
            data = fn()
            (out / f"{name}.json").write_text(json.dumps(data, indent=1, default=str))
            index["sections"][name] = "ok"
        except Exception as exc:  # noqa: BLE001 - one source down must not stop the audit
            index["sections"][name] = f"error: {type(exc).__name__}: {str(exc)[:200]}"
    (out / "sources.md").write_text(SOURCES.format(root=root, repo=REPO))
    (out / "index.json").write_text(json.dumps(index, indent=1))
    return index
