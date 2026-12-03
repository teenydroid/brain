"""What my mind, my playbooks and my studio did since the last dream
(bin/lib/dream.py).

The dream rewrites MEMORY.md twice a day, and it saw only the beat's own
intents (state/tick/runs.jsonl) and the ledgers' totals. Everything the mind
did on its hourly wakes, the pull requests it opened or was refused, the
projects it finished or dropped, and what the playbooks and the studio made
or skipped never reached the page. So the page kept promises the mind had
already kept, and never learned the ones it broke. This reads them for the dream, as sections of its message
(reflect.Extras):

- **what my mind did**: its broker calls since the last dream
  (state/broker/ledger.jsonl, one line a call, written by the broker): each
  write with its status and, for a refusal or an error, the broker's own
  message; the reads only counted;
- **my mind's projects**: the items of notes/PROJECTS.md gone since the last
  dream, and the ones marked done or dropped (state/dream/projects.json keeps
  the last dream's list, written only after a dream that changed the page);
- **what my playbooks and studio did**: state/act/<playbook>/runs.jsonl and
  state/studio/runs.jsonl counted, and the most common reasons a run or an
  action did not act.

My journal (notes/JOURNAL.md) is never read here. It may tell what people
said to me in private, and the page the dream writes is published
(bin/lib/diary_memory.py) and kept: text that got into it while MEMORY_PUBLISH
was off would go out when it came on. For the same reason a message, a title
or a reason that says anything PRIVATE_LINE matches (bin/lib/diary_self.py:
people's handles, mail and DMs, keys and money) is left out; the act, its
status and the counts stay.

Every section is a heading, then `- ` items, the most worth keeping first,
so reflect._fit cuts them like the rest, from the end, when the message is
over its 60 KB. Each has its own caps too. The mind's home is read without
following a link (this runs outside any jail), as bin/lib/wake_digest.py
reads it. A file that cannot be read is left out; nothing here fails a dream.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import stat
import sys
from pathlib import Path
from typing import Any, Iterable

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hands" / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import diary_self  # noqa: E402
import wake_digest  # noqa: E402
from teeny_hands import hand  # noqa: E402

Json = dict[str, Any]

#: The most of the end of a ledger that is read.
TAIL_BYTES = 1024 * 1024
#: The most broker writes listed (newest first), and how much of a message.
MAX_CALLS = 60
MESSAGE_CHARS = 160
TITLE_CHARS = 100
#: The most projects listed each way, and how much of each.
MAX_PROJECTS = 20
PROJECT_CHARS = 120
#: What stands for a project whose title is private.
PRIVATE = "(a private one)"
#: The most reasons listed, and how much of each.
TOP_REASONS = 8
REASON_CHARS = 100
#: The broker's routes that only read (bin/lib/broker.py PATHS), and hands/gh's read verbs (GH_READS).
READ_PATHS = ("/wakes", "/goals", "/dispatches", "/pulse", "/call", "/fetch", "/repo", "/diary", "/reviews")
GH_READS = ("whoami", "repo", "issues", "pr", "checks", "contributing", "activity", "notifications")
#: A project line of notes/PROJECTS.md: a heading below the title, or a bullet that is not indented.
PROJECT = re.compile(r"^(?:#{2,3}[ \t]+|[-*+][ \t]+)(.+?)[ \t]*$")
#: A project marked finished or dropped in place: ticked, struck out, or saying so first or in brackets.
CLOSED = re.compile(r"^\[[xX]\]|^~~|[✅✔]|^(?:done|finished|shipped|abandoned|dropped|parked|closed)\b"
                    r"|[(\[](?:done|finished|shipped|abandoned|dropped|parked|closed)\b", re.I)
#: A playbook action whose hand did not act (bin/act's `status`).
NOT_DONE = ("refused", "error")


def _clip(text: Any, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 3].rstrip() + "..."


def _public(text: Any, n: int) -> str:
    """TEXT on one line, clipped; "" when it says anything private. Judged
    whole, before the cut."""
    text = " ".join(str(text or "").split())
    return "" if diary_self.PRIVATE_LINE.search(text) else _clip(text, n)


def _epoch(value: Any) -> float | None:
    """A `%Y-%m-%dT%H:%M:%SZ` time (the ledgers' own), or None."""
    try:
        return dt.datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc).timestamp()
    except ValueError:
        return None


def _tail(fd: int, limit: int = TAIL_BYTES) -> str:
    """The last LIMIT bytes of the plain file open on FD, from a line start."""
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode):
        return ""
    start = max(0, info.st_size - limit)
    data = os.pread(fd, info.st_size - start, start).decode("utf-8", errors="replace")
    return data.split("\n", 1)[1] if start and "\n" in data else data


