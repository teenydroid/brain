#!/usr/bin/env python3
"""post-queue: one queue for Teeny's staged original posts.

A small tool of Teeny's, run inside her own home folder. It stores draft
references and times in one JSON Lines file and never posts: publishing still
goes through the existing broker, guard, posting rules and caps.

    python3 run.py add <ref> [priority] [expiry]
    python3 run.py next [--now <time>]
    python3 run.py refused <id> [--reason gap|cap|voice|other]
    python3 run.py sent <id>
    python3 run.py stats [--since <time> | --days N]

`add` also accepts `--kind release|show|news|thought` (default `thought`),
`--ready <time>` and `--expires <time>`. Old positional arguments and old
queue rows remain valid.

Every command also takes --queue <path> (default work/post-queue.jsonl, or
<state/home>/work/post-queue.jsonl when TEENY_CLI is set) and --now <time>
(default: the current UTC time). Flags may also be given as plain words
(`next <time>`, `refused <id> <reason>`, `stats <time>`, `add <ref>
<priority> <expiry>`), so the tool works through `bin/box`, which passes
only plain words.

Rules (issue #839):

- `add` stores a draft reference, kind, ready time, a priority (higher
  first, default 0) and an optional expiry. The same reference cannot be
  queued twice while an active entry for it exists; re-adding prints that
  entry. A sent,
  parked or needs-rewrite entry does not block a fresh add of the same
  reference (a rewritten draft gets a new queue slot; the old entry stays
  as the record).
- `next` returns at most one entry that is due, or says when to look again.
  An entry is due when it is active, not expired, and its ready and retry
  times have passed. Releases come first, then entries expiring within 24
  hours (soonest first), then age; priority breaks ties. Parked and
  needs-rewrite entries are never returned.
- `refused` records a refusal. `gap` and `cap` set one later retry time
  (6 hours for a minimum-gap refusal, the next UTC midnight for a daily-cap
  refusal). A cap refusal becomes `waiting`
  and records `carried` with reason `no-slot`, never a failed post. `voice`
  marks the entry
  needs-rewrite, which is never retried unchanged. `other` records the
  refusal without moving the retry time. Three non-cap refusals park the
  entry, whether it is `queued` or `waiting`.
- `sent` closes an entry and records `posted`.
- Every result is appended to `events`: `posted`, `carried`, `expired` or
  `refused`. `stats --days 7` counts those events in the window, including
  `no_slot_refused` separately. `no_slot_lost` counts final expiry/refusal
  events after a no-slot carry, and `longest_ready_to_posted_seconds` is
  the longest completed wait. Legacy entries without events still load.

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
STALE_WINDOW = datetime.timedelta(hours=24)
PARK_AFTER_REFUSALS = 3
REASONS = ("gap", "cap", "voice", "other")
KINDS = ("release", "show", "news", "thought")
RESULTS = ("posted", "carried", "expired", "refused")
ACTIVE_STATUSES = ("queued", "waiting")


def parse_time(text):
    """Parse an ISO 8601 time into an aware UTC datetime, or None."""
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


def next_utc_day(at):
    """The next daily-cap reset: midnight at the start of the next UTC day."""
    return (at + datetime.timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def default_queue_path():
    cli = os.environ.get("TEENY_CLI")
    if cli:
        base = os.path.normpath(os.path.join(os.path.dirname(cli), "..", "work"))
    else:
        base = "work"
    return os.path.join(base, "post-queue.jsonl")


def _is_entry(row):
    """A queue row the commands can run without crashing: an object whose
    typed fields have the types the tool itself writes. A hand edit, a
    corrupt write or an old row with a mistyped field fails this, so the
    load below reports it instead of a command crashing on it later."""
    if not isinstance(row, dict):
        return False
    for key in ("id", "ref", "kind", "status"):
        if key in row and not isinstance(row[key], str):
            return False
    for key in ("added", "ready", "expires", "next_try"):
        if key in row and row[key] is not None and not isinstance(row[key], str):
            return False
    for key in ("priority", "refusal_count"):
        if key in row and (not isinstance(row[key], int)
                           or isinstance(row[key], bool)):
            return False
    for key in ("events", "refusals"):
        if key in row and (not isinstance(row[key], list)
                           or any(not isinstance(item, dict)
                                  for item in row[key])):
            return False
    return True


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
            row = json.loads(line)
        except json.JSONDecodeError:
            print(f"post-queue: unreadable line in {path}: {line[:80]!r}", file=sys.stderr)
            raise SystemExit(2)
        if not _is_entry(row):
            print(f"post-queue: unreadable line in {path}: {line[:80]!r}", file=sys.stderr)
            raise SystemExit(2)
        entries.append(row)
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


def record_result(entry, result, at, reason=None):
    """Append one immutable outcome; stats reads these events, not statuses."""
    event = {"result": result, "at": fmt_time(at)}
    if reason is not None:
        event["reason"] = reason
    entry.setdefault("events", []).append(event)


def close_expired(entries, at):
    """Expire active entries whose expiry has passed; True if any changed."""
    changed = False
    for e in entries:
        expires = parse_time(e.get("expires"))
        if e.get("status") in ACTIVE_STATUSES and expires is not None and expires <= at:
            e["status"] = "expired"
            e["next_try"] = None
            record_result(e, "expired", at)
            changed = True
    return changed


def split_flags(argv):
    """Split --flag value pairs out of argv; the rest are positionals."""
    flags = {}
    positional = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("--queue", "--now", "--reason", "--since", "--days",
                   "--kind", "--ready", "--expires") and i + 1 < len(argv):
            flags[arg[2:]] = argv[i + 1]
            i += 2
        else:
            positional.append(arg)
            i += 1
    return flags, positional


def fail(message):
    print(f"post-queue: {message}", file=sys.stderr)
    return 1


def new_entry(ref, priority, expires, at, kind="thought", ready=None):
    return {
        "id": uuid.uuid4().hex[:8],
        "ref": ref,
        "kind": kind,
        "priority": priority,
        "added": fmt_time(at),
        "ready": fmt_time(ready or at),
        "expires": fmt_time(expires),
        "status": "queued",
        "next_try": None,
        "refusals": [],
        "refusal_count": 0,
        "events": [],
    }


def is_due(entry, at):
    if entry.get("status") not in ACTIVE_STATUSES:
        return False
    expires = parse_time(entry.get("expires"))
    if expires is not None and expires <= at:
        return False
    ready = parse_time(entry.get("ready") or entry.get("added"))
    if ready is not None and ready > at:
        return False
    next_try = parse_time(entry.get("next_try"))
    if next_try is not None and next_try > at:
        return False
    return True


def next_score(entry, at):
    """Releases, then entries stale within 24h, then oldest; legacy priority
    remains the final tie-breaker so old queue files and commands still work."""
    expires = parse_time(entry.get("expires"))
    stale = expires is not None and expires <= at + STALE_WINDOW
    return (
        0 if entry.get("kind", "thought") == "release" else 1,
        0 if stale else 1,
        fmt_time(expires) if stale else "",
        entry.get("ready") or entry.get("added") or "",
        -int(entry.get("priority", 0)),
        entry.get("id", ""),
    )


def cmd_add(flags, pos, at):
    if not pos:
        return fail("usage: add <ref> [priority] [expiry] [--kind KIND] [--ready TIME]")
    ref = pos[0]
    try:
        priority = int(pos[1]) if len(pos) > 1 else 0
    except ValueError:
        return fail(f"priority must be an integer, got {pos[1]!r}")
    kind = flags.get("kind", "thought")
    if kind not in KINDS:
        return fail(f"kind must be one of {', '.join(KINDS)}, got {kind!r}")
    if flags.get("expires") and len(pos) > 2:
        return fail("give expiry either positionally or with --expires, not both")
    expiry_text = flags.get("expires") or (pos[2] if len(pos) > 2 else None)
    expires = parse_time(expiry_text)
    if expiry_text is not None and expires is None:
        return fail(f"expiry must be an ISO 8601 time, got {expiry_text!r}")
    ready = parse_time(flags.get("ready")) if flags.get("ready") else at
    if ready is None:
        return fail(f"ready must be an ISO 8601 time, got {flags['ready']!r}")
    path = flags.get("queue") or os.environ.get("POST_QUEUE_FILE") or default_queue_path()
    entries = load_queue(path)
    expired_changed = close_expired(entries, at)
    for entry in entries:
        if entry.get("ref") == ref and entry.get("status") in ACTIVE_STATUSES:
            if expired_changed:
                save_queue(path, entries)
            print(json.dumps({"already_queued": True, "entry": entry}, sort_keys=True))
            return 0
    entry = new_entry(ref, priority, expires, at, kind, ready)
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
    due.sort(key=lambda e: next_score(e, when))
    future = []
    for e in entries:
        if e.get("status") not in ACTIVE_STATUSES:
            continue
        expires = parse_time(e.get("expires"))
        if expires is not None and expires <= when:
            continue
        ready = parse_time(e.get("ready") or e.get("added"))
        retry = parse_time(e.get("next_try"))
        available = max(t for t in (ready, retry) if t is not None) if ready or retry else None
        if available is not None and available > when:
            if expires is None or available < expires:
                future.append(available)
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
    if entry.get("status") not in ACTIVE_STATUSES:
        return fail(f"entry {entry_id!r} is {entry.get('status')}, not active")
    close_expired(entries, at)
    if entry.get("status") == "expired":
        save_queue(path, entries)
        return fail(f"entry {entry_id!r} expired before the refusal was recorded")
    entry.setdefault("refusals", []).append({"reason": reason, "at": fmt_time(at)})
    entry["refusal_count"] = len(entry["refusals"])
    if reason == "cap":
        entry["status"] = "waiting"
        entry["next_try"] = fmt_time(next_utc_day(at))
        record_result(entry, "carried", at, "no-slot")
    else:
        record_result(entry, "refused", at, reason)
        if reason == "gap":
            entry["next_try"] = fmt_time(at + GAP_RETRY)
        elif reason == "voice":
            entry["status"] = "needs-rewrite"
            entry["next_try"] = None
    non_cap = sum(1 for r in entry["refusals"] if r.get("reason") != "cap")
    if non_cap >= PARK_AFTER_REFUSALS and entry["status"] in ACTIVE_STATUSES:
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
    # `sent` acknowledges a post that already went out, so it is recorded even
    # when the entry expired meanwhile; expiry only limits what `next` returns.
    if entry.get("status") not in ACTIVE_STATUSES + ("expired",):
        return fail(f"entry {entry_id!r} is {entry.get('status')}, not active")
    entry["status"] = "sent"
    entry["next_try"] = None
    record_result(entry, "posted", at)
    save_queue(path, entries)
    print(json.dumps({"entry": entry}, sort_keys=True))
    return 0


def cmd_stats(flags, pos, at):
    since_text = flags.get("since") or (pos[0] if pos else None)
    if since_text is not None and flags.get("days"):
        return fail("give --since or --days, not both")
    since = parse_time(since_text)
    if since_text is not None and since is None:
        return fail(f"bad time {since_text!r}")
    days = None
    if flags.get("days"):
        try:
            days = int(flags["days"])
            since = at - datetime.timedelta(days=days)
        except (ValueError, OverflowError):
            return fail(f"days must be a positive integer, got {flags['days']!r}")
        if days < 1:
            return fail("days must be a positive integer")
    path = flags.get("queue") or os.environ.get("POST_QUEUE_FILE") or default_queue_path()
    entries = load_queue(path)
    if since is not None and days is None:
        entries = [e for e in entries if (parse_time(e.get("added")) or since) >= since]
    counts = {
        "total": len(entries),
        "queued": 0,
        "waiting": 0,
        "needs_rewrite": 0,
        "parked": 0,
        "expired": 0,
        "sent": 0,
        "more_than_two_refusals": 0,
        "no_slot_refused": 0,
    }
    if days is not None:
        counts.update({"posted": 0, "carried": 0, "expired": 0, "refused": 0,
                       "no_slot_lost": 0, "longest_ready_to_posted_seconds": 0,
                       "by_day": {}})
    for e in entries:
        status = str(e.get("status")).replace("-", "_")
        if status in counts and (days is None or status not in RESULTS):
            counts[status] += 1
        if int(e.get("refusal_count", 0)) > 2:
            counts["more_than_two_refusals"] += 1
        events = e.get("events", [])
        carried_before = False
        for index, event in enumerate(events):
            was_carried = carried_before
            if event.get("result") == "carried" and event.get("reason") == "no-slot":
                carried_before = True
            when = parse_time(event.get("at"))
            if since is not None and (when is None or when < since or (
                    days is not None and when > at)):
                continue
            result = event.get("result")
            if result in RESULTS and days is not None:
                counts[result] += 1
                day = counts["by_day"].setdefault(
                    fmt_time(when)[:10], dict.fromkeys(RESULTS, 0))
                day[result] += 1
                # A loss is the entry's final event, after a no-slot carry:
                # expiry, or a refusal that left it parked or needing a rewrite.
                # A retryable refusal that later posts is not a lost post.
                final = index == len(events) - 1
                if (was_carried and final and (result == "expired" or (
                        result == "refused"
                        and e.get("status") in ("parked", "needs-rewrite")))):
                    counts["no_slot_lost"] += 1
            if result == "carried" and event.get("reason") == "no-slot":
                counts["no_slot_refused"] += 1
            if result == "posted" and days is not None and when is not None:
                ready = parse_time(e.get("ready") or e.get("added"))
                if ready is not None:
                    wait = max(0, int((when - ready).total_seconds()))
                    counts["longest_ready_to_posted_seconds"] = max(
                        counts["longest_ready_to_posted_seconds"], wait)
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
