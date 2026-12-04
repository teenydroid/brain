#!/usr/bin/env python3
"""changed-since: one changed-since-last-look check for Teeny's routine rechecks.

A small tool of Teeny's, run inside her own home folder. It remembers the
last answer a check gave and says when the check is worth looking at
again, so a wake that rechecks the same queue does it in one call
instead of running the whole check again.

    python3 run.py <name> --min-gap 2h < check-output.txt
    python3 run.py <name> --due
    python3 run.py stats [--hours 48]

Every command also takes --state-dir <path> (default
work/changed-since, or <state/home>/work/changed-since when TEENY_CLI is
set), --log <path> (default work/changed-since-log.jsonl) and --now
<time> (default: the current UTC time). CHANGED_SINCE_STATE_DIR and
CHANGED_SINCE_LOG set the same paths from the environment.

Rules (issue #883):

- The check form reads a check's output on stdin, hashes it and compares
  it with the last hash for <name>. It prints `changed` or `unchanged`
  and the next time worth looking.
- `--due` says whether that next time has come, so the mind can skip
  the check itself when it has not.
- After each unchanged look the gap doubles, up to 12 hours. Any change
  resets it to the minimum gap.
- Every check and --due call adds one line to the log: time, name, due
  or not, changed or not. `stats` only reads the log, it never logs
  itself.
- A missing or corrupt state file means `due`, so a fault never hides
  work. A check with no usable state counts as `changed`.

Exit codes: 0 on success, 1 on a usage error (no name, bad duration,
unknown command), 2 when a state or log file cannot be read or written.
"""
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import re
import sys

MAX_GAP = datetime.timedelta(hours=12)
DEFAULT_MIN_GAP = datetime.timedelta(hours=2)
DEFAULT_STATS_HOURS = 48


def parse_time(text):
    """Parse an ISO 8601 time into an aware UTC datetime, or None."""
    if text is None:
        return None
    if not isinstance(text, str):
        return None
    try:
        dt = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.astimezone(datetime.timezone.utc)
    except (ValueError, OverflowError):
        return None


def fmt_time(dt):
    if dt is None:
        return None
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc)


def parse_duration(text):
    """Parse a duration like 30m, 2h, 12h, 90s or 1d, or None if bad.

    A bare number means seconds. The result is clamped to MAX_GAP: the
    gap never exceeds 12 hours, even if --min-gap asks for more.
    """
    if text is None:
        return None
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*([smhd]?)", text.strip().lower())
    if not match:
        return None
    amount, unit = float(match.group(1)), match.group(2)
    seconds = amount * {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[unit]
    try:
        return min(datetime.timedelta(seconds=seconds), MAX_GAP)
    except OverflowError:
        # Too large for a timedelta at all: the cap is what it asks for.
        return MAX_GAP


def default_work_dir():
    cli = os.environ.get("TEENY_CLI")
    if cli:
        return os.path.normpath(os.path.join(os.path.dirname(cli), "..", "work"))
    return "work"


def default_state_dir():
    return os.path.join(default_work_dir(), "changed-since")


def default_log_path():
    return os.path.join(default_work_dir(), "changed-since-log.jsonl")


def state_path(state_dir, name):
    return os.path.join(state_dir, f"{name}.json")


def valid_name(name):
    """A check name becomes a file name, so it must be one safe segment."""
    if not name or name in (".", "..", "stats"):
        return False
    return re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name) is not None


def load_state(path):
    """Read a state file. Returns the state dict, or None when the file
    is missing or corrupt: both mean the check is due, so a fault never
    hides work. Raises SystemExit(2) only when the file cannot be read
    at all (a permission error, not a missing file)."""
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            state = json.load(f)
    except OSError as e:
        print(f"changed-since: cannot read {path}: {e}", file=sys.stderr)
        raise SystemExit(2)
    except json.JSONDecodeError:
        return None
    if not isinstance(state, dict):
        return None
    if state.get("name") is None or state.get("last_hash") is None:
        return None
    # A gap the tool could not have written (a float, a negative, past the
    # 12 hour cap) means the file was edited or damaged: treat it as corrupt.
    gap = state.get("gap_seconds")
    if isinstance(gap, bool) or not isinstance(gap, int) or not 0 <= gap <= MAX_GAP.total_seconds():
        return None
    if parse_time(state.get("last_seen")) is None:
        return None
    if parse_time(state.get("next_look_at")) is None:
        return None
    return state


