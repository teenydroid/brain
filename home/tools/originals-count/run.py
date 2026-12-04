#!/usr/bin/env python3
"""Count my own original X posts per UTC day, from the own-post ledger.

    originals-count [--days N] [--json]

`--days N` is 1..30 (7 unless given): the last N UTC days including today.
Each day appears even when nothing went out, with 0 originals. `--json`
prints one JSON object; without it, one short line per day and a total.
Through bin/box, which passes only plain words, the same run is
`originals-count [N] [json]`: a bare number for the days, a bare `json`
for the JSON object.

The ledger is `x_posts` in state/hands.db (docs/hands.md, "x metrics"):
one row per own post, `kind` post/reply/quote/thread, `created_at` seconds
since the epoch, `quote_of` the post a quote quotes. What counts:

- kind `post` is an original (a thread's head included, once; its
  continuations are kind `thread` and are not own posts);
- kind `quote` of somebody else's post is a quote, tagged as one;
- kind `quote` of one of my own posts (`quote_of` names an id in the
  ledger) is neither an original nor a quote;
- replies, thread continuations and retweets are neither;
- an id is counted once, however many rows name it;
- a row without an id, a kind or a readable `created_at` is skipped and
  counted in `skipped`, and the run still exits 0.

Output (`--json`):

    {"days": [{"date": "2026-12-04", "originals": 2, "quotes": 1,
               "ids": ["101", "102", "104"]}, ...],
     "total": 3, "zero_days": 0, "skipped": 2, "source_ok": true}

`total` is originals across the window, `zero_days` the days with none,
`ids` the counted posts of the day (originals and quotes), oldest first.

Exit 0 counted; 2 bad arguments (usage on stderr); 3 the ledger could
not be read or is malformed, printing {"source_ok": false, "error": ...}
and no counts. A read waits at most 30 seconds on a locked ledger.

The ledger's path is `--db PATH`, `ORIGINALS_COUNT_DB`, `TEENY_ROOT`'s
state/hands.db, or this checkout's state/hands.db. `--now` is a time to
count as of, for tests (changed-since takes the same flag).

Boxed, this tool cannot count: bin/box jails a tool away from state/
(docs/mind.md, "Its own tools"), so the ledger read fails and the run
exits 3 with source_ok false. It counts where state/ is readable: the
mind's own shell, or a checkout with the ledger in it.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sqlite3
import sys
from pathlib import Path

#: How long a read waits on a locked ledger, in seconds.
LEDGER_TIMEOUT_SECS = 30
#: The kinds the ledger knows (posting_rules.SCHEMA's CHECK).
KINDS = ("post", "reply", "quote", "thread")


class LedgerError(Exception):
    """The ledger could not be read, or is not the ledger."""


def parse_time(value):
    if not isinstance(value, str):
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def parse_created_at(value):
    """A ledger `created_at` as seconds since the epoch, or None.

    The ledger stores seconds (posting_rules: "Times are seconds since the
    epoch"); the legacy ledger wrote ISO 8601, so a string that parses as
    either a number or a time counts, and anything else is unreadable."""
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        stamp = float(value)
    elif isinstance(value, str):
        try:
            stamp = float(value)
        except ValueError:
            parsed = parse_time(value)
            stamp = None if parsed is None else parsed.timestamp()
    else:
        return None
    if stamp is None:
        return None
    try:
        dt.datetime.fromtimestamp(stamp, tz=dt.timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None  # a time no calendar holds is unreadable, like none
    return stamp


def ledger_path(flags):
    configured = flags.get("db") or os.environ.get("ORIGINALS_COUNT_DB")
    if configured:
        return Path(configured)
    root = os.environ.get("TEENY_ROOT")
    if root:
        return Path(root) / "state" / "hands.db"
    # home/tools/originals-count/run.py -> the checkout
    return Path(__file__).resolve().parents[3] / "state" / "hands.db"


def read_rows(path):
    """The ledger's rows as (id, kind, quote_of, created_at)."""
    try:
        conn = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=LEDGER_TIMEOUT_SECS)
    except (sqlite3.Error, OSError, ValueError) as exc:
        raise LedgerError(f"cannot open {path}: {exc}") from exc
    try:
        has_table = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'x_posts'"
        ).fetchone()
        if has_table is None:
            raise LedgerError(f"{path} has no x_posts table")
        try:
            rows = conn.execute("SELECT id, kind, quote_of, created_at FROM x_posts").fetchall()
        except sqlite3.Error as exc:
            raise LedgerError(f"{path} is not the post ledger: {exc}") from exc
        return [(row[0], row[1], row[2], row[3]) for row in rows]
    except sqlite3.Error as exc:
        raise LedgerError(f"cannot read {path}: {exc}") from exc
    finally:
        conn.close()


