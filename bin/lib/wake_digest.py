"""What changed since my mind's last wake (issue #705, item 1).

A quiet wake used to cost as much as a busy one: to learn that nothing had
changed, the mind read its journal, its inbox, its blocked ledger, its due
checks and `bin/teeny pulse`, and every one of those reads rode in every
later model call. About $0.85 a wake, most wakes of the day. The rule "a
quiet wake ends within 10 turns" was in the prompt, but the mind could only
apply it after paying for the reads it needed to know the wake was quiet.

So code reads them first, here, with no model and no network, and
bin/lib/reply_pass.py puts the answer in front of each mind turn:

- the notes in `notes/inbox/` that are new or changed since the last wake;
- the checks in `notes/CHECKS.md` that are due now
  (`- pulse | every 6h | last 2026-11-23T18:00Z`);
- the entries of `notes/blocked.json` whose `until` has passed and that are
  still in the ledger (the blocked skill drops one once it is dealt with),
  and the soonest one still ahead;
- what the babysitter did on my pull requests since the last wake (merged,
  commented, pushed, labelled);
- how many replies and operator notes wait (reply_pass counts those);
- the asks (teeny_hands.requests) still with no outcome two days after they
  came in, by id and source, and the outcomes code wrote since the last wake
  (a pull request merged or closed, a frozen path that needs a person), so
  the mind never goes on believing a pull request shipped that was closed;
- the ask notes it moved to done/ with no outcome, which reply_pass moved
  back (`reopened`);
- its own notes for the operator in `notes/outbox/` still unanswered two
  days on, by id (bin/lib/outbox.py). These never make a wake non-quiet:
  only the operator can answer them, so a wake has nothing to do about one.

The wake's kind follows: `owed` (replies or operator notes wait), `work`
(something above changed or is due), or `quiet` (nothing did). A quiet wake
is told so in plain words, with how many quiet wakes ran since its last
project, so it can end in a call or two, or start a project on the third, as
mind.md says. The count starts again after that third wake, so a long quiet
stretch goes end, end, project, end, end, project.

The last wake is state/wake/digest.json, outside the mind's home: the mind
cannot move it. Everything under state/home/ is read without following a
link (this runs outside any jail), and only names, times and the mind's own
one-line `what` fields reach the block, cut short. A file that is there but
cannot be read (a link, not a plain file, too big, not UTF-8) is named in the
block as one to look at, never taken as empty, so it never makes a wake
quiet. It fails open: any other error, the babysitter's ledger included, and
the block has no digest and the last wake's record is left as it was, so
nothing is skipped next time.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "hands" / "lib"))

from teeny_hands import hand  # noqa: E402

#: The digest never runs past this many characters (core/src/agents/guardrails.ts WAKE_CONTEXT_CHARS counts it).
MAX_CHARS = 800
#: The most of one file under state/home/ that is ever read.
MAX_BYTES = 64 * 1024
#: How many names of each kind are listed before "and N more".
SHOWN = 4
#: The quiet wake that starts a project (mind.md: "Two in a row: the third starts a project").
PROJECT_EVERY = 3
#: How long one listed name or `what` runs.
NAME_CHARS = 60
#: Babysitter writes that are about the pull request itself, not the deploy.
PR_VERBS = ("self_merge", "comment", "sitter_left_comment", "sitter_push", "label")
#: With no earlier wake on record, look back this far for pull request activity.
FIRST_LOOKBACK = 3600.0
HOME = ("home", "notes")
#: The line naming outbox notes with no answer (bin/lib/outbox.py).
OUTBOX_LABEL = "your notes/outbox/ notes with no operator answer after 2 days (waiting on them, not you)"
EVERY = re.compile(r"(?:every\s+)?(\d+(?:\.\d+)?)\s*(m|min|mins|minutes?|h|hrs?|hours?|d|days?|w|weeks?)\b", re.I)
WORDS = {"hourly": 3600.0, "daily": 86400.0, "weekly": 7 * 86400.0}
UNIT = {"m": 60.0, "h": 3600.0, "d": 86400.0, "w": 7 * 86400.0}


@dataclass
class Digest:
    kind: str
    since: float | None
    quiet_streak: int
    new_notes: list[str] = field(default_factory=list)
    due_checks: list[str] = field(default_factory=list)
    unblocked: list[str] = field(default_factory=list)
    soonest_until: str | None = None
    pr_activity: list[str] = field(default_factory=list)
    owed: int = 0
    unreadable: list[str] = field(default_factory=list)
    stale_asks: list[str] = field(default_factory=list)
    settled_asks: list[str] = field(default_factory=list)
    reopened: list[str] = field(default_factory=list)
    outbox: list[str] = field(default_factory=list)


def state_path() -> Path:
    return hand.state_dir() / "wake" / "digest.json"


def _iso(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def parse_time(text: str) -> float | None:
    """An ISO UTC time as the mind writes them (2026-11-23T18:00Z,
    2026-11-30T05:02:00Z, with or without seconds or a zone), or None."""
    try:
        when = dt.datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt.timezone.utc)
    return when.timestamp()


def parse_every(text: str) -> float | None:
    """How often a check runs, in seconds: `every 6h`, `30m`, `2 days`,
    `daily`. None when it says no interval code can read."""
    low = text.strip().lower()
    for word, secs in WORDS.items():
        if word in low:
            return secs
    m = EVERY.search(low)
    if not m:
        return None
    return float(m.group(1)) * UNIT[m.group(2)[0]]


def _short(text: str, limit: int = NAME_CHARS) -> str:
    one = re.sub(r"\s+", " ", text).strip()
    return one if len(one) <= limit else one[: limit - 1] + "…"


def _folder_fd(*steps: str) -> int | None:
    """A descriptor on state/<steps...>, every step a real folder; None when
    any step is missing or is a link."""
    try:
        fd = os.open(hand.state_dir(), os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return None
    for name in steps:
        try:
            nxt = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
        except OSError:
            os.close(fd)
            return None
        os.close(fd)
        fd = nxt
    return fd


class Unreadable(Exception):
    """A file that is there but is not one the digest may read."""


def _read(folder: int, name: str) -> str | None:
    """NAME in FOLDER as text, only a plain file of at most MAX_BYTES; never
    through a link. None when there is no such file; Unreadable when there
    is one the digest will not read, so it is never mistaken for empty.
    O_NONBLOCK: a FIFO left there opens at once and is refused, instead of
    holding the whole block until the core's timeout drops it."""
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise Unreadable(name) from exc
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_BYTES:
            raise Unreadable(name)
        with os.fdopen(fd, "rb") as fh:
            fd = -1
            return fh.read(MAX_BYTES + 1).decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise Unreadable(name) from exc
    finally:
        if fd >= 0:
            os.close(fd)


