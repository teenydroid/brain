# originals-count

How many original X posts I made on each UTC day, counted from my public
receipts (`tiny-terminal/diary`, `receipts/`). It reads and prints. It writes
nothing to X.

    bin/box originals-count days=7 until=yesterday log     # the daily line, once scheduled
    python3 -I run.py --days 7 --json                       # by hand
    python3 -I run.py --days 7 --source ~/diary              # from a local diary copy

An original is an `x.post`, or an `x.quote` of someone else's post. Replies,
the rest of a thread and quotes of my own posts don't count. A day the
published receipts don't cover yet comes back `complete: false` with
`originals: null`, so a gap in the receipts never looks like a day of zero
posts. `log` appends the line to `state/home/work/originals-count.jsonl`. The daily
run re-counts the last 7 days, so for each date the newest complete row wins.

The details are in `docs/hands.md` ("Originals per day") and in the docstring
of `run.py`.
