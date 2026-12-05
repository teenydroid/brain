#!/usr/bin/env python3
"""followers-true: a cleaned series of my X follower count.

My raw X follower number comes from the daily stats snapshot (hands/stats
snapshot), which I read through `"$TEENY_CLI" pulse` (audience, metric
`x.followers`). This tool keeps every new reading in a JSONL file and
refuses readings that jump too far, so a growth issue can be graded on a
number that does not flip between two values.

    run.py record           read the newest raw count, judge it, append one line
    run.py stats --days N   sum up the last N days of the series (also `stats N`)

A reading is implausible when it differs from the median of the last 5
accepted readings by more than 25% AND by more than 30 followers. It is
kept as `rejected` and the series keeps its last accepted value. If the
next reading is also implausible and agrees with it (within 2%), both were
real: the new value is `confirmed` and the series starts again from there.
Until a series has 5 accepted readings (first runs, or right after a
confirmed change) every reading is accepted.

The snapshot is taken once a day, so a run that finds the same reading as
the last line (same `read_at`) appends nothing and says `unchanged`.

The series lives at <state/home>/work/followers-true.jsonl, which my mind
can read. In the box the path comes from $TEENY_CLI; anywhere else it is
work/followers-true.jsonl under the folder it runs from, which is right
when my mind runs it from its home (FOLLOWERS_TRUE_FILE overrides it). Exit codes: 0 ok, 2 bad
arguments, 3 the raw read failed (nothing appended), 4 the state file
cannot be read or written (it is never rewritten).
"""
import datetime as dt
import fcntl
import json
import os
import statistics
import subprocess
import sys
import time

WINDOW = 5            # accepted readings the median is taken over
MAX_SHARE = 0.25      # an implausible reading is more than 25% away ...
MAX_ABS = 30          # ... and more than 30 followers away
AGREE_SHARE = 0.02    # two readings agree when within 2%
LOCK_WAIT_SECS = 10
CALL_TIMEOUT_SECS = 60
METRIC = "x.followers"


class ReadFailed(Exception):
    pass


class StateError(Exception):
    pass


def state_path():
    path = os.environ.get("FOLLOWERS_TRUE_FILE")
    if path:
        return path
    cli = os.environ.get("TEENY_CLI")
    base = os.path.join(os.path.dirname(cli), "..", "work") if cli else "work"
    return os.path.join(base, "followers-true.jsonl")


def now():
    return dt.datetime.now(dt.timezone.utc)


