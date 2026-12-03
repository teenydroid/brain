"""Stage 0 of my evolve cycle (bin/cycle; docs/evolve.md, "The cycle"):
read-only snapshots of what happened, for the auditor to start from.

Every section is independent: one that fails records its error and the rest
go on, because an audit with a hole in it is still worth more than none.
Nothing here writes anywhere but the cycle's own facts/ directory. SQLite is
opened read-only (`mode=ro`), the hands are run only on their read verbs, and
`gh` only lists.

The snapshots are summaries, not dumps: the auditor (with Claude Code's
read-only tools) digs where a number looks wrong (sources.md tells it where).
On my own core the audit has no tools, and reads `compact()` of these files.

Four sections carry the evidence my old generation loop (bin/evolve) drew
from, through its own code, so the cycle reads what it read:

  findings      evolve_findings.draw: failed bin/act runs per playbook,
                refusals per playbook or beat verb and rule, guard holds per
                surface and category, and what drew people on X. Each keeps
                its own check and count: the count is a ready baseline
  evidence      evolve_evidence.outcomes (X and Moltbook results, followers,
                holds by reason, my asks and what became of them, failing
                jobs), plus the asks waiting on a person, my open
                workarounds and the guard holds still pending
                (operator_digest's queues). Not `outside`: other people's
                titles stay out of the cycle
  learnings     the open items of brain/MEMORY.md (what I decided, promised,
                am in the middle of), read by evolve's own parser and
                standing, so one evolve already settled is not here
  tried_before  what already failed: every earlier cycle's issues with the
                verdict a later cycle gave them, and evolve's archive
                (rejected, regressed, parked, lost, and merged changes whose
                own check came back `no-effect` or `hurt`)

Counts, ids and my own short text only: never another person's words."""

from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Iterator

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

Json = dict[str, Any]

REPO = os.environ.get("CYCLE_REPO", "tiny-terminal/brain")
HOURS = 48
#: The window the evidence sections read, as bin/evolve's observe() did.
EVIDENCE_DAYS = 7
#: How much of one learning's text, and of one tried change's title or reason.
MAX_LEARNING_CHARS = 400
MAX_TRIED_CHARS = 200
MAX_LEARNINGS = 30
MAX_FINDINGS = 25
#: Evolve archive verdicts that mean "tried, and it did not work".
TRIED_VERDICTS = ("rejected", "regressed", "parked", "lost")
#: A merged change's own check verdicts that mean the same.
TRIED_OUTCOMES = ("no-effect", "hurt")
#: Cycle scorecard verdicts (brain/cycle/audit.md).
VERDICTS = ("worked", "no-effect", "hurt", "too-early", "not-done")
#: The sections the audit and the plan read first; compact() keeps them
#: whole longest.
EVIDENCE_SECTIONS = ("findings", "evidence", "learnings", "tried_before")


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


# --- the evidence bin/evolve drew from ------------------------------------------------------


@contextlib.contextmanager
def evolve_at(root: Path, state: Path) -> Iterator[Any]:
    """bin/lib/evolve.py, reading ROOT's brain and STATE's ledgers (it finds
    both through TEENY_ROOT and TEENY_STATE, as bin/evolve does). Imported
    here, so a broken import fails only the sections that use it."""
    saved = {k: os.environ.get(k) for k in ("TEENY_ROOT", "TEENY_STATE")}
    os.environ.update(TEENY_ROOT=str(root), TEENY_STATE=str(state))
    try:
        import evolve
        yield evolve
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _evolve_config(evolve: Any) -> Any:
    """secrets/evolve.env over the defaults, or the defaults alone when it is
    unreadable or refuses (EVOLVE=0 keeps every other value)."""
    try:
        return evolve.load_config()
    except Exception:  # noqa: BLE001 - its own run refuses; the cycle reads the defaults
        return evolve.Config({name: kind(default) for name, (default, kind, _, _) in evolve.SETTINGS.items()})


def findings(root: Path, state: Path, now: float) -> Json:
    """bin/evolve's findings over its own window, strongest first, each with
    the check and count it was drawn from (evolve_findings.draw)."""
    import evolve_findings
    import evolve_outcomes

    with evolve_at(root, state) as evolve:
        cfg = _evolve_config(evolve)
        days, least = cfg["EVOLVE_OUTCOME_LAST_DAYS"], cfg["EVOLVE_OUTCOME_MIN_EVENTS"]
        found = evolve_findings.draw(evolve.outcome_sources(cfg), root, now, days, least)
    out = []
    for f in found[:MAX_FINDINGS]:
        out.append({"id": f.id, "kind": f.kind, "lane": f.lane, "subject": evolve_findings.scrub(f.subject, 80),
                    "count": f.events, "days": f.days, "check": dict(f.check),
                    "reads": evolve_outcomes.describe(f.check), "files": list(f.files)[:6],
                    **({"cause": f.cause} if f.cause else {}),
                    **({"miss": round(f.miss, 3)} if isinstance(f.miss, (int, float)) else {})})
    return {"days": days, "min_events": least, "drawn": len(found), "findings": out,
            "how": "count is the finding's check (evolve_outcomes.count) over its days: a ready baseline"}


