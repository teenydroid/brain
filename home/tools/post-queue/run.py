#!/usr/bin/env python3
"""post-queue: one queue for Teeny's staged original posts.

A small tool of Teeny's, run inside her own home folder. It stores draft
references and times in one JSON Lines file and never posts: publishing still
goes through the existing broker, guard, posting rules and caps.

    python3 run.py add <ref> [priority] [expiry]
    python3 run.py next [--now <time>]
    python3 run.py refused <id> [--reason gap|cap|voice|other]
    python3 run.py sent <id>
    python3 run.py stats [--since <time>]

Every command also takes --queue <path> (default work/post-queue.jsonl, or
<state/home>/work/post-queue.jsonl when TEENY_CLI is set) and --now <time>
(default: the current UTC time). Flags may also be given as plain words
(`next <time>`, `refused <id> <reason>`, `stats <time>`, `add <ref>
<priority> <expiry>`), so the tool works through `bin/box`, which passes
only plain words.

Rules (issue #839):

- `add` stores a draft reference, a priority (higher first, default 0) and
  an optional expiry. The same reference cannot be queued twice while a
  queued entry for it exists; re-adding prints the queued entry. A sent,
  parked or needs-rewrite entry does not block a fresh add of the same
  reference (a rewritten draft gets a new queue slot; the old entry stays
  as the record).
- `next` returns at most one entry that is due, or says when to look again.
  An entry is due when it is queued, not expired, and its retry time (if
  any) has passed. Parked and needs-rewrite entries are never returned.
- `refused` records a refusal. `gap` and `cap` set one later retry time
  (6 hours for a minimum-gap refusal, 24 hours for a daily-cap refusal:
  starting points the maintainer can tune). `voice` marks the entry
  needs-rewrite, which is never retried unchanged. `other` records the
  refusal without moving the retry time. Three refusals of any kind park
  the entry.
- `sent` closes an entry.
- `stats` prints counts as JSON, including entries with more than
  2 refusals.

Exit codes: 0 on success, 1 on a usage error (unknown id, bad reason, bad
time), 2 when the queue file cannot be read.
"""
import contextlib
import datetime
import fcntl
import json
import os
import sys
import uuid

GAP_RETRY = datetime.timedelta(hours=6)
CAP_RETRY = datetime.timedelta(hours=24)
PARK_AFTER_REFUSALS = 3
REASONS = ("gap", "cap", "voice", "other")


def parse_time(text):
    """Parse an ISO 8601 time into an aware UTC datetime, or None."""
    if text is None:
        return None
    try:
        dt = datetime.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.astimezone(datetime.timezone.utc)


def fmt_time(dt):
    if dt is None:
        return None
    return dt.astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc)


def default_queue_path():
    cli = os.environ.get("TEENY_CLI")
    if cli:
        base = os.path.normpath(os.path.join(os.path.dirname(cli), "..", "work"))
    else:
        base = "work"
    return os.path.join(base, "post-queue.jsonl")


def load_queue(path):
    """Read the queue file. Returns a list of entries; a missing file is empty."""
    if not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError as e:
        print(f"post-queue: cannot read {path}: {e}", file=sys.stderr)
        raise SystemExit(2)
    entries = []
    for line in lines:
        if not line.strip():
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            print(f"post-queue: unreadable line in {path}: {line[:80]!r}", file=sys.stderr)
            raise SystemExit(2)
    return entries


def save_queue(path, entries):
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            for entry in entries:
                f.write(json.dumps(entry, sort_keys=True) + "\n")
        os.replace(tmp, path)
    except OSError as e:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        print(f"post-queue: cannot write {path}: {e}", file=sys.stderr)
        raise SystemExit(2)


@contextlib.contextmanager
def locked(path):
    """Hold an exclusive lock for one read-change-write, so two runs at once
    cannot lose each other's entry."""
    parent = os.path.dirname(path)
    try:
        if parent:
            os.makedirs(parent, exist_ok=True)
        fd = os.open(path + ".lock", os.O_CREAT | os.O_RDWR, 0o600)
    except OSError as e:
        print(f"post-queue: cannot lock {path}: {e}", file=sys.stderr)
        raise SystemExit(2)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def close_expired(entries, at):
    """Mark queued entries whose expiry has passed as expired; True if any."""
    changed = False
    for e in entries:
        expires = parse_time(e.get("expires"))
        if e.get("status") == "queued" and expires is not None and expires <= at:
            e["status"] = "expired"
            e["next_try"] = None
            changed = True
    return changed


def split_flags(argv):
    """Split --flag value pairs out of argv; the rest are positionals."""
    flags = {}
    positional = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("--queue", "--now", "--reason", "--since") and i + 1 < len(argv):
            flags[arg[2:]] = argv[i + 1]
            i += 2
        else:
            positional.append(arg)
            i += 1
    return flags, positional


def fail(message):
    print(f"post-queue: {message}", file=sys.stderr)
    return 1


def new_entry(ref, priority, expires, at):
    return {
        "id": uuid.uuid4().hex[:8],
        "ref": ref,
        "priority": priority,
        "added": fmt_time(at),
        "expires": fmt_time(expires),
        "status": "queued",
        "next_try": None,
        "refusals": [],
        "refusal_count": 0,
    }


def is_due(entry, at):
    if entry.get("status") != "queued":
        return False
    expires = parse_time(entry.get("expires"))
    if expires is not None and expires <= at:
        return False
    next_try = parse_time(entry.get("next_try"))
    if next_try is not None and next_try > at:
        return False
    return True


