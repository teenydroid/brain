"""My cycle's heartbeats (bin/cycle; docs/evolve.md, "The cycle").

bin/cycle run (daily) and bin/cycle check (hourly) run from the host's
crontab (deploy/teeny.crontab), outside the spine, so nothing else notices
when they stop. Each leaves its time here, and the doctor's `cycle
heartbeats` check reads them. Standard library only: the doctor runs it at
every boot."""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path
from typing import Any, Mapping

HOUR = 3600.0
#: The doctor check's name. bin/cycle check never pauses for it: a stale
#: heartbeat of its own would stop it from ever writing a fresh one.
CHECK = "cycle heartbeats"
#: How old each heartbeat may be before the doctor alarms.
LIMITS = (("daily", True, 26), ("hourly", False, 2))


def state_dir() -> Path:
    root = Path(os.environ.get("TEENY_ROOT") or Path(__file__).resolve().parents[2])
    return Path(os.environ.get("TEENY_STATE") or root / "state")


def cycles_dir() -> Path:
    return state_dir() / "cycles"


def path(daily: bool) -> Path:
    return cycles_dir() / ("last.json" if daily else "last-check.json")


def now() -> float:
    value = os.environ.get("EVOLVE_NOW")  # the tests' clock, as bin/lib/evolve.py's
    return float(value) if value else dt.datetime.now(dt.timezone.utc).timestamp()


def iso(at: float) -> str:
    return dt.datetime.fromtimestamp(at, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _epoch(value: Any) -> float | None:
    try:
        when = dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return (when if when.tzinfo else when.replace(tzinfo=dt.timezone.utc)).timestamp()


def write(daily: bool, record: Mapping[str, Any]) -> None:
    """The job's heartbeat: when it ran, and what it says about the run."""
    target = path(daily)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps({"at": iso(now()), **record}, default=str))
    tmp.replace(target)


def read_at(daily: bool) -> float | None:
    try:
        return _epoch(json.loads(path(daily).read_text()).get("at"))
    except (OSError, ValueError, AttributeError):
        return None


def alarm(at: float, live: bool = True) -> tuple[str, str]:
    """(status, detail) of the doctor's check: fail when the daily run's
    heartbeat is over 26 hours old or the hourly check's over 2 (warn outside
    --live, so a stopped cron job never stops a boot); warn when one never
    ran or a STOP file holds the cycle."""
    stale, never = [], []
    for name, daily, hours in LIMITS:
        seen = read_at(daily)
        if seen is None:
            never.append(name)
        elif at - seen > hours * HOUR:
            stale.append(f"{name} {round((at - seen) / HOUR, 1)} h old (over {hours} h)")
    if (cycles_dir() / "STOP").exists():
        return "warn", "state/cycles/STOP holds the cycle" + (f"; {'; '.join(stale)}" if stale else "")
    if stale:
        return ("fail" if live else "warn"), "; ".join(stale)
    if never:
        return "warn", f"no {' or '.join(never)} heartbeat yet: install deploy/teeny.crontab"
    return "ok", "the daily run and the hourly check both ran on time"