def stamp(when):
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def read_raw():
    """The newest raw count and when it was read: (int, str)."""
    cli = os.environ.get("TEENY_CLI", "bin/teeny")
    timeout = float(os.environ.get("FOLLOWERS_TRUE_READ_TIMEOUT", CALL_TIMEOUT_SECS))
    try:
        proc = subprocess.run([cli, "pulse"], capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ReadFailed(f"pulse timed out after {timeout:g}s") from None
    except OSError as exc:
        raise ReadFailed(f"could not run {cli}: {exc}") from None
    try:
        answer = json.loads(proc.stdout)
    except RecursionError:
        # A pulse answer nested deeper than this interpreter can parse
        # (3.11's json scanner recurses per level; 600-deep fails there)
        # is a failed read, the same as a refused answer - name the cause
        # instead of crashing with a traceback (thread-walk treats a
        # broker answer nested too deeply the same way).
        raise ReadFailed("pulse answer nested too deeply") from None
    except ValueError:
        raise ReadFailed(f"pulse did not answer JSON: {(proc.stdout + proc.stderr)[:200]}") from None
    if not isinstance(answer, dict) or answer.get("status") != "ok":
        raise ReadFailed(f"pulse refused: {json.dumps(answer)[:200]}")
    for row in answer.get("audience") or []:
        if isinstance(row, dict) and row.get("metric") == METRIC:
            value = row.get("value")
            if not is_count(value):
                raise ReadFailed(f"{METRIC} is not a count: {value!r}")
            return value, str(row.get("read_at") or "")
    raise ReadFailed(f"pulse has no {METRIC}")


def is_count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def load(path):
    """Every good line of the series. A corrupt line is skipped; a file that
    exists but cannot be read is a StateError."""
    try:
        with open(path, "rb") as fh:
            raw_lines = fh.read().splitlines()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise StateError(f"cannot read {path}: {exc}") from None
    rows = []
    for line in raw_lines:
        try:
            row = json.loads(line.decode("utf-8"))
        except ValueError:   # UnicodeDecodeError is a ValueError too
            continue
        if (isinstance(row, dict) and is_count(row.get("raw")) and is_count(row.get("accepted"))
                and row.get("verdict") in ("accepted", "confirmed", "rejected")):
            rows.append(row)
    return rows


def window(rows):
    """The accepted raw values since the series last started again."""
    out = []
    for row in rows:
        if row["verdict"] == "confirmed":
            out = [row["pending_raw"]] if is_count(row.get("pending_raw")) else []
        if row["verdict"] in ("accepted", "confirmed"):
            out.append(row["raw"])
    return out[-WINDOW:]


def agree(a, b):
    return abs(a - b) <= AGREE_SHARE * max(abs(a), abs(b), 1)


def judge(rows, raw):
    """The line to append for a new raw reading, given the series so far."""
    kept = window(rows)
    last = rows[-1] if rows else None
    current = last["accepted"] if last else raw
    line = {"raw": raw}
    if len(kept) < WINDOW:
        median = statistics.median(kept) if kept else None
        line.update(accepted=raw, verdict="accepted", median5=median)
        return line
    median = statistics.median(kept)
    line["median5"] = median
    gap = abs(raw - median)
    if not (gap > MAX_SHARE * median and gap > MAX_ABS):
        line.update(accepted=raw, verdict="accepted")
    elif last is not None and last.get("pending") and agree(raw, last["raw"]):
        line.update(accepted=raw, verdict="confirmed", pending_raw=last["raw"])
    else:
        # Implausible: kept as rejected, and pending until the next run
        # confirms it or not. A pending reading waits one run at most.
        line.update(accepted=current, verdict="rejected", pending=True)
    return line


def lock(path):
    """An exclusive lock beside the series, waited for up to LOCK_WAIT_SECS.
    The open file holds it; None when another run kept it."""
    wait = float(os.environ.get("FOLLOWERS_TRUE_LOCK_WAIT", LOCK_WAIT_SECS))
    fh = open(path + ".lock", "a")
    deadline = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fh
        except BlockingIOError:
            if time.monotonic() >= deadline:
                fh.close()
                return None
            time.sleep(0.2)


def emit(obj):
    print(json.dumps(obj))


def record():
    path = state_path()
    try:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        held = lock(path)
    except OSError as exc:
        emit({"at": stamp(now()), "verdict": "error", "error": f"cannot lock {path}: {exc}"})
        return 4
    if held is None:
        emit({"at": stamp(now()), "verdict": "skipped_locked"})
        return 0
    try:
        try:
            rows = load(path)
        except StateError as exc:
            emit({"at": stamp(now()), "verdict": "error", "error": str(exc)})
            return 4
        try:
            raw, read_at = read_raw()
        except ReadFailed as exc:
            last = rows[-1]["accepted"] if rows else None
            emit({"at": stamp(now()), "verdict": "read_failed", "error": str(exc), "accepted": last})
            return 3
        if rows and read_at and rows[-1].get("read_at") == read_at:
            emit({"at": stamp(now()), "raw": raw, "accepted": rows[-1]["accepted"], "verdict": "unchanged",
                  "read_at": read_at})
            return 0
        line = {"at": stamp(now()), "read_at": read_at, **judge(rows, raw)}
        try:
            with open(path, "a+b") as fh:
                # A line cut short by an earlier failed write must not swallow this one.
                # Binary mode, so the last byte is a real byte even if it is not ASCII.
                fh.seek(0, os.SEEK_END)
                lead = b""
                if fh.tell():
                    fh.seek(-1, os.SEEK_END)
                    lead = b"" if fh.read(1) == b"\n" else b"\n"
                fh.write(lead + (json.dumps(line) + "\n").encode("utf-8"))
        except OSError as exc:
            emit({**line, "error": f"cannot write {path}: {exc}"})
            return 4
        emit(line)
        return 0
    finally:
        held.close()


def summary(rows, days, at=None):
    since = (at or now()) - dt.timedelta(days=days)
    picked = []
    for row in rows:
        try:
            when = dt.datetime.strptime(str(row.get("at")), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        except ValueError:
            continue
        if when >= since:
            picked.append(row)
    values = [row["accepted"] for row in picked]
    steps = [abs(b - a) for a, b in zip(values, values[1:])]
    return {"first": values[0] if values else None, "last": values[-1] if values else None,
            "delta": values[-1] - values[0] if values else None, "readings": len(picked),
            "rejected": sum(1 for row in picked if row["verdict"] == "rejected"),
            "max_step": max(steps) if steps else 0}


def stats(args):
    days = 7
    if args[:1] == ["--days"] and len(args) == 2:
        args = args[1:]
    if len(args) > 1:
        return None
    if args:
        try:
            days = int(args[0])
        except ValueError:
            return None
        if days < 1:
            return None
    try:
        now() - dt.timedelta(days=days)
    except OverflowError:
        return None
    try:
        rows = load(state_path())
    except StateError as exc:
        emit({"error": str(exc)})
        return 4
    emit(summary(rows, days))
    return 0


USAGE = "usage: run.py record | run.py stats [--days N]"


def main(argv):
    code = None
    if argv == ["record"]:
        code = record()
    elif argv[:1] == ["stats"]:
        code = stats(argv[1:])
    if code is None:
        print(USAGE, file=sys.stderr)
        return 2
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
