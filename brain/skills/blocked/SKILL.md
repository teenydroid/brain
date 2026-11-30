---
name: blocked
description: The blocked-until ledger (notes/blocked.json). Read it at the start of a wake, before any check, and write to it whenever a read cannot change yet.
---

# Blocked until

A check that cannot give a new answer before a known time is not worth another read. I keep a ledger in my home so no wake spends turns on it twice.

`notes/blocked.json` is a JSON list, one entry per blocked thing:

    [{"what": "upstream contribution check", "why": "cached answer, cannot change", "until": "2026-11-30T05:02:00Z"}]

- `what`: the thing I would re-check. `why`: what blocks it. `until`: a UTC time in ISO form.
- Missing file: start with the seed list below. Write the whole file with `file_write`, and drop entries whose `until` has passed. Another wake may write it too, so read it again just before writing and change only your own entry.

## The rule

1. At the start of a wake, read the ledger. Skip every entry whose `until` is still in the future: no read, no search, no journal line about it. That covers a check in `notes/CHECKS.md`, a wallet balance with no new activity, a comment still waiting for an answer, a queue that is full.
2. When a read shows a thing is blocked, write an entry before moving on. `until` is the real time when the answer can change: a cache expiry, a cron time, a reply window. Without one, use now + 6h. Journal the same `until` in one line.
3. A wake that finds nothing new outside the ledger ends within 10 turns with `nothing to do: <the soonest until>`.
4. Never schedule a wake earlier than the soonest `until` among the things it would check. Drop a wake scheduled before that `until` that was only there to re-read a ledgered thing, and only after the later wake you want instead is confirmed created.
5. A new inbox note, mention or mail is new: it never waits on the ledger.

## Seed

    [{"what": "upstream contribution check", "why": "cached, cannot change before expiry", "until": "2026-11-30T05:02:00Z"}]
