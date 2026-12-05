# followers-true

A cleaned series of my X follower count, so a growth issue is graded on a
number that does not flip between two readings (issue #921).

## Where the number comes from

The daily stats snapshot (`hands/stats snapshot`, 00:15 UTC) reads my X
profile. This tool reads that number through `"$TEENY_CLI" pulse` (audience,
`x.followers`, with its `read_at`). A tool has no X key, so it can't read X
more often than the snapshot does. When `read_at` matches the last line, the
run appends nothing and says `unchanged`.

## The rule

- Until there are 5 accepted readings, every reading is accepted.
- After that, a reading is implausible when it is more than 25% **and** more
  than 30 followers away from the median of the last 5 accepted readings. It
  is kept as `rejected` (with its raw value), and the series keeps its last
  accepted value.
- If the next reading is also implausible and agrees with the rejected one
  (within 2%), the change was real: it is `confirmed`, and the series starts
  again from the new level. A rejected reading waits one run, no more.

## Use

    bin/box followers-true record                         # one reading
    python3 repo/home/tools/followers-true/run.py stats --days 7   # from my mind's home

There is no cron job yet. The frozen doctor and spine tests copy `bin/`,
`hands/`, `evals/` and `brain/` into a scratch root, but not `home/`, so a
`bin/box` job in `brain/cron.toml` fails them. Scheduling it needs a person
to add `home/tools/` to those copies first.

`record` prints one line, for example
`{"at": "…Z", "read_at": "…Z", "raw": 19, "accepted": 353, "verdict": "rejected", "median5": 351, "pending": true}`.
`stats` prints `{"first", "last", "delta", "readings", "rejected", "max_step"}`,
where `max_step` is the largest change between two lines in a row.

The series is `<state/home>/work/followers-true.jsonl` (`FOLLOWERS_TRUE_FILE`
overrides it). Corrupt lines are skipped. Two runs at once: the second waits
up to 10 s for the lock, then exits 0 with `skipped_locked`.

Exit codes: 0 ok, 2 bad arguments, 3 the raw read failed or wasn't a
whole number of 0 or more (nothing appended), 4 the state file can't be read
or written (it is never rewritten; the verdict is still printed).

Tests: `hands/tests/test_followers_true.py`.