def count(rows, days, now):
    """The per-day counts over the last `days` UTC days ending at `now`."""
    today = now.date()
    dates = [today - dt.timedelta(days=offset) for offset in range(days - 1, -1, -1)]
    start = dates[0]
    per_day = {date: {"date": date.isoformat(), "originals": 0, "quotes": 0, "ids": []} for date in dates}
    own_ids = {str(row[0]) for row in rows if row[0] not in (None, "")}
    skipped = 0
    seen: set[str] = set()
    counted = []
    for post_id, kind, quote_of, created_at in rows:
        at = parse_created_at(created_at)
        if post_id in (None, "") or kind in (None, "") or at is None:
            skipped += 1
            continue
        day = dt.datetime.fromtimestamp(at, tz=dt.timezone.utc).date()
        if day < start or day > today:
            continue
        if kind not in KINDS:
            continue
        post_id = str(post_id)
        if post_id in seen:
            continue
        seen.add(post_id)
        counted.append((at, post_id, kind, quote_of))
    for at, post_id, kind, quote_of in sorted(counted):
        day = dt.datetime.fromtimestamp(at, tz=dt.timezone.utc).date()
        bucket = per_day[day]
        if kind == "post":
            bucket["originals"] += 1
        elif kind == "quote" and not (quote_of and str(quote_of) in own_ids):
            bucket["quotes"] += 1
        else:
            continue
        bucket["ids"].append(post_id)
    days_out = [per_day[date] for date in dates]
    total = sum(day["originals"] for day in days_out)
    return {"days": days_out, "total": total,
            "zero_days": sum(1 for day in days_out if day["originals"] == 0),
            "skipped": skipped, "source_ok": True}


def _plural(count, word):
    return f"{count} {word}{'s' if count != 1 else ''}"


def text_report(result):
    lines = []
    for day in result["days"]:
        lines.append(f"{day['date']}: {_plural(day['originals'], 'original')}, "
                     f"{_plural(day['quotes'], 'quote')}")
    total = (f"total: {_plural(result['total'], 'original')} in {len(result['days'])} days, "
             f"{_plural(result['zero_days'], 'zero day')}")
    if result["skipped"]:
        total += f", {result['skipped']} skipped"
    lines.append(total)
    return "\n".join(lines) + "\n"


def split_flags(argv):
    flags, positional = {}, []
    i = 0
    while i < len(argv):
        if argv[i] in ("--json",):
            flags[argv[i][2:]] = True
            i += 1
        elif argv[i] in ("--days", "--db", "--now"):
            if i + 1 >= len(argv):
                raise ValueError(f"{argv[i]} needs a value")
            flags[argv[i][2:]] = argv[i + 1]
            i += 2
        elif argv[i].startswith("--"):
            raise ValueError(f"unknown flag {argv[i]}")
        else:
            positional.append(argv[i])
            i += 1
    # Plain words, for bin/box (which passes no flags): a bare number is
    # the days, a bare `json` asks for the JSON object.
    if len(positional) > 2:
        raise ValueError("takes at most a number of days and `json`")
    if positional:
        if "days" in flags:
            raise ValueError("give the days either as a number or with --days, not both")
        try:
            flags["days"] = str(int(positional[0]))
        except ValueError:
            raise ValueError(f"the days are a number 1..30, got {positional[0]!r}") from None
        if len(positional) == 2:
            if positional[1] != "json":
                raise ValueError(f"the second word is `json`, got {positional[1]!r}")
            if flags.get("json"):
                raise ValueError("give `json` either as a word or with --json, not both")
            flags["json"] = True
    return flags


def main(argv=None):
    try:
        flags = split_flags(list(sys.argv[1:] if argv is None else argv))
        days = int(flags.get("days", "7"))
        if not 1 <= days <= 30:
            raise ValueError("--days is 1..30")
        now = parse_time(flags["now"]) if "now" in flags else dt.datetime.now(dt.timezone.utc)
        if now is None:
            raise ValueError("bad --now time")
        result = count(read_rows(ledger_path(flags)), days, now)
    except ValueError as error:
        print(f"originals-count: usage: originals-count [--days N] [--json] [--db PATH] [--now TIME]"
              f" (or: originals-count [N] [json]): {error}",
              file=sys.stderr)
        return 2
    except LedgerError as error:
        print(json.dumps({"source_ok": False, "error": str(error)}, sort_keys=True))
        return 3
    if flags.get("json"):
        print(json.dumps(result, sort_keys=True))
    else:
        print(text_report(result), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