def inbox_notes() -> dict[str, float]:
    """name -> mtime of each plain file in notes/inbox/ (done/ and anything
    that is not a plain file left out)."""
    folder = _folder_fd(*HOME, "inbox")
    if folder is None:
        return {}
    try:
        out: dict[str, float] = {}
        for name in sorted(os.listdir(folder)):
            try:
                info = os.stat(name, dir_fd=folder, follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                out[name] = info.st_mtime
        return out
    finally:
        os.close(folder)


def due_checks(text: str, now: float) -> list[str]:
    """The checks of notes/CHECKS.md due now: a line `- what | every … | last
    <time>` whose last run plus its interval has passed. A line with no
    interval or time code can read is left out, never guessed due."""
    due = []
    for line in text.splitlines():
        if not line.lstrip().startswith("-"):
            continue
        parts = [p.strip() for p in line.lstrip()[1:].split("|")]
        if len(parts) < 3:
            continue
        every = parse_every(parts[1])
        m = re.search(r"\d{4}-\d{2}-\d{2}T[\d:]+Z?", parts[2])
        last = parse_time(m.group(0)) if m else None
        if every is None or last is None:
            continue
        if last + every <= now:
            due.append(_short(parts[0]))
    return due


def blocked(text: str, now: float) -> tuple[list[str], str | None]:
    """The entries of notes/blocked.json whose `until` has passed and that
    are still there (brain/skills/blocked: one is dropped once dealt with,
    so a wake too busy to get to it sees it again next time), and the
    soonest `until` still ahead."""
    try:
        rows = json.loads(text)
    except ValueError:
        return [], None
    if not isinstance(rows, list):
        return [], None
    passed, ahead = [], []
    for row in rows:
        if not isinstance(row, dict):
            continue
        until = parse_time(str(row.get("until") or ""))
        if until is None:
            continue
        if until <= now:
            passed.append(_short(str(row.get("what") or "?")))
        elif until > now:
            ahead.append(until)
    return passed, (_iso(min(ahead)) if ahead else None)


def pr_activity(since: float, now: float) -> list[str]:
    """What the babysitter did on my pull requests in (since, now]: one entry
    per pull request, its verbs in order (`#718 self_merge`)."""
    from teeny_hands.babysit import ledger

    conn = ledger.connect()
    try:
        marks = ",".join("?" for _ in PR_VERBS)
        rows = conn.execute(
            f"SELECT number, verb FROM babysit_actions WHERE at > ? AND at <= ? AND verb IN ({marks}) ORDER BY at",
            (since, now, *PR_VERBS)).fetchall()
    finally:
        conn.close()
    seen: dict[int, list[str]] = {}
    for row in rows:
        verbs = seen.setdefault(int(row["number"]), [])
        if row["verb"] not in verbs:
            verbs.append(row["verb"])
    return [f"#{n} {'/'.join(v)}" for n, v in seen.items()]


def asks(since: float) -> tuple[list[str], list[str]]:
    """The asks with no outcome after requests.DIGEST_AFTER_SECS (`ask 12
    x:mentions 3.0d`), and the outcomes code wrote after SINCE (`ask 12
    closed #554`). Ids, sources and statuses only: never anybody's words."""
    from teeny_hands import requests

    stale = [f"ask {a['id']} {a['source']} {a['age_days']:g}d" for a in requests.waiting(requests.DIGEST_AFTER_SECS)]
    settled = [f"ask {a['id']} {a['status']}" + (f" #{a['pr']}" if a.get("pr") else "")
               for a in requests.settled_since(since)]
    return stale, settled


def load_last() -> dict[str, Any]:
    try:
        last = json.loads(state_path().read_text(encoding="utf-8"))
        return last if isinstance(last, dict) else {}
    except (OSError, ValueError):
        return {}


def save(record: dict[str, Any]) -> None:
    path = state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def compute(owed: int, now: float | None = None, last: dict[str, Any] | None = None,
            reopened: list[str] | None = None) -> tuple[Digest, dict[str, Any]]:
    """This wake's digest against the last one, and the record to keep."""
    now = hand.now() if now is None else now
    last = load_last() if last is None else last
    since = last.get("at") if isinstance(last.get("at"), (int, float)) else None
    seen = last.get("inbox") if isinstance(last.get("inbox"), dict) else {}

    notes = inbox_notes()
    new_notes = [n for n, mtime in notes.items() if n not in seen or mtime > float(seen.get(n) or 0)]

    folder = _folder_fd(*HOME)
    texts: dict[str, str | None] = {"CHECKS.md": None, "blocked.json": None}
    unreadable: list[str] = []
    if folder is not None:
        try:
            for name in texts:
                try:
                    texts[name] = _read(folder, name)
                except Unreadable:
                    unreadable.append(f"notes/{name}")
        finally:
            os.close(folder)
    checks_text, blocked_text = texts["CHECKS.md"], texts["blocked.json"]
    due = due_checks(checks_text, now) if checks_text else []
    unblocked, soonest = blocked(blocked_text, now) if blocked_text else ([], None)
    # No fallback: a ledger that cannot be read fails the digest (build), so
    # the window is not moved past actions it never saw. connect() makes the
    # tables, so a new box reads an empty ledger, not an error.
    activity = pr_activity(since if since is not None else now - FIRST_LOOKBACK, now)
    # The asks fail on their own: a ledger that cannot be read leaves their
    # lines out, never the rest of the digest.
    try:
        stale, settled = asks(since if since is not None else now - FIRST_LOOKBACK)
    except Exception as exc:  # noqa: BLE001
        print(f"wake-digest: asks: {exc}", file=sys.stderr)
        stale, settled = [], []
    reopened = list(reopened or [])
    try:
        if str(Path(__file__).resolve().parent) not in sys.path:
            sys.path.insert(0, str(Path(__file__).resolve().parent))
        import outbox as outbox_lib  # noqa: PLC0415

        unanswered = [f"{o['id']} {_short(o['name'], 40)} {o['age_days']:g}d" for o in outbox_lib.unanswered()]
    except Exception as exc:  # noqa: BLE001
        print(f"wake-digest: outbox: {exc}", file=sys.stderr)
        unanswered = []

    if owed:
        kind = "owed"
    elif new_notes or due or unblocked or activity or unreadable or stale or settled or reopened:
        kind = "work"
    else:
        kind = "quiet"
    streak = int(last.get("quiet_streak") or 0) + 1 if kind == "quiet" else 0
    digest = Digest(kind=kind, since=since, quiet_streak=streak, new_notes=new_notes, due_checks=due,
                    unblocked=unblocked, soonest_until=soonest, pr_activity=activity, owed=owed,
                    unreadable=unreadable, stale_asks=stale, settled_asks=settled, reopened=reopened,
                    outbox=unanswered)
    # The wake told to start a project starts the count again, or every quiet
    # wake after the third would be a project wake too.
    record = {"at": now, "kind": kind, "quiet_streak": 0 if streak >= PROJECT_EVERY else streak, "inbox": notes}
    return digest, record


def _listed(label: str, items: list[str], shown: int = SHOWN) -> str:
    if shown <= 0:
        return f"- {label}: {len(items)}"
    names = ", ".join(items[:shown]) + (f" and {len(items) - shown} more" if len(items) > shown else "")
    return f"- {label}: {names}"


def render(d: Digest, now: float, limit: int = MAX_CHARS) -> str:
    """The block within LIMIT characters. Names are shortened first (fewer
    of each kind, then counts only), so every kind of change keeps its line;
    only if even the counts do not fit is it cut at a line end."""
    for shown in (SHOWN, 2, 1, 0):
        text = "\n".join(_lines(d, now, shown))
        if len(text) <= limit:
            return text
    out: list[str] = []
    used = 0
    for line in text.split("\n"):
        if used + len(line) + 1 > limit:
            break
        out.append(line)
        used += len(line) + 1
    return "\n".join(out)


def _lines(d: Digest, now: float, shown: int) -> list[str]:
    if d.since is None:
        head = "[since your last wake] No earlier wake on record, so everything below counts as new."
    else:
        mins = max(0, int((now - d.since) // 60))
        head = f"[since your last wake] Your last wake started {_iso(d.since)} ({mins} min ago). Code read your notes for you:"
    lines = [head]
    if d.kind == "quiet":
        lines.append("Nothing new: no inbox note, no reply or operator note waiting, no check due, nothing unblocked, "
                     "no babysitter activity on pull requests.")
        if d.soonest_until:
            lines.append(f"Soonest blocked until: {d.soonest_until}.")
        if d.outbox:
            lines.append(_listed(OUTBOX_LABEL, d.outbox, shown))
        if d.quiet_streak >= PROJECT_EVERY:
            lines.append(f"Quiet wakes since your last project: {d.quiet_streak}. Your rule: the third starts a project. Pick one from "
                         "notes/PROJECTS.md and do a real piece of it.")
        else:
            lines.append(f"Quiet wakes since your last project: {d.quiet_streak}. Do not re-read your notes, the ledger or "
                         "`bin/teeny pulse` to confirm this: write one journal line `nothing to do: <what you wait on>` "
                         "and end the wake.")
    else:
        if d.owed:
            lines.append(f"- waiting for you: {d.owed} (below)")
        if d.new_notes:
            lines.append(_listed("new or changed in notes/inbox/", [_short(n) for n in d.new_notes], shown))
        if d.due_checks:
            lines.append(_listed("checks due in notes/CHECKS.md", d.due_checks, shown))
        if d.unblocked:
            lines.append(_listed("unblocked in notes/blocked.json", d.unblocked, shown))
        if d.pr_activity:
            lines.append(_listed("the babysitter on pull requests", d.pr_activity, shown))
        if d.settled_asks:
            lines.append(_listed("asks code settled (believe these over your journal)", d.settled_asks, shown))
        if d.reopened:
            lines.append(_listed("moved back to notes/inbox/, no outcome recorded (bin/teeny request)",
                                 [_short(n) for n in d.reopened], shown))
        if d.stale_asks:
            lines.append(_listed("asks with no outcome after 2 days (decide: bin/teeny request)", d.stale_asks, shown))
        if d.unreadable:
            lines.append(_listed("there but not readable by code, look yourself", d.unreadable, shown))
        if d.outbox:
            lines.append(_listed(OUTBOX_LABEL, d.outbox, shown))
        if d.soonest_until:
            lines.append(f"Soonest still blocked until: {d.soonest_until}. Read only what is listed here.")
        else:
            lines.append("Read only what is listed here.")
    return lines


def build(owed: int, reopened: list[str] | None = None) -> str:
    """The digest for this wake, its record kept for the next. Empty on any
    error (fail open)."""
    try:
        now = hand.now()
        digest, record = compute(owed, now, reopened=reopened)
        text = render(digest, now)
        save(record)
        return text
    except Exception as exc:  # noqa: BLE001
        print(f"wake-digest: {exc}", file=sys.stderr)
        return ""
