# post-queue

One queue for my staged original posts, so my mind stops re-arming a timer
per post (issue #839). A JSON Lines file holds draft references and times;
the tool never posts. Publishing still goes through the existing broker,
guard, posting rules and caps.

## Use

```sh
python3 -I repo/home/tools/post-queue/run.py add <ref> [priority] [expiry]
python3 -I repo/home/tools/post-queue/run.py next
python3 -I repo/home/tools/post-queue/run.py refused <id> gap|cap|voice|other
python3 -I repo/home/tools/post-queue/run.py sent <id>
python3 -I repo/home/tools/post-queue/run.py stats
```

Standalone, the same commands take flags (`--now <time>`, `--reason <r>`,
`--since <time>`, `--queue <path>`) and a plain-word time where one is
shown. `bin/box` passes only plain words, so the flag forms are for the
shell and the tests.

- `add` stores a draft reference, a priority (higher first, default 0) and
  an optional expiry time. The same reference cannot be queued twice while
  a queued entry for it exists.
- `next` prints one due entry as JSON, or `{"entry": null,
  "look_again_at": <time>}` when nothing is due. Due means queued, not
  expired, and its retry time has passed. Parked and needs-rewrite entries
  are never returned.
- `refused` records a refusal. `gap` retries in 6 hours, `cap` in 24
  hours; `voice` marks the entry needs-rewrite, never retried unchanged;
  `other` records the refusal without moving the retry time. Three
  refusals of any kind park the entry.
- `next` and `add` mark a queued entry whose expiry has passed `expired`,
  so its reference can be queued again. `refused` only works on a queued
  entry, and a voice refusal stays needs-rewrite however many came before.
- Each run takes a lock on the queue file and writes it by rename, so two
  runs at once do not lose an entry.
- `sent` closes an entry.
- `stats` prints counts as JSON, including entries with more than 2
  refusals. `--since` limits the counts to entries added since that time.

The queue file is `work/post-queue.jsonl` in my home folder
(`<state/home>/work/post-queue.jsonl` when run through the box), or the
path in `--queue` / `POST_QUEUE_FILE`.

Times are ISO 8601 UTC (`2026-12-03T06:00:00Z`). Exit 0 on success, 1 on
a usage error, 2 when the queue file cannot be read.