def _cron_failed(state: Path, since: float) -> dict[str, int] | None:
    """Failed cron runs per job name since SINCE, from the same table as
    `cron` (the core's RPC is not reachable from the host)."""
    db = state / "openclaw" / "state" / "openclaw.sqlite"
    if not db.is_file():
        return None
    with ro(db) as con:
        names = dict(con.execute("SELECT job_id, name FROM cron_jobs").fetchall())
        rows = con.execute("SELECT job_id, count(*) FROM cron_run_receipts WHERE started_at_ms >= ? "
                           "AND status NOT IN ('ok', 'skipped') GROUP BY job_id", (int(since * 1000),)).fetchall()
    return {str(names.get(j, j)): n for j, n in rows}


def evidence(root: Path, state: Path, now: float, days: int = EVIDENCE_DAYS) -> Json:
    """What bin/evolve's observe() led with (evolve_evidence.outcomes), and
    what waits on a person (operator_digest's queues), counts and ids."""
    import evolve_evidence
    import operator_digest

    since = now - days * 86400
    with evolve_at(root, state) as evolve:
        acts = evolve._act_failures(since)
    out = evolve_evidence.outcomes(state / "hands.db", since, now, _cron_failed(state, since), acts,
                                   root / "brain" / "cron.toml", root / "evals" / "cron.pinned.toml")
    if out.pop("outside", None) is not None:
        out["left_out"] = "outside: other people's titles, never in the cycle"
    out["nothing_recorded"] = [k for k in out.get("nothing_recorded", []) if k != "outside"] or None
    db = state / "hands.db"
    if db.is_file():
        con = ro(db)
        con.row_factory = sqlite3.Row
        try:
            asks = operator_digest.asks_queue(con)
            holds = operator_digest.guard_queues(con)
            rows = operator_digest._rows(con, "SELECT id, status FROM build_requests WHERE source = 'workaround'")
        finally:
            con.close()
        open_ = [r for r in rows if r["status"] not in FINAL_ASKS]
        out["waiting_on_a_person"] = {
            "asks": {"count": asks.count, "oldest_days": _age_days(asks.oldest, now), "ids": asks.refs[:30]},
            "workarounds": {"open": len(open_), "ids": [r["id"] for r in open_][:30],
                            "by_status": _counted(r["status"] for r in rows)},
            "guard_holds_pending": {q.key: {"count": q.count, "oldest_days": _age_days(q.oldest, now),
                                            "ids": q.refs[:12]} for q in holds if q.count},
        }
    return {"days": days, **{k: v for k, v in out.items() if v is not None}}


#: An ask with one of these has nothing waiting on anyone (teeny_hands.requests.FINAL).
FINAL_ASKS = ("skipped", "shipped", "failed", "declined", "merged", "closed")


def _age_days(at: float | None, now: float) -> float | None:
    return None if at is None else round((now - at) / 86400, 1)


def _counted(values: Any) -> Json:
    out: Json = {}
    for v in values:
        out[str(v)] = out.get(str(v), 0) + 1
    return out


def learnings(root: Path, state: Path) -> Json:
    """The open learnings of brain/MEMORY.md, the ones to act on first first
    (bin/evolve's parser and standing: one it already settled is left out)."""
    import evolve_findings

    with evolve_at(root, state) as evolve:
        page = evolve.brain_dir() / "MEMORY.md"
        items = evolve.read_learnings()
        open_ = evolve.open_learnings(evolve.archive(), items)
    if not page.is_file():
        return {"page": "brain/MEMORY.md", "missing": True, "open": []}
    return {"page": "brain/MEMORY.md", "items": len(items), "open_count": len(open_),
            "open": [{"id": i.id, "section": i.section, "text": evolve_findings.scrub(i.text, MAX_LEARNING_CHARS)}
                     for i in open_[:MAX_LEARNINGS]]}


_SCORE_LINE = re.compile(r"^\s*[-*]?\s*#(\d+)\s*:\s*\**\s*(" + "|".join(map(re.escape, VERDICTS)) + r")\b(.*)$", re.I)


