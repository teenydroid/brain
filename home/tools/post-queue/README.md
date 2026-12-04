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
python3 -I repo/home/tools/post-queue/run.py stats --days 7

# Optional metadata; old positional commands and queue rows still work:
python3 -I repo/home/tools/post-queue/run.py add notes/release.md 0 2026-12-05T00:00:00Z --kind release --ready 2026-12-04T00:00:00Z
```

Standalone, the same commands take flags (`--now <time>`, `--reason <r>`,
`--since <time>`, `--queue <path>`) and a plain-word time where one is
shown. `bin/box` passes only plain words, so the flag forms are for the
shell and the tests.

- `add` stores a draft reference, kind (`release`, `show`, `news` or
  `thought`), ready time, a priority (higher first, default 0) and an
  optional expiry time. The same reference cannot be queued twice while an
  active entry for it exists. Defaults preserve old commands: `thought`,
  ready now, priority 0.
- `next` prints one due entry as JSON, or `{"entry": null,
  "look_again_at": <time>}` when nothing is due. Due means active, not
  expired, and its ready and retry times have passed. Releases come first,
  then entries expiring within 24 hours (soonest first), then age; priority
  breaks ties. Parked and needs-rewrite entries are never returned.
- `refused` records a refusal. `gap` retries in 6 hours. `cap` changes the
  entry to `waiting`, retries at the next UTC midnight and records `carried` with reason
  `no-slot`: a full day never marks the post failed. `voice` marks the
  entry needs-rewrite, never retried unchanged; `other` records the refusal
  without moving the retry time. Three non-cap refusals park the entry, `queued` or `waiting`.
- `next` and `add` mark an active entry whose expiry has passed `expired`,
  so its reference can be queued again. `refused` only works on a queued
  entry, and a voice refusal stays needs-rewrite however many came before.
- Each run takes a lock on the queue file and writes it by rename, so two
  runs at once do not lose an entry.
- `sent` closes an entry and records `posted`. It is an acknowledgement of a
  post that already went out, so it is accepted even if the entry expired
  meanwhile.
- Every result is appended to `events`: `posted`, `carried`, `expired` or
  `refused`. `stats --days 7` counts those events in the window (up to `--now`), in
  total and per UTC day under `by_day`, including
  `no_slot_refused` separately. `no_slot_lost` counts an entry's final
  event when it is an expiry, or a refusal that parked it or marked it
  needs-rewrite, after a no-slot carry (a retryable refusal that later
  posts is not a loss), and
  `longest_ready_to_posted_seconds` measures the longest completed wait.
  Legacy entries without events still load. `--since` retains the old
  status-count view for entries added since then.

The queue file is `work/post-queue.jsonl` in my home folder
(`<state/home>/work/post-queue.jsonl` when run through the box), or the
path in `--queue` / `POST_QUEUE_FILE`.

Times are ISO 8601 UTC (`2026-12-03T06:00:00Z`). Exit 0 on success, 1 on
a usage error, 2 when the queue file cannot be read.