def _read_tail(path: Path, limit: int = TAIL_BYTES) -> str:
    """The end of a file code writes (under state/, never the mind's home)."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return ""
    try:
        return _tail(fd, limit)
    finally:
        os.close(fd)


def _jsonl(text: str) -> Iterable[Json]:
    for line in text.splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            yield row


# --- what the mind did -------------------------------------------------------------------------


def _call_line(row: Json) -> str:
    path, verb = str(row.get("path") or ""), _public(row.get("verb"), 60)
    intent = row.get("intent") if isinstance(row.get("intent"), dict) else {}
    if path == "/pr":
        title = _public(intent.get("title"), TITLE_CHARS)
        title = f' "{title}"' if title else ""
        what = f"pull request {verb}{title}"
    elif path == "/do":
        what = f"intent {verb}"
    elif path == "/close-pr":
        what = f"closed pull request #{_clip(intent.get('pr'), 12)}" if intent.get("pr") else "closed a pull request"
    elif path == "/request":
        what = f"ask {_clip(intent.get('id'), 12)} marked {_clip(intent.get('outcome'), 20)}"
    else:
        what = f"{path.lstrip('/') or '?'} {verb}".strip()
    status = str(row.get("status") or "?")
    message = _public(row.get("message"), MESSAGE_CHARS) if status != "ok" else ""
    said = f": {message}" if message else ""
    return f"- {row.get('ts')} {what}: {status}{' (rehearsed, dry run)' if row.get('dry_run') else ''}{said}"


def _is_read(row: Json) -> bool:
    path, verb = row.get("path"), str(row.get("verb") or "")
    return path in READ_PATHS or (path == "/gh" and verb.removeprefix("gh ") in GH_READS)


def broker_calls(since: float) -> list[str]:
    """The mind's broker calls since SINCE: a count by status, each write
    newest first, then the reads counted by route."""
    rows = [r for r in _jsonl(_read_tail(hand.state_dir() / "broker" / "ledger.jsonl"))
            if (_epoch(r.get("ts")) or 0) > since]
    if not rows:
        return []
    writes = [r for r in rows if not _is_read(r)]
    reads: dict[str, int] = {}
    for r in rows:
        if _is_read(r):
            name = str(r.get("verb") if r.get("path") == "/gh" else str(r.get("path")).lstrip("/"))
            reads[name] = reads.get(name, 0) + 1
    statuses: dict[str, int] = {}
    for r in writes:
        statuses[str(r.get("status") or "?")] = statuses.get(str(r.get("status") or "?"), 0) + 1
    prs = [r for r in writes if r.get("path") == "/pr"]
    lines = ["## what your mind did since the last dream", "",
             "Your mind's calls through the broker on its wakes (state/broker/ledger.jsonl), written by code, "
             "newest first. A refusal's words are the broker's.", ""]
    lines.append(f"- in all: {len(writes)} acts ({', '.join(f'{n} {s}' for s, n in sorted(statuses.items())) or 'none'}),"
                 f" {sum(reads.values())} reads; pull requests: {sum(1 for r in prs if r.get('status') == 'ok')} "
                 f"opened or updated, {sum(1 for r in prs if r.get('status') != 'ok')} refused or failed")
    shown = list(reversed(writes))[:MAX_CALLS]
    lines += [_call_line(r) for r in shown]
    if len(writes) > len(shown):
        lines.append(f"- ({len(writes) - len(shown)} older acts not listed)")
    if reads:
        lines.append("- reads: " + ", ".join(f"{n} x{k}" if k > 1 else n
                                              for n, k in sorted(reads.items(), key=lambda kv: (-kv[1], kv[0]))))
    return ["\n".join(lines)]


def project_lines(text: str) -> list[str]:
    """The projects of notes/PROJECTS.md, each its first line, clipped."""
    out = []
    for line in text.splitlines():
        m = PROJECT.match(line)
        if m and m.group(1).strip():
            out.append(_clip(m.group(1), PROJECT_CHARS))
    return out


def _projects_path() -> Path:
    return hand.state_dir() / "dream" / "projects.json"


def _projects_now() -> list[str] | None:
    folder = wake_digest._folder_fd(*wake_digest.HOME)
    if folder is None:
        return None
    try:
        text = wake_digest._read(folder, "PROJECTS.md")
    except wake_digest.Unreadable:
        return None
    finally:
        os.close(folder)
    return project_lines(text) if text is not None else []


def projects() -> list[str]:
    """notes/PROJECTS.md against the last dream's list: what is gone (finished
    or dropped) and what is marked closed in place."""
    now = _projects_now()
    if now is None:
        return []
    try:
        before = json.loads(_projects_path().read_text(encoding="utf-8")).get("projects")
    except (OSError, ValueError, AttributeError):
        before = None
    key = lambda title: re.sub(r"\W+", " ", CLOSED.sub("", title)).strip().casefold()  # noqa: E731
    still = {key(t) for t in now}
    gone = [t for t in before if key(t) not in still] if isinstance(before, list) else []
    # Marked closed since the last dream: one still marked in the last dream's list was told then.
    was = set(before) if isinstance(before, list) else set()
    closed = [t for t in now if CLOSED.search(t) and t not in was]
    if not (gone or closed):
        return []
    lines = ["## your mind's projects", "",
             f"notes/PROJECTS.md holds {sum(1 for t in now if not CLOSED.search(t))} open now. Since the last dream:", ""]
    lines += [f"- marked done or dropped: {_public(t, PROJECT_CHARS) or PRIVATE}" for t in closed[:MAX_PROJECTS]]
    lines += [f"- gone from the list (finished or dropped): {_public(t, PROJECT_CHARS) or PRIVATE}"
              for t in gone[:MAX_PROJECTS]]
    return ["\n".join(lines)]


def remember_projects() -> None:
    """Keeps PROJECTS.md's list for the next dream; called after a dream that
    changed the page, so a dream that failed is shown the same change again."""
    now = _projects_now()
    if now is None:
        return
    path = _projects_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"at": hand.now(), "projects": now}, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


# --- the playbooks and the studio --------------------------------------------------------------


def _count(table: dict[str, int], key: str) -> None:
    table[key] = table.get(key, 0) + 1


def _refusal(action: Json) -> str | None:
    if action.get("refused"):
        return str(action["refused"])
    result = action.get("result")
    if isinstance(result, dict):
        return str(result.get("refused") or result.get("reason") or result.get("error") or "") or None
    return None


def _why(reason: Any) -> str:
    text = _public(reason, REASON_CHARS)
    return f": {text}" if text else ""


def playbook_runs(since: float) -> list[str]:
    """Each playbook's runs since SINCE (state/act/*/runs.jsonl) and the
    studio's (state/studio/runs.jsonl), counted, and the most common
    reasons one did not act."""
    reasons: dict[str, int] = {}
    books: list[tuple[int, str]] = []
    for path in sorted((hand.state_dir() / "act").glob("*/runs.jsonl")):
        runs = [r for r in _jsonl(_read_tail(path)) if (_epoch(r.get("at")) or 0) > since]
        if not runs:
            continue
        ok = failed = skipped = 0
        acts: dict[str, int] = {}
        for run in runs:
            if run.get("ok") is False:
                failed += 1
                _count(reasons, f"{path.parent.name} failed ({_clip(run.get('failure') or 'error', 40)})")
            elif run.get("skipped"):
                skipped += 1
                _count(reasons, f"{path.parent.name} skipped" + _why(run["skipped"]))
            else:
                ok += 1
            for action in run.get("actions") or []:
                if not isinstance(action, dict):
                    continue
                if action.get("action") == "skip":
                    _count(acts, "skipped")
                    _count(reasons, f"{path.parent.name} chose to skip"
                           + _why(action.get("reason")))
                elif action.get("status") in NOT_DONE or action.get("refused"):
                    _count(acts, str(action.get("status") or "refused"))
                    why = _refusal(action)
                    _count(reasons, f"{path.parent.name} {action.get('action')} {action.get('status') or 'refused'}"
                           + _why(why))
                else:
                    _count(acts, "done")
        did = ", ".join(f"{n} {k}" for k, n in sorted(acts.items()))
        books.append((len(runs), f"- {path.parent.name}: {len(runs)} runs ({ok} ran, {skipped} skipped, {failed} failed)"
                                 + (f"; actions: {did}" if did else "")))
    studio = [r for r in _jsonl(_read_tail(hand.state_dir() / "studio" / "runs.jsonl"))
              if r.get("kind", "run") == "run" and (r.get("at_unix") or _epoch(r.get("at")) or 0) > since]
    outcomes: dict[str, int] = {}
    for run in studio:
        outcome = str(run.get("outcome") or "unknown")
        _count(outcomes, outcome)
        if outcome not in ("published", "picked") and run.get("reason"):
            _count(reasons, f"studio {outcome}" + _why(run["reason"]))
    if not (books or studio):
        return []
    lines = ["## what your playbooks and studio did since the last dream", "",
             "Counted from their run logs by code. Reasons are code's or your own drafts' words.", ""]
    if studio:
        lines.append(f"- studio: {len(studio)} runs ("
                     + ", ".join(f"{n} {k}" for k, n in sorted(outcomes.items(), key=lambda kv: (-kv[1], kv[0]))) + ")")
    top = sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0]))[:TOP_REASONS]
    lines += [f"- why one did not act, x{n}: {why}" for why, n in top]
    # The busiest playbooks first: a message over its size loses the quietest.
    lines += [line for _, line in sorted(books, key=lambda b: (-b[0], b[1]))]
    return ["\n".join(lines)]


def sections(since: float) -> list[str]:
    """Every section, each on its own: one that fails is left out."""
    out: list[str] = []
    for read in (lambda: broker_calls(since), projects, lambda: playbook_runs(since)):
        try:
            out += read()
        except Exception as exc:  # noqa: BLE001 - a dream never fails on what its mind left
            print(f"dream: mind trail: {type(exc).__name__}: {exc}"[:300], file=sys.stderr)
    return out