def _scorecard(day: Path) -> dict[int, Json]:
    """Issue -> its grade in DAY's cycle: plan.json's (or filed.json's)
    scorecard, else the lines of audit.md's `## Scorecard`."""
    out: dict[int, Json] = {}
    for name in ("filed.json", "plan.json"):
        try:
            card = json.loads((day / name).read_text()).get("scorecard") or []
        except (OSError, ValueError, AttributeError):
            continue
        for row in card if isinstance(card, list) else []:
            if isinstance(row, dict) and str(row.get("issue", "")).lstrip("#").isdigit():
                n = int(str(row["issue"]).lstrip("#"))
                out.setdefault(n, {"verdict": str(row.get("verdict") or "")[:20], "by": str(row.get("by") or "")[:20],
                                   "note": _short(row.get("note"), MAX_TRIED_CHARS)})
        if out:
            return out
    try:
        text = (day / "audit.md").read_text()
    except OSError:
        return out
    section = text.split("## Scorecard", 1)[1].split("\n## ", 1)[0] if "## Scorecard" in text else ""
    for line in section.splitlines():
        m = _SCORE_LINE.match(line)
        if m:
            out.setdefault(int(m.group(1)), {"verdict": m.group(2).lower(),
                                             "note": _short(m.group(3).strip(" .,:-"), MAX_TRIED_CHARS)})
    return out


def _short(text: Any, limit: int) -> str:
    line = " ".join(str(text or "").split())
    return line if len(line) <= limit else line[: limit - 1].rstrip() + "…"


def _latest_outcome(entry: Json) -> Json | None:
    scored = [(int(k[8:-1]), v) for k, v in entry.items()
              if re.fullmatch(r"outcome_\d+d", k) and isinstance(v, dict) and v.get("verdict")]
    return max(scored, key=lambda kv: kv[0])[1] if scored else None


def tried_before(state: Path, today: str) -> Json:
    """What I already tried: each earlier cycle's issues with the verdict the
    cycles after it gave them, and bin/evolve's changes that failed
    (state/evolve/archive.jsonl, its latest line per id wins)."""
    import evolve_findings

    cycles = state / "cycles"
    days = sorted(d for d in cycles.iterdir() if d.is_dir() and d.name < today) if cycles.is_dir() else []
    grades: dict[int, Json] = {}
    for day in days:
        for n, grade in _scorecard(day).items():
            grades[n] = {**grade, "graded_in": day.name}
    issues = []
    for day in days:
        try:
            filed = json.loads((day / "filed.json").read_text())
        except (OSError, ValueError):
            continue
        for item in filed.get("issues") or []:
            n = item.get("number")
            if not n:
                continue
            metric = item.get("metric") if isinstance(item.get("metric"), dict) else {}
            issues.append({"issue": n, "cycle": day.name, "title": _short(item.get("title"), MAX_TRIED_CHARS),
                           "frozen": bool(item.get("frozen")),
                           "metric": {k: _short(metric.get(k), 160) for k in ("name", "baseline", "target")
                                      if metric.get(k)},
                           **(grades.get(int(n)) or {"verdict": "ungraded"})})
    entries: dict[str, Json] = {}
    try:
        with open(state / "evolve" / "archive.jsonl", encoding="utf-8") as fh:
            for line in fh:
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue
                if isinstance(rec, dict) and isinstance(rec.get("id"), str):
                    entries[rec["id"]] = {**entries.get(rec["id"], {}), **rec}
    except FileNotFoundError:
        pass
    failed = []
    for e in entries.values():
        outcome = _latest_outcome(e) if e.get("merged_at") else None
        if e.get("verdict") not in TRIED_VERDICTS and not (outcome and outcome.get("verdict") in TRIED_OUTCOMES):
            continue
        learning = e.get("learning") if isinstance(e.get("learning"), dict) else {}
        why = e.get("eval_reason") or e.get("reason") or (outcome or {}).get("check")
        failed.append({"id": e["id"], "gen": e.get("gen"), "verdict": e.get("verdict"),
                       **({"outcome": outcome.get("verdict"), "before": outcome.get("before"),
                           "after": outcome.get("after"), "days": outcome.get("days")} if outcome else {}),
                       "title": evolve_findings.scrub(e.get("title") or "", MAX_TRIED_CHARS),
                       **({"from": learning.get("id")} if learning.get("id") else {}),
                       **({"why": evolve_findings.scrub(why, MAX_TRIED_CHARS)} if why else {})})
    failed.sort(key=lambda e: (-(e.get("gen") or 0), e["id"]))
    return {"cycle_issues": issues, "evolve_failed": failed[:40], "evolve_failed_count": len(failed),
            "how": "never file one of these again without saying what is different this time"}


# --- a compact rendering, for an audit with no tools ------------------------------------------------


