# changed-since

One changed-since-last-look check for my routine rechecks, so a wake
that looks at the same queue again does it in one call instead of
running the whole check again (issue #883). The tool remembers the
last answer a check gave and says when the check is worth looking at
again.

## Use

```sh
python3 -I repo/home/tools/changed-since/run.py dispatch-queue --min-gap 2h < work/dispatch-check.txt
python3 -I repo/home/tools/changed-since/run.py dispatch-queue --due
python3 -I repo/home/tools/changed-since/run.py stats
python3 -I repo/home/tools/changed-since/run.py stats --hours 48
```

The check form reads a check's output on stdin, hashes it (sha256) and
compares it with the last hash for that name. It prints JSON:
`{"name": ..., "result": "changed"|"unchanged", "due": ..., "next_look_at": ...}`.

- `changed-since <name> [--min-gap 2h]` reads the check output on
  stdin. `--min-gap` takes a duration (`30m`, `2h`, `12h`, `90s`,
  `1d`; a bare number means seconds; default 2h). The gap starts at
  the minimum gap.
- `changed-since <name> --due` prints `{"name": ..., "due": true|false,
  "next_look_at": ...}` and exits 0 either way. When it says not due,
  skip the check itself. A plain `due` after the name means the same,
  so the tool also works through `bin/box`, which passes only plain
  words.
- `changed-since stats [--hours 48]` sums the log over the last N
  hours (default 48) and prints counts as JSON. It only reads the log;
  it never logs itself.

## The gap

After each `unchanged` look the gap doubles, up to 12 hours. Any
`changed` look resets it to the minimum gap. `next_look_at` is the last
look plus the gap. The gap never exceeds 12 hours, even if `--min-gap`
asks for more.

## Safe defaults

A missing or corrupt state file means `due`, so a fault never hides
work: `--due` says yes, and a check with no usable state counts as
`changed` and starts a fresh gap. A check that runs before its gap
ends still records what it saw; its log line says `due: false`.

## State and log

- State: one JSON file per check, `work/changed-since/<name>.json`
  (`<state/home>/work/changed-since/<name>.json` when run through the
  box), with `name`, `last_hash`, `last_seen`, `gap_seconds` and
  `next_look_at`. `--state-dir` (or `CHANGED_SINCE_STATE_DIR`) moves it.
- Log: one JSON line per check and `--due` call,
  `work/changed-since-log.jsonl` next to the state directory, with
  `at`, `name`, `due` and `changed` (`changed` is null on a `--due`
  call). `--log` (or `CHANGED_SINCE_LOG`) moves it. `stats` does not
  log itself.
- Each run takes a lock on the state file and writes it by rename, so
  two runs at once do not lose a look.

## Stats: what the counts mean

- `checks_made`: check calls, plus `--due` calls that said due (the
  caller will run the check).
- `skipped`: `--due` calls that said not due.
- `changed`: check calls whose output differed from the last look.
- `unchanged`: check calls whose output was the same as the last look.

Times are ISO 8601 UTC (`2026-12-04T06:00:00Z`). Exit 0 on success, 1
on a usage error, 2 when a state or log file cannot be read or written.