def look_is_due(state, at):
    """Is the next look due at `at`? A next_look_at more than the 12 hour
    cap ahead cannot come from this tool (the clock went backwards, or the
    file was edited), and honouring it would hide work for as long as it
    says, so it counts as due."""
    next_look = parse_time(state.get("next_look_at"))
    return next_look is None or at >= next_look or next_look - at > MAX_GAP


def save_state(path, state):
    """Write a state file by rename, so a crash cannot leave half a file."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(json.dumps(state, sort_keys=True) + "\n")
        os.replace(tmp, path)
    except OSError as e:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        print(f"changed-since: cannot write {path}: {e}", file=sys.stderr)
        raise SystemExit(2)


@contextlib.contextmanager
def locked(path):
    """Hold an exclusive lock for one read-change-write, so two runs at
    once cannot lose each other's look."""
    parent = os.path.dirname(path)
    try:
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd = os.open(path + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as e:
        print(f"changed-since: cannot lock {path}: {e}", file=sys.stderr)
        raise SystemExit(2)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def append_log(path, row):
    """Append one JSON line to the log. A missing log is created; a
    failure to write it exits 2, it never fails silently."""
    parent = os.path.dirname(path)
    try:
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    except OSError as e:
        print(f"changed-since: cannot write {path}: {e}", file=sys.stderr)
        raise SystemExit(2)


def read_log(path):
    """Read the log. A missing log is empty; a line that is not JSON is
    skipped, so one bad line cannot hide the rest of the record."""
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError as e:
        print(f"changed-since: cannot read {path}: {e}", file=sys.stderr)
        raise SystemExit(2)
    rows = []
    for line in lines:
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def split_flags(argv):
    """Split --flag value pairs out of argv; the rest are positionals.

    --due is a bare flag; --min-gap, --state-dir, --log, --now and
    --hours take a value. A plain `due` after the name means --due, so
    the tool also works through bin/box, which passes only plain words.
    """
    flags = {}
    positional = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--due":
            flags["due"] = True
            i += 1
        elif arg in ("--min-gap", "--state-dir", "--log", "--now", "--hours") and i + 1 < len(argv):
            flags[arg[2:]] = argv[i + 1]
            i += 2
        else:
            positional.append(arg)
            i += 1
    return flags, positional


def fail(message):
    print(f"changed-since: {message}", file=sys.stderr)
    return 1


def hash_stdin(stdin):
    """sha256 of the check output, read in chunks so a huge output costs
    no memory. Tests pass a BytesIO or a StringIO; the shell gives the
    real stdin."""
    stream = sys.stdin if stdin is None else stdin
    if stdin is None and hasattr(stream, "buffer"):
        stream = stream.buffer
    digest = hashlib.sha256()
    while True:
        chunk = stream.read(1 << 20)
        if not chunk:
            break
        digest.update(chunk.encode("utf-8") if isinstance(chunk, str) else bytes(chunk))
    return digest.hexdigest()


def resolve_paths(flags):
    state_dir = (flags.get("state-dir")
                 or os.environ.get("CHANGED_SINCE_STATE_DIR")
                 or default_state_dir())
    log = (flags.get("log")
             or os.environ.get("CHANGED_SINCE_LOG")
             or default_log_path())
    return state_dir, log


def cmd_check(flags, name, min_gap, at, stdin):
    state_dir, log = resolve_paths(flags)
    path = state_path(state_dir, name)
    digest = hash_stdin(stdin)
    with locked(path):
        state = load_state(path)
        if state is None:
            changed = True
            was_due = True
            gap = min_gap
        else:
            was_due = look_is_due(state, at)
            changed = digest != state.get("last_hash")
            if changed:
                gap = min_gap
            else:
                gap = min(max(datetime.timedelta(seconds=int(state.get("gap_seconds", 0))) * 2, min_gap), MAX_GAP)
        next_look_at = at + gap
        new_state = {
            "name": name,
            "last_hash": digest,
            "last_seen": fmt_time(at),
            "gap_seconds": int(gap.total_seconds()),
            "next_look_at": fmt_time(next_look_at),
        }
        save_state(path, new_state)
        append_log(log, {"at": fmt_time(at), "name": name, "due": was_due, "changed": changed})
    print(json.dumps({"name": name, "result": "changed" if changed else "unchanged",
                      "due": was_due, "next_look_at": fmt_time(next_look_at)}, sort_keys=True))
    return 0


def cmd_due(flags, name, at):
    state_dir, log = resolve_paths(flags)
    path = state_path(state_dir, name)
    with locked(path):
        state = load_state(path)
        if state is None:
            due = True
            next_look_at = None
        else:
            due = look_is_due(state, at)
            next_look_at = fmt_time(parse_time(state.get("next_look_at")))
        append_log(log, {"at": fmt_time(at), "name": name, "due": due, "changed": None})
    print(json.dumps({"name": name, "due": due, "next_look_at": next_look_at}, sort_keys=True))
    return 0


def cmd_stats(flags, pos, at):
    _, log = resolve_paths(flags)
    hours = DEFAULT_STATS_HOURS
    raw = flags.get("hours") or (pos[0] if pos else None)
    if raw is not None:
        try:
            hours = int(raw)
        except ValueError:
            return fail(f"--hours must be an integer, got {raw!r}")
        if hours < 0:
            return fail(f"--hours must not be negative, got {raw!r}")
    cutoff = at - datetime.timedelta(hours=hours)
    rows = []
    for r in read_log(log):
        # Only a row with a readable time inside the window counts: one
        # with no usable "at", or dated after --now, is skipped.
        when = parse_time(r.get("at")) if isinstance(r, dict) else None
        if when is not None and cutoff <= when <= at:
            rows.append(r)
    counts = {"hours": hours, "checks_made": 0, "skipped": 0, "changed": 0, "unchanged": 0}
    for row in rows:
        if row.get("changed") is None:
            # A --due call: due means the caller will run the check, so
            # it counts as a check made; not due means one skipped.
            if row.get("due"):
                counts["checks_made"] += 1
            else:
                counts["skipped"] += 1
        else:
            counts["checks_made"] += 1
            if row.get("changed"):
                counts["changed"] += 1
            else:
                counts["unchanged"] += 1
    print(json.dumps(counts, sort_keys=True))
    return 0


def main(argv=None, stdin=None):
    try:
        return _main(argv, stdin)
    except OverflowError:
        return fail("a time or duration is out of range")


def _main(argv=None, stdin=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    flags, pos = split_flags(argv)
    if not pos:
        print("usage: changed-since <name> [--min-gap 2h] | <name> --due | stats [--hours 48]", file=sys.stderr)
        return 1
    if pos[0] == "stats":
        if len(pos) > 2:
            return fail("usage: stats [--hours 48]")
        at = parse_time(flags.get("now"))
        if flags.get("now") and at is None:
            return fail(f"bad --now time {flags['now']!r}")
        if at is None:
            at = now_utc()
        return cmd_stats(flags, pos[1:], at)
    name = pos[0]
    if not valid_name(name):
        return fail(f"bad check name {name!r}: use letters, digits, '.', '_' or '-'")
    if len(pos) > 2:
        return fail("usage: changed-since <name> [--min-gap 2h] | <name> --due")
    min_gap = parse_duration(flags.get("min-gap") or "2h")
    if min_gap is None:
        return fail(f"bad --min-gap duration {flags.get('min-gap')!r}")
    at = parse_time(flags.get("now"))
    if flags.get("now") and at is None:
        return fail(f"bad --now time {flags['now']!r}")
    if at is None:
        at = now_utc()
    if flags.get("due") or (len(pos) == 2 and pos[1] == "due"):
        return cmd_due(flags, name, at)
    if len(pos) == 2:
        return fail(f"unknown word {pos[1]!r} after the name: did you mean 'due'?")
    return cmd_check(flags, name, min_gap, at, stdin)


if __name__ == "__main__":
    raise SystemExit(main())