def _fit(value: Any, limit: int) -> str:
    """VALUE as compact JSON of at most LIMIT bytes: its longest lists cut
    from the end first (evolve_evidence.fit), then the text itself."""
    import evolve_evidence

    text = json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str)
    if len(text.encode("utf-8")) <= limit:
        return text
    if isinstance(value, dict):
        fitted = evolve_evidence.fit(json.loads(json.dumps(value, default=str)), max(0, limit - 32))
        text = json.dumps({**fitted, "cut_to_fit": "its longest lists lost their tails"}, separators=(",", ":"),
                          ensure_ascii=False)
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    return raw[: max(0, limit - 24)].decode("utf-8", "ignore") + " …(cut to fit)"


def _login(who: Any) -> Any:
    return who.get("login") if isinstance(who, dict) else who


def _brief(name: str, data: Any) -> Any:
    """What a tool-less reader needs of a section that is mostly noise: the
    doctor's failing checks (the passing ones only counted), and each pull
    request's checks as counts by conclusion rather than one record per run."""
    if name == "doctor" and isinstance(data, dict) and isinstance(data.get("checks"), list):
        bad = [c for c in data["checks"] if not (isinstance(c, dict) and c.get("status") == "ok")]
        return {**{k: v for k, v in data.items() if k != "checks"}, "checks_ok": len(data["checks"]) - len(bad),
                "checks_not_ok": bad}
    if name == "github" and isinstance(data, dict):
        out = {}
        for key, items in data.items():
            if not isinstance(items, list):
                out[key] = items
                continue
            rows = []
            for it in items:
                if not isinstance(it, dict):
                    rows.append(it)
                    continue
                row = {k: v for k, v in it.items() if k not in ("statusCheckRollup", "author", "labels", "assignees")}
                if "author" in it:
                    row["author"] = _login(it["author"])
                if it.get("labels"):
                    row["labels"] = [_login(l) if not isinstance(l, dict) else l.get("name") for l in it["labels"]]
                if it.get("assignees"):
                    row["assignees"] = [_login(a) for a in it["assignees"]]
                if isinstance(it.get("statusCheckRollup"), list):
                    row["checks"] = _counted((c.get("conclusion") or c.get("status") or c.get("state") or "?")
                                             for c in it["statusCheckRollup"] if isinstance(c, dict))
                rows.append(row)
            out[key] = rows
        return out
    return data


def compact(facts: Path, budget: int, first: tuple[str, ...] = EVIDENCE_SECTIONS) -> str:
    """Every facts/<section>.json as one compact block of at most BUDGET
    bytes, FIRST's sections leading. Small sections stay whole; the large
    ones share what is left, FIRST's at twice the share of the rest, each cut
    (longest lists first) to fit its share."""
    index = {}
    try:
        index = json.loads((facts / "index.json").read_text()).get("sections", {})
    except (OSError, ValueError):
        pass
    names = [n for n in first if (facts / f"{n}.json").is_file()]
    names += sorted(p.stem for p in facts.glob("*.json") if p.stem not in names and p.stem != "index")
    data, sizes = {}, {}
    for name in names:
        try:
            data[name] = _brief(name, json.loads((facts / f"{name}.json").read_text()))
        except (OSError, ValueError) as exc:
            data[name] = f"(unreadable: {type(exc).__name__})"
        sizes[name] = len(json.dumps(data[name], separators=(",", ":"), ensure_ascii=False,
                                     default=str).encode("utf-8"))
    failed = {k: v for k, v in index.items() if v != "ok"}
    head = "Sections that failed to load: " + json.dumps(failed) + "\n" if failed else ""
    try:
        tail = "\n## sources\n" + (facts / "sources.md").read_text()[:2000]
    except OSError:
        tail = ""
    overhead = len((head + tail).encode("utf-8")) + sum(len(f"\n## {n}\n".encode("utf-8")) for n in names)
    left = max(0, budget - overhead)
    weight = {n: 2 if n in first else 1 for n in names}
    shares: dict[str, int] = {}
    pending = sorted(names, key=lambda n: sizes[n] / weight[n])
    while pending:
        total = sum(weight[n] for n in pending)
        name = pending[0]
        fair = left * weight[name] // total
        if sizes[name] <= fair:
            shares[name] = sizes[name]
            left -= sizes[name]
            pending.pop(0)
            continue
        for n in pending:  # every one left is bigger than its share: each gets its share
            shares[n] = left * weight[n] // total
        break
    blocks = [f"## {n}\n{_fit(data[n], shares[n])}" for n in names]
    return head + "\n".join(blocks) + tail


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
        "findings": lambda: findings(root, state, now),
        "evidence": lambda: evidence(root, state, now),
        "learnings": lambda: learnings(root, state),
        "tried_before": lambda: tried_before(state, today),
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