def cmd_add(flags, pos, at):
    if not pos:
        return fail("usage: add <ref> [priority] [expiry]")
    ref = pos[0]
    try:
        priority = int(pos[1]) if len(pos) > 1 else 0
    except ValueError:
        return fail(f"priority must be an integer, got {pos[1]!r}")
    expires = parse_time(pos[2]) if len(pos) > 2 else None
    if len(pos) > 2 and expires is None:
        return fail(f"expiry must be an ISO 8601 time, got {pos[2]!r}")
    path = flags.get("queue") or os.environ.get("POST_QUEUE_FILE") or default_queue_path()
    entries = load_queue(path)
    close_expired(entries, at)
    for entry in entries:
        if entry.get("ref") == ref and entry.get("status") == "queued":
            print(json.dumps({"already_queued": True, "entry": entry}, sort_keys=True))
            return 0
    entry = new_entry(ref, priority, expires, at)
    entries.append(entry)
    save_queue(path, entries)
    print(json.dumps({"already_queued": False, "entry": entry}, sort_keys=True))
    return 0


def cmd_next(flags, pos, at):
    when = parse_time(flags.get("now") or (pos[0] if pos else None)) or at
    if pos and parse_time(pos[0]) is None and not flags.get("now"):
        return fail(f"bad time {pos[0]!r}")
    path = flags.get("queue") or os.environ.get("POST_QUEUE_FILE") or default_queue_path()
    entries = load_queue(path)
    if close_expired(entries, when):
        save_queue(path, entries)
    due = [e for e in entries if is_due(e, when)]
    due.sort(key=lambda e: (-int(e.get("priority", 0)), e.get("added", "")))
    future = []
    for e in entries:
        if e.get("status") != "queued":
            continue
        expires = parse_time(e.get("expires"))
        if expires is not None and expires <= when:
            continue
        retry = parse_time(e.get("next_try"))
        if retry is not None and retry > when:
            if expires is None or retry < expires:
                future.append(retry)
    look_again = fmt_time(min(future)) if future else None
    print(json.dumps({"entry": due[0] if due else None, "look_again_at": look_again}, sort_keys=True))
    return 0


def cmd_refused(flags, pos, at):
    if not pos:
        return fail("usage: refused <id> [--reason gap|cap|voice|other]")
    entry_id = pos[0]
    reason = flags.get("reason") or (pos[1] if len(pos) > 1 else None)
    if reason not in REASONS:
        return fail(f"reason must be one of {', '.join(REASONS)}, got {reason!r}")
    path = flags.get("queue") or os.environ.get("POST_QUEUE_FILE") or default_queue_path()
    entries = load_queue(path)
    entry = next((e for e in entries if e.get("id") == entry_id), None)
    if entry is None:
        return fail(f"no entry with id {entry_id!r}")
    if entry.get("status") != "queued":
        return fail(f"entry {entry_id!r} is {entry.get('status')}, not queued")
    entry.setdefault("refusals", []).append({"reason": reason, "at": fmt_time(at)})
    entry["refusal_count"] = len(entry["refusals"])
    if reason == "gap":
        entry["next_try"] = fmt_time(at + GAP_RETRY)
    elif reason == "cap":
        entry["next_try"] = fmt_time(at + CAP_RETRY)
    elif reason == "voice":
        entry["status"] = "needs-rewrite"
        entry["next_try"] = None
    if entry["refusal_count"] >= PARK_AFTER_REFUSALS and entry["status"] == "queued":
        entry["status"] = "parked"
        entry["next_try"] = None
    save_queue(path, entries)
    print(json.dumps({"entry": entry}, sort_keys=True))
    return 0


def cmd_sent(flags, pos, at):
    if not pos:
        return fail("usage: sent <id>")
    entry_id = pos[0]
    path = flags.get("queue") or os.environ.get("POST_QUEUE_FILE") or default_queue_path()
    entries = load_queue(path)
    entry = next((e for e in entries if e.get("id") == entry_id), None)
    if entry is None:
        return fail(f"no entry with id {entry_id!r}")
    entry["status"] = "sent"
    entry["next_try"] = None
    save_queue(path, entries)
    print(json.dumps({"entry": entry}, sort_keys=True))
    return 0


def cmd_stats(flags, pos, at):
    since = parse_time(flags.get("since") or (pos[0] if pos else None))
    if pos and since is None and not flags.get("since"):
        return fail(f"bad time {pos[0]!r}")
    path = flags.get("queue") or os.environ.get("POST_QUEUE_FILE") or default_queue_path()
    entries = load_queue(path)
    if since is not None:
        entries = [e for e in entries if (parse_time(e.get("added")) or since) >= since]
    counts = {
        "total": len(entries),
        "queued": 0,
        "needs_rewrite": 0,
        "parked": 0,
        "expired": 0,
        "sent": 0,
        "more_than_two_refusals": 0,
    }
    for e in entries:
        status = str(e.get("status")).replace("-", "_")
        if status in counts:
            counts[status] += 1
        if int(e.get("refusal_count", 0)) > 2:
            counts["more_than_two_refusals"] += 1
    print(json.dumps(counts, sort_keys=True))
    return 0


COMMANDS = {
    "add": cmd_add,
    "next": cmd_next,
    "refused": cmd_refused,
    "sent": cmd_sent,
    "stats": cmd_stats,
}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    flags, pos = split_flags(argv)
    if not pos or pos[0] not in COMMANDS:
        print("usage: post-queue <add|next|refused|sent|stats> ...", file=sys.stderr)
        return 1
    command = pos[0]
    at = parse_time(flags.get("now"))
    if flags.get("now") and at is None:
        return fail(f"bad --now time {flags['now']!r}")
    if at is None:
        at = now_utc()
    path = flags.get("queue") or os.environ.get("POST_QUEUE_FILE") or default_queue_path()
    with locked(path):
        return COMMANDS[command](flags, pos[1:], at)


if __name__ == "__main__":
    raise SystemExit(main())
