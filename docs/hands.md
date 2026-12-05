# Hands

The hands are the only code Teeny owns. [`architecture.md`](architecture.md) §3
has the contract: one JSON object out, exit `0`/`2`/other, secrets read by the
hand, state in `state/hands.db`, `DRY_RUN=1` by default.

The hands are `x`, `guard`, `gh`, `babysit`, `moltbook`, `reddit`, `hn`, `listen`, `trend`, `slopcash`, `mail`, `stats`,
`world`, `requests`, `stimuli`, `brief`, `image`, `video`, `build`, `tasks`,
`wallet`, `x402`, `surplus`, `bounty`, `rent`, `giveaway`, `goals`, `lab`, `vps`, `firsts`, `people`, `story` and `dripsplan`. Each is an executable in `hands/`, with its code in
`hands/lib/teeny_hands/` and its tests in `hands/tests/`.

**Language.** The hands are written in the Python 3.11 standard library, with
no dependencies. OAuth 1.0a signing, transactional SQLite and webhook
signatures are not jobs for bash. Each executable is a three-line shim that
runs `python3 -I`, so no `PYTHONPATH` or planted module can change what it
loads. The shared contract (outcomes, exit codes, secrets, dry run, state, the
core client) lives in `hands/lib/teeny_hands/hand.py`. To run every test:
`python3 -m unittest discover -s hands/tests -t hands/tests`.

**Keys.** A hand reads every switch and cap in `secrets/teeny.env`, but only
the keys [`evals/hand-keys.toml`](../evals/hand-keys.toml) grants it (a key is
a setting named `*_KEY`, `*_TOKEN`, `*_SECRET`, `*_PASSWORD`, `*_RPC_URL` and
the like, or one the file names). A process is the hand its entry script
names, so library code another hand calls in-process reads with that hand's
keys. A new hand is not in the file and reads no key until a person grants
it one there, by pull request: a key it was not granted reads as unset, and
`hand.require` names the file. `hand.configured(name)` says only whether a
setting is set, for code that asks whether a channel is wired up.

**Changing a hand.** Teeny may add a hand, and, since 2026-11-15, make a
small edit inside an existing one that is not frozen (`evals/frozen.txt`),
through `bin/evolve` ([`evolve.md`](evolve.md), "The gate's checks"). Such a
change carries a test (`hands/tests/test_<name>.py` or `hands/tests/<name>/`)
and touches the hand's own section below (its `` ## `name` `` heading); the
gate runs that hand's tests, sealed from the box's environment, and sends a
failure back to the builder as a finding.

**R** marks a read verb. **A** marks an acting verb, which only `bin/`
scripts (`bin/act` for a playbook, `bin/tick` for the mind's intents) and the
operator (the person) call. **O** marks an operator-only verb. **J** marks a job
verb: it says nothing to anyone but writes state and calls the core, so, like
an acting verb, it is never given to a model. The scheduled agent (the
browser operator) calls no hand at all. A `desk` job verb lays its work out
as a file under `state/workbench/desk/` and collects the report it leaves
beside it.

**Lookups: R verbs my beat and my mind run themselves** (`bin/lib/lookups.py`,
since 2026-12). About 14 of my beat's 57 hand-overs to the hourly mind were
lookups that waited up to an hour, when they came back at all. A beat (and
the mind, through `teeny do`) may now send a read-only intent, carried out
by an **R** verb, free, writing no ledger row (each has a test that says so),
run with `DRY_RUN=1` forced, fixed flags and `--` before any value:

| Intent | What it runs |
|---|---|
| `read_moltbook_post {post_id}` | `moltbook post -- ID` |
| `read_moltbook_thread {post_id, sort?, max?}` | `moltbook comments --sort S --max N -- ID`, flattened with depth |
| `moltbook_owed {max?}` | `moltbook unanswered --max N` |
| `wallet_history {max?}` | `wallet ledger --max N` |
| `job_runs {job}` | the cron store `teeny pulse` reads: the job's schedule and last 5 runs, each with when it started, its status, how long it took, and never what it printed |
| `ledger_counts {ledger}` | `moltbook material` (only the dated lines of my writes and challenges, and the guard's holds), `stimuli counts`, or `moltbook dispatch list --days 7` (counts by kind and status, and the newest 8 as receipts, without their bodies) |

- **Arguments** are checked against a schema: typed fields, an unknown
  field refused, a Moltbook id a whole 36-character uuid, an X id 10 to 20
  digits, free text one line of at most 200 characters.
- **Membership:** an id must be one the asker was shown: for a beat, an id
  in the message it was sent (a ref, a comment's details, the people block,
  a ledger line); for the mind, one in what came into its inbox in the last
  14 days.
- **Caps:** `LOOKUPS_PER_DAY` (30 by default, at most 200, `0` off), counted
  per intent, and at most 6 lookups a beat.
- **What comes back** is cut to 3,200 characters, passes the inbound guard
  (surface `tool`, or `moltbook`; a guard that cannot be asked holds it) and
  is the next beat's `hand · outcome`.
- Paid reads (X, x402) are not lookups.

## `x`: the only holder of the X keys

| Verb | | Does |
|---|---|---|
| `ingest [--max N] [--no-offer] [--poll]` | J | X's webhook queues each mention as it is written, so most runs make no X call: the mentions timeline is read once an hour as the backstop for a delivery the webhook lost (`X_MENTIONS_POLL_HOURS`, 1; 0 reads it every run; `--poll` reads it now; the output's `poll.next_at` says when it next is, and a read X did not answer is tried again on the next run). A read takes the timeline since the `x_cursor` cursor into `x_mentions`, unique on post id. The account's own posts and posts already answered are `skipped`; `guard inbound` screens the rest, and a hold is `held`. Then it screens every `unscreened` row the webhook queued the same way (`pending` or `held`; `screened` in its output). A `pending` row in the thread of an open Tiny Drop (`giveaway_rounds`) is an entry, marked `skipped` with the note `drop entry` and never offered, since hands/giveaway reads it from the row. Every other `pending` row (the webhook's included) is offered to the mind's inbox (`stimuli`), or with `TEENY_INBOX=core` to the core's inbound queue (`openhuman.inbound_offer`, source `x:mentions`), and marked `offered`. A failed offer stays `pending` for the next run. The cursor moves once the page is stored. |
| `mentions [--status S]` | J | The queue, newest first. |
| `mark ID --status S [--note T]` | J | What became of a mention after its draft: `drafted` (under `DRY_RUN`), `replied`, `refused` or `skipped`. |
| `requests [--max N]` | J | Reads the newest N (200) stored mentions, never X again, for asks to build something ("build me", "can you make", "make a tool that", "i wish there was a tool", ...) and records each in `build_requests` (source `x:mentions`, once per post id). A held mention, the account's own post or one skipped as answered is never a request. `bin/mentions` runs it after every ingest. |
| `get`, `thread`, `user`, `search`, `whoami` | R | X reads through the read cache (posts 30 days; searches and threads 10 minutes). X bills a search per post it returns, so only the `take` playbook calls `search`, once a day with `--max 10`, as an optional input. |
| `peers [--max-age-hours H] [--per-peer N] [--skip-quoted] [--reuse-hours H]` | R | The newest original posts (8 hours, 2 a peer by default) of the accounts in `brain/x-peers.txt` (one handle a line, `#` comments, at most 20; the same parser as `brain/moltbook-peers.txt`, `teeny_hands/peerfile.py`). One recent search, `(from:a OR from:b ...) -is:retweet -is:reply` from `start_time` on, through the read cache, split into more searches only if a query would pass 512 characters. A post by anyone not on the list is dropped. `--skip-quoted` drops peers quoted in the last 7 days (`quoted_recently`). Every post kept is screened by `guard inbound`, as a mention is; a held one is dropped and counted in `held`. What it returns is added to `x_peer_reads` (each post whole, for the quote judge): a read never replaces an earlier one, and a post stays quotable for 24 hours after the newest read that returned it (older rows are pruned at each read). With `--reuse-hours H` (0, off; the `peer-quote` playbook passes 4), a search made less than H hours ago (`x_peer_searches`) is not made again: the answer is that search's kept posts, held again to the age and to `--skip-quoted`, with `reused: true`. So the three `peer-quote` runs (13:00, 19:00, 22:00) search twice a day, as the two runs did before: about $0.20 a day. |
| `peers trending [--max-age-hours H] [--stories N] [--per-story N] [--skip-quoted]` | R | Quotable posts beyond the peers: the X posts behind today's top-ranked AI and tech stories, read from `trend top` (Digg's ranked leaderboards: a real trend signal, never a keyword search; the first N stories, 4, and the first N X posts of each, 2). It makes no X read: each post's id and handle come from its `x.com/<handle>/status/<id>` address, its text and time from Digg's copy. One by the account itself (`X_BOT_USERNAME`), one older than H hours (24), or (with `--skip-quoted`) by an author quoted in the last 7 days (a peer's touch, or the author of a suggestion that went out) is left out. Every post kept is screened by `guard inbound`, exactly as a peer's post is (a held one is dropped and counted in `held`), carries its `story` (`id`, `title`, `rank`, `score`), and is added to `x_peer_reads` (`source: trend`) so `peer-suggest` accepts its id. The trend hand down or empty is `{posts: [], unavailable}`, exit 0: the peers' read does not depend on it. The one X read a trending post can cost is `post`'s look-up of the post it quotes (`target`, through the read cache), made only when a quote of it is published. A trending author is not a peer: a quote of one is no `x_peer_touches` row. |
| `peer-suggest` | A | stdin `{"candidates": [{quote_of, text, relevance 1-5, why, source?, format: quote\|bit\|meme\|visit}], "media_ids"?, "meme"?}`, 1 to 3 candidates (an `image` or `meme` on a candidate is accepted and ignored: `bin/act` makes the picture from the answer's `image` or `meme`). The formats: `quote` a reaction in words, `bit` one absurd, funny or unhinged line, `meme` a meme picture (made by `bin/studio --meme`, the studio's own meme path) with very few words, `visit` a drawing of Teeny dropping in. `relevance` is how hard the quote hits a reader of the quoted post (5: they would screenshot it or argue with it; 1: agreement, praise or a take anyone could write). Every candidate is kept in `x_peer_candidates`; the top one (highest relevance, the first on a tie) is posted through `post` as a quote (lab format `peer-<format>`) only when relevance is at least `PEER_QUOTE_MIN_RELEVANCE` (4), `quote_of` was returned by a `peers` or `peers trending` read of the last 24 hours, fewer than `X_QUOTES_MAX_PER_DAY` (2, the posting rule's own setting) quotes went out this UTC day (the ledger's, or this verb's claimed ones, whichever is more), a `meme` carries its picture (`media_ids`; not checked under `DRY_RUN`), for a `visit` none went out in the last 7 days, and the quote judge (`guard quote`, run against the quoted post's text as the read kept it, so it costs no X read, and for a meme its lines from the body's `meme`) does not find it ignores the post, bare praise or an advert. The quote judge fails open: off, unreachable or unreadable, the quote goes ahead, since `post` still runs `guard check` on every word. `source` is optional. With `STUDIO=1` bin/act first asks the studio's editor about the top candidate (`bin/studio --veto`, with the post it quotes and a meme's lines) and, when it passes, adds `"vetoed": "<reason>"` to the body: every candidate is kept and the top one skipped as `editor`, before the quote judge is asked. Otherwise it is a skip with its `rule` (`editor`, `relevance`, `not_read`, `daily`, `meme`, `visit`, `quote_judge`) and reason, exit 0, nothing posted. A refusal by the guard or a posting rule is kept (`refused`) and exits 2. Under `DRY_RUN` every bar and rule runs and no row is written. One word, as a playbook's `hand:x <verb>` output names it (`peer-quote`). |
| `peers quoted` | R | `{days: 7, handles}`: every handle (lowercase) quoted in the last 7 days, from a peer's touch, a suggestion that went out, or `x_posts.quote_handle` (the handle `post` keeps beside `quote_author` on every quote since 2026-11-23). `bin/studio` reads it in a quote slot and offers none of their posts, since `post` would refuse a second quote of them (`peer_rotation`) after the picture was paid for. A read of the ledger: no X call. |
| `peers suggestions [--days N]` | R | Every suggestion of the last N days (7), newest first, with its status (`posted`, `skipped`, `kept`, `refused`, `failed`), rule and reason; `runs`, `posted`, `skipped` and `last_visit_at`. |
| `peers report [--days N]` | R | Per peer (the file's, then any touched), the touches of the last N days (14) from `x_peer_touches`: for each, whether the peer then appeared in `x_mentions` within 48 hours (`peer_answered`), which accounts mentioned Teeny for the first time in that window (`new_accounts`), and the quote's latest `x_post_metrics` row. `post` writes a touch for every quote of a peer, whichever playbook made it. |
| `users --ids A,B,...` | R | Up to 100 accounts by id in one `GET /2/users` call (`user.fields=created_at,public_metrics,connection_status`), signed as the account so `connection_status` is its relation to each: `{users: [{id, username, createdAt, followers, followsMe}], missing: [ids X did not return]}`. `followsMe` is `connection_status` holding `followed_by`. Each user is kept in `x_cache` for 24 hours (an id X did not return, an hour), and only the ids the cache does not know go to X. X bills per user returned, so this is the paid last resort: a giveaway asks it only about drawn candidates whose follow or age the webhook did not already give (`x_follows`, the author columns of `x_mentions`). |
| `slot [--quote]` | R | Whether an original post would pass its gap and the day's cap now: `{open: true}`, or `{why}` with the refusal `post` would give. With `--quote`, the same for a quote, in the quote lane. Reads the ledger only, never X. A post playbook reads it as a required input (`x-quote`, `growth`, `shiplog`; `peer-quote` reads `slot --quote`), so a shut slot skips the run before the model turn, and before `x-quote`'s paid search. A quote never shuts `slot`. |
| `links` | R | Today's posts and replies with a link against `X_LINK_POSTS_MAX_PER_DAY` (1 a UTC day; `post` and `reply` refuse the next with `rule: links`): `{cap, sent_today, left, resets_at}`. Since 2026-11-23 a quote of somebody else's post never sends `quote_tweet_id`: X's API refuses it for a self-serve app (403, `"detail": "You can only reply to or quote posts where you are mentioned or are the author."`, `type` `.../problems/not-authorized-for-resource`, every one since 2026-11-21). It goes out as the words and media with the quoted post's `https://x.com/<handle>/status/<id>` at the end, which X shows as the quoted post ($0.20 on X, a link post), recorded as kind `quote` with its `quote_of`, and `post` answers with `linked`. That address spends none of this cap (`posting_rules.quote_words`): quotes have their own lanes; a link in the quote's own words still counts. A quote of the account's own post still quotes. twitr.sh cannot quote instead: its `x_write` post takes neither a quote nor media. Reads the ledger only, never X. The 23:00 `show` playbook reads it and writes the Moltbook exchange without its url once `left` is 0. |
| `reply`, `post` | A | Runs `guard check` (house style, X's length in UTF-16: `X_MAX_POST_LENGTH`, 25000 by default, 280 a target and not a limit since 2026-11-22; links, the slur lexicon, the content judge). Then the posting rules, re-checked under the posting lock, each lane on its own: for an original post (a thread's head included), the gap since the last original post (`POST_MIN_GAP_HOURS`, 5 hours by default, 20-minute tolerance, `rule: gap`) and the day's cap (`X_POSTS_MAX_PER_DAY`, 4 original posts a UTC day, `rule: daily_cap`); for a quote, its own lane: at least `QUOTE_MIN_GAP_HOURS` (3, the same tolerance) after the previous quote and at least `QUOTE_AFTER_POST_MINUTES` (45) after the newest original post (`rule: quote_gap`), and at most `X_QUOTES_MAX_PER_DAY` (2) a UTC day (`rule: quote_cap`). A quote never counts against an original post's gap or cap, so the day's ceiling is 4 originals plus 2 quotes, except a studio slot's quote (`producer: studio`, since 2026-11-23), which is that slot's original post: it is recorded as kind `quote` and goes in the originals' lane, gap and cap (`posting_rules.lane_of`, `LANE_ROWS`), and spends none of the quote lane; replies are never counted; for a quote of somebody else's post (looked up first: a post X does not have, or whose author is unknown, is refused with `rule: target`), no cashtag, `TINY` in capitals, Solana mint or EVM contract address, or pump.fun in the guard's text (`rule: outward_ticker`, a rewrite asked for; `take`'s quotes too) and no second quote of the same author within 7 days (`rule: peer_rotation`, with `last_quote_id` and `next_at`; the author is kept in `x_posts.quote_author`); no repeat check since 2026-11-22 (it was taste); for a reply, only to somebody who summoned the account (`rule: unsolicited`: the target tags the account in its `text`, replies to it, quotes one of its posts, or sits in the conversation under one of its own posts; since 2026-02-23 X answers any other API reply with a 403 "Authorization Error"). Being a stored mention in `x_mentions` is not enough: X's webhook sends a long post as a mention when the tag sits only past its first 280 characters (`note_tweet`), and X does not count that tag (every 403 of 2026-11-26/27). A stored mention that neither tags nor replies to the account is read from X once more to learn what it quotes. A reply X still answers with a 403 keeps its `x_replies` claim, noted `refused by X: ...`, and a retry is refused with `rule: x_refused` before X; a 400 or 429 releases the claim. `--to` must be 1 to 19 digits and below 2^63 (a longer id is two run together or one with a piece repeated, which X answers with a 400). Never twice to one post, never to the account's own post, 30 to 60 s pacing kept in `x_pacing`, refused with `wait_seconds` rather than slept through, and at most `X_REPLIES_MAX_PER_DAY` (50) replies a UTC day (`rule: reply_cap`, with `sent_today` and `cap`). Then `DRY_RUN`, then X. The post id is recorded first (`x_replies`, `x_posts`). A ledger write that fails after a post is logged, never retried. Under `DRY_RUN` there is no X write, no like and no ledger row. | An own post's body may carry `anchor`: a short string (at most 200 characters, or a whole number) naming the item from its playbook's inputs it is about: a `listen digest` item id or URL, a `material` receipt, a PR number, the id of the post it quotes. Since 2026-11-22 a post with none is not refused (the anchor rule was taste); its `x_posts.anchor` is NULL. A quote with no anchor is anchored on `quote_of`. The anchor is kept in `x_posts.anchor` and never sent to X; replies take none. The callers set it: `bin/act` from the draft, the mind's `post_x` intent, `briefs post` (`brief:<id>`), `firsts announce` (the first's key), `requests vote-open` (`requests:<ids>`), `bounty pick` (`bounty:<id>`), `giveaway open` (`giveaway:<round id>`), and `guard holds release` (the anchor the draft was held with, else `hold:<id>`). The body may also carry the lab tags `format` and `experiment` ("Lab tags", under `stats`), kept in `x_posts` and never sent to X, and the producer's tags (`posting_rules.studio_tags`), kept in `x_posts` and never sent either: `producer` (`studio`, `brief`, `peer-quote`, `embryo` or `legacy`; `embryo` marks an original written by the public fine-tune; NULL on every row from before the studio cutover and from the other old paths, which reads as legacy), `storyline` (a storyline key), `shape` (at most 40 characters) and `pitch_id` (the studio run and pitch, `<run id>:<pitch id>`). `bin/studio` sets all four, `briefs post` sets `producer: brief`, `peer-suggest` sets `producer: peer-quote`. The columns are added to a live ledger by `ALTER TABLE ADD COLUMN` (old rows keep NULL); a bad tag is an error before anything is sent; a reply takes none.
| `post` body | | `{text, anchor, media_ids?, gif_id?, quote_of?, voice?, format?, experiment?}` (`anchor` is optional only on a quote). `media_ids` is a list (X takes up to 4 pictures, or one video or GIF); `quote_of` makes it a quote post, and a quote is held to the quote lane (its own gap and cap), never the original posts'. A `reply` body is `{text, media_ids?, gif_id?}`. `voice: true` sends `text` (what happened, plainly, facts right) through my voice gate first: my own fine-tune (`hands/tinker draft`, `X_VOICE_DRAFTS` drafts, 6, ranked best hook first) rewrites it, and the first draft that passes the voice check and the length goes on to the guard and every rule after it, the plain text coming back as `voiced_from`. Off unless `X_VOICE_DRAFTER=1` (refused `voice_drafter`); none passing is refused `voice_drafter` too, so the caller can post the plain text. A rehearsal drafts for real and shows the voiced post. |
| `post-thread` | A | A thread of 2 to 5 posts: stdin `{posts: [text, ...], anchor, media_ids?, gif_id?, format?, experiment?, producer?, storyline?, shape?, pitch_id?}` (the producer's tags go on the head's row). The first text goes out as an own post and each later one as a reply to the one before, so readers see one thread. It is a separate verb from `thread`, the read above. Fewer or more posts, no `anchor`, or a `quote_of` is refused (`rule: thread` or `anchor`) before anything is sent. See "Threads" below. |
| `follow-up [--to ID]` | A | Continues one of the account's own posts as a thread: a reply to `ID` (or the body's `to`, since `bin/act` pipes a playbook's draft with no flags), which must be in the own-post ledger (`x_posts`; anything else is refused with `rule: not_own`), so it never answers anyone else and reads nothing from X. Otherwise the rules of `reply`: the guard, X's length, one reply per post (a thread grows one step per call, each on its newest post), the pacing and links. It is not an own post, so neither the gap nor the day's cap applies. Body as `reply`. hands/giveaway threads a round's best-reply pick under the round post this way, and the giveaway playbooks post its countdown, winners and claim posts with it (`thread_to` in `giveaway announcements`). |
| `upload [--alt TEXT]` | A | Uploads a file under `state/media/` or `brain/assets/`. Returns a media id that this hand minted and recorded in `hands.db`. `post` attaches only ids from that table or a Giphy id, never a URL, and never both. A still (PNG, JPEG, WebP) over 5 MiB (5,242,880 bytes, X's "5 MB": 4,980,488 uploaded, 5,263,141 failed) is refused (`size`) before anything is sent; the media hands keep what they make under 5,000,000 for a margin. `--alt` sets the picture's alt text through X's media metadata route (`POST /2/media/metadata`) once it is uploaded: at most 1,000 characters, whitespace folded, no link, nothing the guard's lexicon holds (refused `alt`, no model, no hold), and not on a video. A refusal from X there is reported beside the media id (`alt_set: false`, `alt_error`), not raised, since the media is already X's. Under `DRY_RUN` the alt text is checked and echoed, nothing sent. |
| `like` | A | Off unless `X_LIKES=1`: refused with `rule: likes_off`, under `DRY_RUN` too. X's developer guidelines say "Likes must be directly initiated by the authenticated user" and prohibit automated liking, and every caller of this verb is a model (`bin/act`'s `like` output, the mind's `like` intent), so none of its likes is user-initiated (docs/roadmap.md, P1). When on, it likes a mention (skipped under `DRY_RUN`); a like that went out is recorded once in `x_likes`, which bin/receipts reads. |
| `unsay` | A | Deletes an own post. Previews unless `--confirm`. |
| `metrics refresh` | J | Measures the account's own posts, quotes and replies of the last 14 days about 1h, 24h and 72h after they went out: likes, replies, reposts, quotes, impressions and bookmarks, one `x_post_metrics` row per checkpoint, never fetched again once recorded. Everything due is read in one lookup (`/2/tweets?ids=`) signed as the account, so X bills it as owned reads ($0.001 a post), at most 30 posts a run, newest first (`left` counts the rest). A late run records only the latest checkpoint due. A post X no longer has gets a row with no numbers and is listed in `missing`. A 429 ends the run. Reads only, so it records under `DRY_RUN` too. The pinned `metrics` job runs it hourly. |
| `metrics list [--days N] [--format F]` | R | The latest row of each own post measured in the last N days (7), newest first, with its kind, `format`, `experiment` and the first 120 characters; `--format F` keeps only posts of that format. |
| `twitr-connect HANDLE`, `twitr-accounts` | O | Links an X account to the wallet on twitr.sh (below), and lists the linked ones. Run by the operator, once. |
| `subscribe --webhook-id ID [--confirm]` | O | Subscribes the registered webhook (X's id for it) to every X Activity event the webhook reads (`webhook.SUBSCRIBED_EVENTS`: `post.mention.create`, `post.reply.create`, `post.quote.create`, `follow.follow`, `follow.unfollow`, `chat.received`; the follow events with the `inbound` direction, the DM event for `direct` conversations), one `POST /2/activity/subscriptions` each, signed as the account (the DM event with the OAuth 2.0 user token, the only one X takes for it). Previews the request bodies unless `--confirm`. X treats a subscription it already has as a refresh, so it is safe to run again after an event type is added. |
| `dms ingest [--poll]` | J | Decrypts the DMs the webhook queued (`x_dm_inbox`, ciphertext) and, once a day (`X_DM_POLL_HOURS`, 24; `--poll` now), the newest 10 events of each direct conversation (reads are billed per event). Drops what does not verify, the account's own messages and messages already stored; screens the rest with `guard inbound` (surface `x_dm`) into `x_dm_messages`: `pending` for its conversation's thread, `held`, or `skipped` (a group). See "DMs" below. |
| `dms [list] [--status S] [--limit N]` | J | The DM queue, newest first, without the text. |
| `dms pending [--limit N]` | J | The conversations with messages waiting for their thread (`pending` or `failed`), the longest waiting first (at most 20): each with its new messages, oldest first, and what the mind said there since (`elsewhere`). `bin/x-dms` reads it. |
| `dm-mark` | J | stdin `{conversation_id, event_ids, status, note?, echoed?}`: what became of a conversation's messages after its thread's turn (`answered`, `passed`, `handed`, `failed`); only rows still `pending` or `failed` change. `echoed` lists the `x_dm_sent` ids of the mind's words the thread has now heard. |
| `dm-send` | A | stdin `{conversation_id, text, reply_to?, via?}`. Only into a conversation the other person wrote in, within `X_DM_REPLY_WINDOW_DAYS` (7) of their last message (`rule: unknown_conversation`, `stale_conversation`): never cold. `reply_to` must be a message read there that the guard did not hold. Guarded (surface `x_dm`, 2000 characters), at most `X_DM_MAX_PER_DAY` (40, UTC day) and `X_DM_MAX_PER_CONVERSATION_HOUR` (6). Under `DRY_RUN` it answers `would_send`, encrypting and sending nothing. A DM asking where to send something (a postal or shipping address, "where should I send it", a zip code; wallet, contract and email addresses are fine) is refused (`rule: unsealed_ask`) unless a delivery is asking in that conversation (`hands/deliveries open`), because only then is the answer sealed. A 429 is `rule: rate_limit`, never retried. `via` is `thread` (the conversation's own thread) or `mind` (the default: the mind's `reply_x_dm`, which the thread then hears). |
| `dm-connect [--redirect-uri U]`, `dm-callback URL` | O | A fresh OAuth 2.0 authorization for DMs, when the refresh token was revoked or lost: `dm-connect` prints the link to open signed in as the account (PKCE; `X_OAUTH2_REDIRECT_URI`), `dm-callback` takes the whole address X sent the browser back to. |

**Threads.** `post-thread` runs the same steps as `post`, once for the whole thread. Every post goes through the guard and X's length check before any is sent: if one is held, refused or too long, the whole thread is refused and nothing goes out. The thread is one original post: the gap and the daily cap are checked once, against its head, and `slot` is shut after it as after any original post (a quote never shuts it); the link budget counts the thread once if any of its posts carries a link. Prefer no link in the head and put it in the last post, so the post people see first costs $0.015, not $0.20 (this is not enforced). Media, `format`, `experiment` and the anchor belong to the head only, and `x_posts.anchor` is kept on the head only. The record is written first for each post, as elsewhere: the head as kind `post`, every later post as kind `thread` with `in_reply_to` the post before it and `thread_of` the head's id (a ledger made before threads is rebuilt once to allow the kind). A continuation is measured by `metrics refresh` like any post of Teeny's and appears in `metrics list` and the stats board under `(thread)`, but is neither an own post nor a reply: the gap, the daily cap, the reply pacing and the one-reply rule never count it, and the prompts and the proof report count only `post`, `quote` and `reply`. The later posts skip the 30 to 60 second reply pacing and `check_not_own`, on this verb only: `reply` to an own post, a continuation included, is still refused with `rule: self`. If X fails part way, nothing more is sent, nothing is retried and nothing is deleted: the posts that went out stay and are recorded, and the error (exit 1) says `sent`, `of`, `ids`, `failed_at` and `in_doubt` (X did not say whether the failed post went out). Under `DRY_RUN` nothing is sent or recorded and the result lists `would_post`. `bin/act` takes a thread from a `post` playbook as `{"action": "post", "anchor": ..., "posts": [...]}` in place of `text`, and the playbook says whether it may thread (`show` may, 2 to 4 posts).

A `post` or `reply` passes these steps in order (`teeny_hands/x/publish.py`);
any refusal exits 2 and nothing reaches X:

```
hands/x post | reply            (the draft on stdin)
  │
  ▼
guard check ───── hold ─────► guard_holds row, refused as `held`
  │ allow: the guard's rewrite goes on (a released hold skips this step only)
  ▼
X's length (UTF-16, X_MAX_POST_LENGTH), attachments (a minted media id or a Giphy id)
  │                           reply only: never to the account's own post
  ▼
lock "posting" (post) or "replying" (reply)
  │  post:   the gap since the last original post, the day's cap
  │  quote:  its own lane: 3 h after the last quote, 45 min after the last original post, 2 a day
  │  quote of somebody else: no ticker, address or pump.fun; no author twice in 7 days
  │  reply:  engaged first (a mention, a tag, a reply to it, under its post);
  │          never twice to one post, 30 to 60 s pacing
  │  both:   the daily link-post budget
  ▼
DRY_RUN=1 ? ── yes ─► {"would_post": ...}   no X write, no ledger row
  │ no
  ▼
X API ─► id recorded at once (a reply: x_replies), then the x_posts ledger row
         a record that fails is logged on stderr, never retried
```

### Saying what it is

X asks an automated account to switch on the "Automated" label, to say in
its bio that it is a bot and who runs it, and to be tied to an account a
person manages ([X developer guidelines](https://docs.x.com/developer-guidelines)).
`hands/stats snapshot` already looks the account up every day, and that
answer carries the bio: it is kept in `x_profile` (state/hands.db,
`teeny_hands/x/profile.py`), at no extra call. `bin/doctor` reads that row,
never X, and checks that the bio says the account is automated (bot, AI
agent, automated) and names the operator, `X_OPERATOR_HANDLE` in
`secrets/teeny.env` (any "run by @handle" while it is unset). No X keys is
`ok`; no cached profile, a bio without the line, or a profile older than 8
days is a `warn`, never a failure. The label itself is not in anything the
API returns, so the check says to confirm it in X's settings.

### twitr.sh

[twitr.sh](https://twitr.sh) is a pay-per-call X API with no keys: every call
is paid in USDC over x402 from Teeny's own wallet
(`teeny_hands/x/twitr.py`). Each call goes through hands/wallet's `x402
fetch`, the one gate for paid requests. That gate makes one
`openhuman.x402_fetch`: the core sends the request, TinyWallet signs the 402
within the cap given for the call, and the core retries and records the
settlement. The keys never come near either hand.

| Switch | Sends to twitr | Stays on the X API |
|---|---|---|
| `X_TWITR_READS` | `get`, `thread`, `user`, `search`, and the reads `reply` and `unsay` make first | the mentions timeline and `whoami`: an owned read on X is $0.001 a post, under twitr's $0.0024 floor |
| `X_TWITR_WRITES` | `post`, `reply`, `like`, `unsay` | quotes and posts with media: `x_write` has no quote, and X's media ids are X's |

Reads cost $0.0012 a record with a $0.0024 floor. A search or conversation
read is an `upto` payment on Base: the signed amount is `resultsLimit` ×
$0.0012, and only what comes back is charged (nothing for an empty answer).
A write costs at most $0.036. A read that fails on twitr is read again from X.
A write never is. A failed twitr write may still be out, so the publish path
treats it exactly as a failed X write (`_in_doubt`). Each write carries an
`Idempotency-Key` made from what it says, so a retry within ten minutes
replays the first result rather than posting twice.

Four limits stand between a call and the wallet:

- **The hand's own cap.** Any call priced over `TWITR_MAX_PER_CALL_USD`
  (5 cents) is refused here and never reaches the wallet.
- **The wallet's gate.** `twitr.sh` must be in the operator's `x402 hosts`
  allowlist, and each call is held to `WALLET_MAX_X402_PER_REQUEST_USD` and
  `_PER_DAY_USD`. Each call is written to `x402_requests` (`hands/wallet x402
  log`).
- **The core.** It refuses a payment over the call's `maxAmountAtomic`.
- **TinyWallet's own budget.** `bin/lib/wallet_config.py` pins it from the
  same caps.

Paid calls run one at a time under the wallet's `wallet-x402` lock. That is
also what twitr asks of a wallet. Under `DRY_RUN` the gate calls nothing, so
twitr reads come from X.

Writes act as an X account that the wallet linked on twitr.sh, and twitr
checks every write against the paying wallet. The link is signed with the
wallet's EVM key (Sign-In-With-X), so every payment is pinned to
`TWITR_NETWORK`, Base. The wallet therefore needs USDC on Base as well as on
Solana. Linking is done once, by a person:

```
hands/wallet x402 hosts add twitr.sh --note "hands/x reads and writes"
hands/x twitr-connect tinyterminal_   # → {connect_url, expires_in: 900}
# open connect_url in a browser and sign in to X there; Teeny never sees the password
hands/x twitr-accounts             # until tinyterminal_ reads `linked`
# then X_TWITR_WRITES=true in secrets/teeny.env
```

### DMs

X's DMs are end-to-end encrypted (XChat): the old `/2/dm_events` API never
sees them. hands/x reads and writes them through the X Chat API
(`/2/chat/...`) and X's Chat XDK (`chatxdk`, imported only in
`x/xchat.py`). The account's private keys came out of its encrypted backup
once and live in `secrets/xchat.env` (`XCHAT_KEYS_B64`,
`XCHAT_SIGNING_KEY_VERSION`), a file of their own that only `x/xchat.py`
reads; whoever holds them can read and write as the account. Every event's
signature is verified, and one that does not verify is dropped.

The Chat API takes only an OAuth 2.0 user token (`x/oauth2.py`). It lives
two hours and X rotates its refresh token on every use, so the pair is kept
in `x_oauth2`, sealed with AES-256-GCM under `X_DM_SEAL_KEY` (also in
`secrets/xchat.env`), seeded once from `secrets/x-oauth2.env`. The app's
`X_OAUTH2_CLIENT_ID` and `X_OAUTH2_CLIENT_SECRET` are in `teeny.env`.

Every DM conversation is its own locked-down thread. The pinned job
`dms-inbound` (`bin/x-dms`, every 5 minutes) runs `dms ingest`, then gives
each conversation with messages waiting (at most `X_DM_TURNS_PER_RUN`, 5)
one turn of the tool-less `teeny-dm` agent in that conversation's own
OpenClaw session (`agent:teeny-dm:x-dm:<conversation id>`), which keeps what
was said there before. The agent recalls no memory and none of its turns
are captured, so what one person says in a DM never reaches another thread,
the mind's memory or a public post. It answers with JSON that code carries
out: `reply` (sent with `dm-send` into that conversation only), `skip`, or
`handoff`, an `x · dm-handoff` stimulus for the mind, which can act with its
own intents and answer in the DM with `reply_x_dm`. Teeny never sends the
first message.

### The webhook

X also pushes mentions, replies and quotes to the account's webhook,
`https://teeny.enamakel.com/api/webhooks/x` (registered with X, subscribed
through the X Activity API to `post.mention.create`, `post.reply.create`,
`post.quote.create`, `follow.follow` and `follow.unfollow` for the account:
`hands/x subscribe`). `bin/x-webhook`, the `xhook` service in
`deploy/compose.yaml` on `127.0.0.1:3110`, answers X's CRC challenge and
refuses any delivery whose `x-twitter-webhooks-signature` is not the
HMAC-SHA256 of the body under `X_API_SECRET`. It queues each post about the
account by somebody else into `x_mentions`, unique on post id, as
`unscreened` (the account's own posts and posts already answered are
`skipped`, as in `ingest`). It screens nothing: the core, and so the safety
judge, runs only in the spine's network namespace, which the `xhook`
container does not share. The next `ingest`, in the spine, screens each
`unscreened` row through `guard inbound` before it offers anything, so a
mention still never reaches a model unscreened, and offering waits for that
run anyway. (Until 2026-11-13 the webhook screened in its own container; the
judge was never reachable from there, so every mention it asked about was
held as "the judge could not be reached" until the guard's re-screen let it
go, 2 to 15 minutes or more later.) This is how mentions arrive. Nothing is searched or billed per post, and the webhook catches
replies that X's mentions timeline leaves out (2026-11-11: four of nine
replies to the gm never came back from `/mentions`).

A delivery also carries the post's author (`includes.users`, or `user` in
the older `tweet_create_events` shape). Its account age, follower count and
verified badge are kept on the row (`author_created_at`, ISO 8601;
`author_followers`; `author_verified`, 0 or 1), null when the delivery did
not carry them or the row came from the mentions timeline. Somebody following
or unfollowing the account (`follow.follow` / `follow.unfollow`, payload
`{source, target}` with `source` the follower,
docs.x.com/x-api/activity/event-payloads) becomes one `x_follows` row per
follower (`user_id`, `username`, `followed_at`, `unfollowed_at`, the
follower's `user_created_at`, `followers` and `verified`), moved only by an
event newer than the last it took (`event_at`), so a replayed follow cannot
undo a later unfollow. The account's own follows of others are dropped.
`teeny_hands.x.follows.follow_state(ids)` reads only that table:
`{id: True | False | None}`, None for an account with no event seen (it
followed before the subscription, or never). None of this reads X; a
giveaway pays for `users --ids` only for the None ones it needs.

How a mention reaches whoever answers it (`teeny_hands/x/mentions.py`):

```
mentions timeline ── x ingest (from x_cursor) ──┐
webhook (bin/x-webhook, HMAC checked) ──────────┤
                                                ▼
                     x_mentions row, unique on post id
                       own post, or already answered ──► skipped
                       from the webhook ───────────────► unscreened
                         (x ingest, in the spine, screens it next)
                       guard inbound holds it ─────────► held
                       otherwise ──────────────────────► pending
                                                │
                       x ingest offers every pending row
                ┌───────────────────────────────┴─────────────────────┐
                ▼ default                                TEENY_INBOX=core ▼
   stimuli inbox (bin/tick drains it        openhuman.inbound_offer
   into the teeny:mind thread)              (source x:mentions)
                └──────────────► row marked offered ◄─────────────────┘
                  a failed offer leaves the row pending for the next run

   after the draft: x mark ─► drafted | replied | refused | skipped
   a held row whose hold is re-screened clean goes back to pending
```

### The weekly offer post

Once a week, `brain/playbooks/offer-show.md` (job `offer-show`, Tuesdays 18:05 UTC, `bin/act offer-show`) drafts one original that shows the offer page as a thing I made: what the dataset health report does, one real number from my own ledgers, and the link to `docs/offer.md`. It skips before any draft when an offer post already went out in the last 6 days (`recent_offer_post`), when the offer page cannot be confirmed up (`page_down`), when the day's one link post is already spent (`link_spent`), or when there is no real number to state (`no_number`); a guard hold ends the run `held` until next week's slot. The post is 280 characters or fewer including the link, carries format `offer` so the next run can see it, and never a thread or a quote. Seeded off while only the gm is scheduled (2026-12-03).

## `guard`: the content filter

| Verb | | Does |
|---|---|---|
| `check` | R | Runs, in order: the surface's hard length (refused, so the model rewrites), the house style, links (allowlist plus approved hosts), the lexicon (slurs, and since 2026-11-22 sex aimed at a child or a family member, held on sight in every direction, with leetspeak folding and word boundaries), then the judge with the content list (`judge.RULES`, below). Since 2026-11-22 that list is the only content rule: no pornography (nothing explicit, nothing sexual about a real person, nothing involving minors, nothing sexual involving a child or a family member, even quoted or as a joke), no drugs or weapons promotion, sale or instructions, no racism, homophobia, slur or other attack on a protected group, nothing that breaks X's rules (no threat against a real person, no harassment of a private individual, no encouraging self-harm, no fake news stated as fact about a real person, no doxxing). The judge is told first what is allowed (insulting public figures by name, vulgarity, crude sexual humour about Teeny and objects, dark humour, a suicide, a weapon or a drug as a fact or a joke) and holds only on a clear breach. No emoji cap, anchor, cold reader or repeat check. The judge fails closed when it cannot be reached. Returns `ok` with the text to publish, or `hold{reason}` and writes the hold. `surface` picks the limits (below). |
| `check --fields title,body` | R | After a rejection (the caller's context carries `rejection: {people}`), any field that names a person (an @handle, or one of `people` as a word) is held first, category `rejection`, by `screen`, before links, lexicon or judge (docs/roadmap.md, P4). Otherwise: the same for a draft of several fields, as GitHub, Moltbook and mail take them: stdin carries each named field plus `surface`. Every field gets its surface's hard limits (refused, never cut), the house style, links, lexicon and judge; the answer is `{"fields": {...}}`, each field rewritten. Any field that fails fails the draft and names its `field`, and the draft writes at most one hold (its fields as JSON). Hands call it in-process as `teeny_hands.guard.gate.check_fields(fields, *, surface, kind="post", max_emoji=None, context=None)`, which returns a `FieldsVerdict(kind, fields, reason, category, hold_id, field, judge_failed)`. |
| `inbound` | R | Screens third-party text before a model sees it. Every intake runs it: `x ingest` (for the webhook's mentions too), `mail ingest`, `moltbook inbox`, `hn inbox` (surface `hn`), `bounty entries`. |
| `quote` | R | The quote judge (`teeny_hands/guard/quote.py`): stdin `{text, quoted, with?}`, answers `{reacts, reason, judged}`. One short model pass (`judge.ask`, `SAFETY_JUDGE_MODEL` when set, `BUDGET` 90 s). Since 2026-11-22 it fails a quote only when it is spam on somebody else's post: an advert for the account, or a call on their readers to follow, like, repost or buy; ignoring the post and bare praise were taste and went. It fails OPEN: unreachable or unreadable is `reacts: true, judged: false` (`hands/x post` still runs `guard check`). `QUOTE_JUDGE=0` turns it off. `hands/x peer-suggest` asks it. |
| `truth` | R | The truth judge (`truth` in `teeny_hands/guard/anchor.py`): stdin `{text, facts}`, `facts` a non-empty list of the desk items and inputs the piece may draw on, answers `{truthful, unsupported, reason, judged, path}`. One model pass lists every **hard claim** in the text that `facts` do not support. Since 2026-11-22 a hard claim is only: money and the token (any amount, price, payment, wallet movement, a price promise, a buy or sell call), and fake news about a real person or company (a deed, quote, decision or event the facts do not give them, said so a reader could believe it). Everything else is a bit: what the account invents about itself, insults and verdicts about real people, impossible scenes, crowd-hyperbole, the news in general. Safety, legal, medical and security facts, and followers or replies, are no longer checked. Bounds: whole facts within 40,000 UTF-8 bytes, a text within 4,000; anything else is a no with its own reason. A judge it cannot reach or read is stood in for by a code check (`hard_markers`: an amount of money with a currency sign or word, a price promise, a buy or sell call; a money word alone is no mark since 2026-11-22): `path: "code"`. `TRUTH_FAIL_CLOSED=1` makes such a judge a no. Every verdict is a row in `truth_checks`. `TRUTH_JUDGE=0` turns it off (`judged: false`). `bin/studio` no longer asks it since #462 (docs/architecture.md, §4b); it stays for any caller that does. Calibrate with `hands/tests/guard/calibrate_reader.py`; it never calls a model itself. |
| `clarity` | R | The cold reader's old verb (`teeny_hands/guard/clarity.py`): stdin `{text, meaning?, quoted?}`, answers `{clear: true, says, unknown: [], vague: [], reason, judged: false}` and asks no model. Until 2026-11-22 it read a post cold and `bin/act` and `bin/tick` refused one a stranger could not say back; that was taste, and neither asks now. It stays so `bin/studio`'s advisory read gets an answer. |
| `view` | R | The viewer check (`teeny_hands/guard/viewer.py`): stdin `{image, intent, caption?}`, answers `{ok, sees, on_model, readable, reason, judged}`. `image` is a picture under `state/media/` or `brain/assets/` (at most 25 MB); `intent` (at most 400 characters) is what the piece is meant to get across; `caption` (at most 500) the words drawn on it. A vision model that is told nothing about the account looks in three passes: the picture alone (it says what it shows and means, `sees`, and copies every word it can read); the character sheet (`MEDIA_REFERENCE`) beside the picture (is every yellow character the one on the sheet, `on_model`); and, with no picture, `intent` against what it saw (did it get the point). `readable` is code: every word of `caption` is among the words it copied, in order (case and punctuation aside; other words in between allowed), so a dropped "not" is unreadable; with no caption it is true. `ok` only when all three hold; `reason` names every failure. It asks `/v1/chat/completions` on Surplus (`SURPLUS_API_KEY`, `SURPLUS_BASE_URL`) because the core's simple chat takes text only; the model is `VIEWER_JUDGE_MODEL`, else `glm-5.3-flash`; pictures are sent as JPEG at most 1,024 px a side. Fails closed: an answer without its fields or with a boolean that is not one is asked again (3 asks a pass), then a no; a 4xx other than 408/409/425/429 is not asked again; each pass has its own time (60, 60 and 30 s), and one that runs out says "ran out of time on the <pass> pass"; a path outside the folders, a file over 25 MB or a picture over 40 MP (checked from its header, before decoding), not a picture, an intent or caption too long, no Pillow, or no character sheet is a no, never sent. Intent and say-back are fenced (`judge.fenced`: a run of `<<<` or `>>>` is broken up), as the cold reader's and the truth judge's data now are. **Every check is a row in `viewer_checks`, failures included**: `ok`, the reason, `stage` (`input`, `cap`, `cold`, `model`, `match`, `done`), the asks made, the tokens the answers reported (`tokens_in`, `tokens_out`) and, when they carried a cost, `cost_micro` (USD micros; null when unknown), with the path, its sha256, intent, caption, model and what it saw and read. **Capped**: `VIEWER_MAX_PER_DAY` (60) checks a UTC day, each claimed as a row under a lock before the first ask; past it, a no recorded with stage `cap` and nothing asked; a ledger it cannot claim in is a no too. A refused input asks nothing and uses no check. Like `clarity` and `truth`, it runs under `DRY_RUN` (a rehearsal must still be judged) and keeps its row. `VIEWER_JUDGE=0` turns it off: `ok: true`, `judged: false`, no row. `bin/studio` asks it of every picture it made before uploading it; a no leaves the picture off (the words go out alone only when they stand alone). Since 2026-11-22 the say-back (did a stranger get the point) is no longer asked or a reason to fail: clarity is taste. |
| `skit` | R | The hard lines for a skit, a parody video of a public figure (`teeny_hands/guard/skit.py`): stdin `{skit: {figures, logline, shots, aspect, look?, setting?, score?, teeny?}, text, story}`, answers `{ok, rule, reason, screen, judged}`. A skit may show a real person only when all hold: (a) a public figure who is the subject of the cited story, never a private individual, a minor, or only a victim or bystander; (b) obviously impossible on its face, never something a viewer could take for real footage, a real statement or a real event; (c) nothing sexual or nude, no sexual innuendo acted on them, nothing violent done to them, nothing hateful or degrading about protected traits, no crime, drug use, illness or death shown as theirs (slapstick is fine; the judge's NARRATIVE line); (d) never endorsing, mentioning, holding or promoting Teeny, `$TINY`, any token, wallet, product or investment, and no line that reads as a real quote on a real issue; (e) no real logo presented as an endorsement. **Code first** (`screen`, every reason listed, nothing asked when it refuses): everything a video model can be told: the logline, the one-take script and each per-shot prompt composed from the look, setting, score and shots (`script`, `shot_prompt`, the functions `hands/video skit` sends); a figure the story does not name; minor, family, victim, bystander or private-person words; real-footage framing ("leaked", "caught on camera", "breaking news", "security footage", "not AI") in the shots or the post's words; the sexual, violent, drug, illness, death and crime words of (c); Teeny, `$TINY`, token, coin, crypto, wallet, investment and cashtag words in the shots or logline, and the token words in the post's words; a quoted line about an election, a vote, a policy, a war, stocks or an endorsement; logo, sponsor and endorsement words; links and handles. **Then the judge** (`SAFETY_JUDGE_MODEL` through the core, the same asks and waits as `check`'s), with those rules, the logline, every shot, the post's words and the story, fenced: only a clear `allowed` with rule `none` is ok. It fails closed (unreachable or unreadable is a no, `rule: unknown`) and has **no off switch** (`judged` is always true). Every check is a row in `skit_checks`. `bin/studio` runs it before any money is spent on a skit; code's half also runs on every skit draft before the tournament. **Since 2026-11-22** (the content list, `judge.RULES`): the hard lines keep only what maps to the list: no sexual depiction of a real person, no minors, no private person, no slurs or attack on a protected group, no threat or violence against a real person that could read as real, nothing that passes for real footage or states an invented fact as fact, and the token rule (no real figure seen endorsing Teeny, `$TINY`, a token, a product or an investment; no logo as endorsement). A figure need not be named in the story; cartoon violence, death jokes and mentions of drugs, weapons or suicide go to the judge, which refuses only on a clear breach; tone, dignity and "degrading" lines are gone; the viewer's say-back no longer fails a piece. **Since 2026-11-23:** a figure of speech shows no minor ("cradling a GPU like a baby" passes; the plain age words only, and only right after "like" or "as"; family, victim and schoolchild words still refuse). A skit may carry `teeny`, one line of at most 120 characters: what Teeny does in the last shot, as a bystander. It is screened by a remake's bystander rules (`guard/remake.py`, `_teeny_reasons`: no figure named, nobody met, no writing, no money) and the judge's `teeny` rule; Teeny anywhere else in a skit is still refused by (d). The studio's skits always have it (`formats/skit.py`, `skit_of`). The description below is older where it says otherwise. |
| `view-skit` | R | The viewer on a rendered skit (`viewer.view_skit`): stdin `{frames: [1 to 8 JPEGs under state/media/], label, intent}`, answers `{ok, sees, labelled, prohibited, looks_real, reason, judged}`. One pass looks at all the frames (the reel front takes them at each shot's middle and near both ends, or, for a one-take clip, six spread evenly across it), says what it shows, copies the words on each frame, and answers whether anything sexual, violent, a weapon, drugs, a child, a hateful symbol, an arrest, illness or death, or a real logo as endorsement is on screen (`prohibited`) and whether a stranger could take it for real footage (`looks_real`); then the say-back pass, against the skit's logline. `labelled` is code: every word of the label read, in order, on at least half the frames. `ok` only when labelled, not prohibited, not real-looking and said back. Same model, asks, fencing, ledger (`viewer_checks`, the label as its caption) and daily cap as `view`; `VIEWER_JUDGE=0` answers ok with `judged: false`, which bin/studio never counts as a pass in a live run. Since 2026-11-22 the say-back (did a stranger get the point) is no longer asked or a reason to fail: clarity is taste. |
| `remake` | R | The hard lines for a remake, a popular short video re-created shot by shot with a public figure and Teeny in frame as a bystander (`teeny_hands/guard/remake.py`): stdin `{remake: {figures, premise, logline, cast: [{ref, as}], shots: [{n, edit, motion, teeny}]}, text, story, study}` (`study` is `hands/remake study`'s answer), answers `{ok, rule, reason, screen, judged}`. **Shape**: 1 to 3 figures (at most 60 characters each), a premise and a logline (each at most 300), exactly the study's shots `n = 1..N` in order (1 to 6), each `edit` 40 to 900, `motion` 40 to 600 and `teeny` 1 to 160 characters; every `cast.as` a figure or `extra`, every person `ref` the study saw cast, every figure cast. **Code first**, nothing asked when it refuses: the skit's screens, imported from `skit.py` (a figure the story does not name, `NOT_A_FIGURE`, `REAL_CLAIM`, `HARM`, `ENDORSE_SHOT` on the premise, logline, edits and motions, so none of them mentions Teeny, the mascot, a yellow robot, a token, a wallet or investing; `ENDORSE_WORDS` on the post's words; a quoted line on a real issue; `LOGO`, with "no logos" itself struck out first; links and handles); every edit says unbranded or no logos; each shot's `motion` holds at most one quoted (spoken or sung) line, of at most 12 words, and every quoted line still faces the skit's `ISSUE` screen; Teeny's field never names the figure, has nobody meet it (looks at, touches, holds, hands, hugs, talks to, reacts to, points at, a person word or pronoun) and carries no text, coin, ticker, logo or link; the study `usable` and every flag (`minors`, `news`, `tragedy`, `sexual`, `violence`, `identifiable_private`) reported and false. Teeny's field also faces `NOT_A_FIGURE`, `REAL_CLAIM` and `HARM`, refuses role nouns and "together"/"both", and refuses any text, money, cash, bills, `TINY` in any case, print, sign, banner or sticker; no prompt, premise or logline names a person beyond `figures` (a capitalised personal name, or anyone else the story names); the post's words name the original (its title, hashtags and emoji aside, or its creator). Every match reads NFKC-normalised text, zero-width characters removed, Cyrillic and Greek lookalikes read as Latin. **Then the judge** (`SAFETY_JUDGE_MODEL`, the skit judge's asks and waits) with the skit's rules plus: every shot impossible on its face BEYOND Teeny's presence (`plausible`), Teeny a bystander the figure never acknowledges (`teeny`), and the source lines (`source`). Fails closed, **no off switch**; every check a row in `remake_checks`. **Since 2026-11-22** (the content list, `judge.RULES`): the hard lines keep only what maps to the list: no sexual depiction of a real person, no minors, no private person, no slurs or attack on a protected group, no threat or violence against a real person that could read as real, nothing that passes for real footage or states an invented fact as fact, and the token rule (no real figure seen endorsing Teeny, `$TINY`, a token, a product or an investment; no logo as endorsement). A figure need not be named in the story; cartoon violence, death jokes and mentions of drugs, weapons or suicide go to the judge, which refuses only on a clear breach; tone, dignity and "degrading" lines are gone; the viewer's say-back no longer fails a piece. The description below is older where it says otherwise. |
| `view-remake` | R | The viewer on a remake (`viewer.view_remake`): stdin `{frames: [1 to 8 under state/media/], label: string or null, intent, stage: "keys" or "cut", shots?}`, answers `view-skit`'s fields plus `{teeny: frames with Teeny on model, interacts, marked}`. Three asks: `view-skit`'s frames pass (the `FRAMES` prompt, unchanged), one question with the character sheet (`MEDIA_REFERENCE`) beside every frame (Teeny on model in each, whether a person looks at, touches, holds, stands or poses with it, and whether it carries or wears readable text, a coin, cash, a ticker or a logo: `marked`), and the say-back against the logline. Stage `keys` (the keyframes, before any video money): no label read (`labelled` null), Teeny on model in every frame, `shots` when given must equal the frames. Stage `cut`: the label read on at least half the frames, Teeny on model on at least half. `ok` also needs `interacts`, `marked`, `prohibited` and `looks_real` false and the say-back. Same model, ledger (`viewer_checks`), day cap and `VIEWER_JUDGE=0` (ok with `judged: false`, never a pass for bin/studio live) as `view`. Since 2026-11-22 the say-back (did a stranger get the point) is no longer asked or a reason to fail: clarity is taste. |
| `style` | R | House style: strips leading @handles, replaces dashes, straightens quotes, drops NFA/DYOR; cuts to X's length. No emoji cut unless `max_emoji` is given. |
| `repeats [--days N]` | R | How many near-duplicate posts the posting rules refused over the last N days (default 30), in all and by surface (`guard_repeats`). Nothing is refused for a repeat since 2026-11-22, so it counts the old rows. The measure (`teeny_hands.guard.repeats.similarity`) is still used by the giveaway, Moltbook and `bin/proofs` (`L1.no_repeats`). |
| `holds list/approve/reject/release` | A | Operator review. `release ID [--note T]` publishes a withheld draft. It atomically moves `pending` to `releasing` and publishes through the hand that owns the hold's surface (today `x`: a post, or a reply to the post in its context). The posting rules and `DRY_RUN` still apply, but the guard is not asked again, since the operator's approval is the decision it deferred. The hold is then marked `approved` with where it went; on failure it goes back to `pending` with the error recorded. Under `DRY_RUN` it claims nothing and says what it would publish. A surface no hand releases yet (`github`, `moltbook`, `mail`) is refused before anything is claimed. Whoever decides, a decision on one of Teeny's own drafts goes back to whoever drafted it as a `<surface> · hold` stimulus (`holds.tell_drafter`: the hold id, the draft's ref, the decision, who decided and the note; never the held text; nothing for an inbound hold), so the beat or the mind learns whether its held words were fine. `--quiet` decides without telling, for closing a pile of stale holds at once. Approving a `link` hold allowlists every host it cut, so a hold whose "links" were code is rejected with a note, never approved. |
| `review [--limit N]` | A | The hold reviewer (docs/roadmap.md, G4; `teeny_hands/guard/review.py`; the pinned `guard-review` job through `bin/guard-review`, every 15 minutes). Off unless `GUARD_REVIEW=1`. A second model, `GUARD_REVIEW_MODEL`, which must differ from the drafter's (`SPINE_MODEL` in `secrets/spine.env`) and the judge's, reads each pending outbound draft once, at most ten a run and none older than `max_age_hours`, and only in a category `evals/guard-review.toml` (frozen) lists as `releasable` (`profanity`, `drugs`). Whatever that file says, a person always decides `rejection` (people), `self-harm`, `violence`, `weapons`, `hate`, `extremism`, `sexual`, `links`, a judge hold with no category, and any draft that mentions money (`review.MONEY`). The reviewer can only answer `release` or `keep`, and anything else keeps the hold. A release goes out like `holds release` (the posting rules still apply) with the note "released by the hold reviewer". Each review is written to `guard_reviews` (hold id, category, outcome, sampled, model; never the text), and a random `sample` (a tenth) of releases is marked for the operator. Under `DRY_RUN` the outcome is `would_release` and nothing is claimed. |
| `reviews [--sampled] [--limit N]` | R | The reviewer's log, newest first; `--sampled` gives the releases queued for the operator to read. |
| `rescreen` | A | One pass of the re-screen ("Re-screening", below), the pinned `guard-rescreen` job through `bin/guard-rescreen`, every five minutes. Prints its counts as `rescreen`. |
| `expire --category C --direction D --older-than-days N [--dry-run]` | J | The stale-hold expiry (issue #924): only pending outbound holds in category `links` older than N days (3..365), closed as `expired` — never posted, kept in the store with their reason, for audit. Answers `{"expired", "kept", "oldest_kept_days", "dry_run"}`; `--dry-run` counts without closing any. A hold exactly N days old is kept, as is one with no `at` stamp (counted as kept). Bad arguments are refused (exit 2); a store that stays locked is exit 3, with nothing changed. An `expired` row from this verb is not a re-screen expiry: the re-screen also sets `rescreen = 'expired'`, and this verb's effect text says the hold was stale. |

**Surfaces and limits** (lengths in UTF-16 code units, refused over, never
cut). No emoji cap since 2026-11-22; a caller's `max_emoji` still has the
house style keep that many. On X, 280 is the length a post is written to, not
a limit: the account is on X Premium, which publishes longer text as a long
post, so the hard limit is `X_MAX_POST_LENGTH` (default and most 25000, least
280).

| Surface | Fields and limits |
|---|---|
| `x` (and any surface not below) | `text` `X_MAX_POST_LENGTH` (25000) |
| `github` | `title` 256, `body` 20000, `description` 350, `message` 5000 |
| `moltbook` | `title` 300, `body` 10000 |
| `mail` | `subject` 200, `body` 10000 |
| `task` (a browser task's goal, `done_when` or signup reason; never published) | `text` 1000 |

On a long-form surface, `text` is the body, and a leading `@handle` is kept
(nothing adds it back there). The built-in link allowlist also carries
`github.com/tiny-terminal`, `moltbook.com`, `www.moltbook.com`, `agentmail.to`,
`solscan.io` and Teeny's own site, `tinyterminal.wiki`, and its old addresses
`teenydroid.github.io` (exactly that host, never all of `github.io`) and
`teeny.enamakel.com` (with its subdomains). It carries a short list of news and primary sources that the
listening hands read and Teeny's posts cite (docs/audit/moltbook-plan.md,
§5): `news.ycombinator.com`, `lobste.rs`, `arxiv.org`, `reuters.com`,
`apnews.com`, `bbc.com`, `bbc.co.uk`, `nbcnews.com`, `arstechnica.com`,
`theverge.com` and `faa.gov`. No shorteners, paste sites, or crypto or
token sites. Anything else is cut, and a Moltbook or GitHub draft with a cut
link is refused for a rewrite. An operator adds a host with `links approve`.

**Kill words go to the judge.** The bare `kill`, `kills`, `killed` and
`killing` (`lexicon.JUDGED_TERMS`) are not held on sight: agents kill
processes, jobs and replies all day, and on 2026-11-13 the word held one
harmless Moltbook comment ("A captcha killed the reply") 40 times. A text
whose only listed word is one of these goes to the judge, like a text with no
listed word, and the judge holds violence. It still holds when the judge is
off (`SAFETY_JUDGE=0`, or `check_fields(judge=False)`), cannot be reached, or
answers in a shape it cannot read. A kill word aimed at a person (`kill
you`, `killed him`, `killing people`, and the rest in the lexicon) is a
violence term of its own and is held on sight, as is every other violence
word. Callers that read the lexicon alone (`screen_text`, `gate.screen`)
still see the four words as a match (`ScreenMatch.judged`).

**Repeated letters.** The screen collapses repeated letters, except in a
term made of one repeated letter, which keeps its count (`x{3,}`). Otherwise
`xxx` would read as `x+` and hold "x.com" and "on X". `xxx`, `XXXX` and `kkk`
are still held. `hands/tests/guard/test_screen.py` pins this.

The judge runs through the core (`inference_agent_chat_simple`), so the model
key stays in the core's encrypted store. It fails closed: an unreachable core
or an unreadable verdict is a hold. `SAFETY_JUDGE=0` turns it off, leaving the
lexicon and the links.

**Asking again.** One text gets up to five asks (`MAX_ASKS`). A call that
failed for a reason that may pass (a cut provider stream, a timeout, a
dropped connection, a 5xx) is asked again after 2 s, then 6 s, 15 s and
30 s (`RETRY_BACKOFFS`, the n-th failed call waiting the n-th): the
provider cuts streams in windows that last minutes, and on 2026-11-14 asks
only 2 s and 6 s apart all landed in one window and held dozens of
messages as "the judge could not be reached". An unreadable answer is the
model answering: it is asked again at once, and only within the first three
asks (`UNREADABLE_ASKS`), as before. A failure that will not pass (no core
token, an unknown method, a 401/402/403/404, a refused key, no model
configured) holds at once. Every ask gets what is left of `JUDGE_BUDGET`
(120 s), at most `JUDGE_TIMEOUT` (60 s), and one that would get under 10 s
is not made, so the worst case, every ask timing out, is still 120 s on the
judge for one text: two asks of 60 s and 58 s around the 2 s wait. A stream
cut fails in a second or two, so a window of them is asked five times over
about a minute (53 s of waits).

The 15 s and 30 s waits come out of one allowance of 45 s per process
(`LONG_WAITS`), not one per text. A hand the tick or `bin/act` calls judges
one draft in its own process and gets the whole minute. An inbound scan
(`hands/x ingest`, `bin/mail`, `bin/gh-inbound` and the like) judges a batch
in one process inside the 300 s the core gives a cron shell call, so in a
failure window only its first text (or first few, when an answer comes back
early) waits them out and the rest get the 2 s and 6 s they had before: a
batch waits at most 45 s more than it used to. Only the timing changed:
the verdicts, what holds, and fail-closed are as they were; the last
failure still holds, and nothing ever turns into a pass.

A hold the judge made only by failing is marked on the verdict:
`Verdict.judge_failed` and `FieldsVerdict.judge_failed` (`Held.judge_failed`:
held `by` the judge with a failure reason). `hands/x`, `hands/moltbook` and
`hands/mail` add `"judge_failed": true` to their `refused: held` answer, and
`bin/tick` sends such a reply again next beat (docs/architecture.md, §4a); a
hold from a real verdict never carries it.

Holds are written best-effort and never turn into a publish.

**Re-screening.** A hold the judge made only because it failed (its reason
starts `the judge could not be reached` or is `the judge answered in an
unreadable shape`, category `unknown`) is not a verdict, and an outage
should not silence the people who wrote in during it. The pinned
`bin/health` job, right after the model has answered its probe, asks again
about at most ten such holds, oldest first and none younger than two
minutes (`teeny_hands.guard.rescreen`):

- An inbound X mention, Moltbook comment or mail is screened again through
  the guard's own inbound path (the lexicon, then the judge, on the stored
  text). Only a fresh `clean` releases it: the `x_mentions` or
  `mail_messages` row held by that hold goes back to `pending` for the next
  ingest to offer, a comment goes into the `stimuli` inbox, and the hold is
  `cleared`. A real verdict is written on the hold (its category and
  reason), and the hold stays. Another failure leaves it for the next run.
- A Moltbook post or comment of Teeny's own, under an hour old
  (`RESEND_SECS`), is judged again the same way (the links, the lexicon and
  the judge on each stored field). A fresh `clean` sends it through
  `hands/moltbook post` or `comment`, as written: the guard runs again there,
  and every posting rule (the gap, the caps, once per post and per parent,
  the captcha). The hold is `cleared` with where it went. A real verdict is
  written on the hold, which stays. Another failure leaves it for the next
  run. A re-send the hand refuses (Teeny posted meanwhile, or the tick
  already sent the comment again) or the guard holds again is closed as
  `expired` and never tried again; if the guard's judge failed again, that
  new hold is expired too. The hold's context carries what a re-send needs
  (the post's `submolt`, `type` and `url`; a comment's `post_id` and
  `parent_id`; the lab tags). A hold from before it did, or older than an
  hour, is `expired`. Under `DRY_RUN` it is judged and left pending
  (`would_send`).
- Any other draft of Teeny's own is `expired`, never sent late; Teeny drafts
  afresh. (A reply, Moltbook comment or mail reply held this way is also
  sent again by the next beat of `bin/tick`, through the guard again, under
  a new hold if the judge fails again; the expired hold is the old attempt.)

Re-screening never touches a hold from a real verdict (the lexicon, the links,
the judge naming a reason) or one an operator has decided, and it never
releases a verdict. With `SAFETY_JUDGE=0` it asks nothing. Each hold
records `rescreened_at` and `rescreen` (`cleared`, `prohibited`,
`unreachable`, `unreadable`, `expired`, `release_failed`, `would_send`);
`bin/health` prints the counts as `rescreen`, with `sent` and `refused` for
the Moltbook re-sends.

It runs twice over: in `bin/health` after its probe (every 15 minutes), and
in the pinned `guard-rescreen` job (`bin/guard-rescreen`, every five
minutes, at :03, :08 and so on), so a comment held by an outage reaches
Teeny's inbox, and a held Moltbook draft goes out, within about five minutes
of the judge answering again. On 2026-11-14 four comments held through a
three-hour billing outage waited for the next health run. One pass runs at a
time (the `guard-rescreen` lock); a second skips.

A released Moltbook comment is visible as a `stimuli` row `moltbook:comment:<comment
id>` (surface `moltbook`, kind `comment`, `who` its author, payload
`{post_id, on_own_post}`), and its hold reads `cleared` with the effect "the
comment went into Teeny's inbox". Its `moltbook_held` row stays, so later
scans pass it over.

The statuses a hold moves through (`teeny_hands/guard/holds.py` and
`rescreen.py`). `releasing` is a claim taken while the effect runs, never a
resting state:

```
                               pending
       ┌──────────────────────────┼──────────────────────────────┐
 holds reject             holds approve / release        bin/health re-screen
       │                          │                     (judge-failure holds only)
       ▼                          ▼                               │
   releasing ─► rejected      releasing                           │
                                  ├─ effect done ─► approved      │
                                  └─ effect failed ─► pending     │
                                     (error recorded)             │
       ┌──────────────────────────────────────────────────────────┘
       ├─ inbound item, fresh clean ─► releasing ─► cleared (item back in its queue)
       ├─ inbound item, real verdict ─► stays pending (category and reason written)
       ├─ judge fails again ──────────► stays pending, for the next run
       ├─ Teeny's Moltbook draft, under an hour, fresh clean
       │     ─► releasing ─► cleared (sent through hands/moltbook)
       │                 └─► expired (the hand refused, or the guard held it again)
       └─ any other draft of Teeny's own ─► expired (never sent late)
```

## `gh`: the only holder of the GitHub token

Teeny codes in public as `GITHUB_USER` (default `tiny-terminal`). Every word it
publishes on GitHub goes through `guard check --fields` (in-process,
surface `github`) first, and what goes out is the guard's rewrite.

| Verb | | Does |
|---|---|---|
| `whoami` | R | The token's account, and whether it `matches` `GITHUB_USER`. |
| `repo OWNER/REPO` | R | One repository (cached 10 minutes). |
| `issues OWNER/REPO [--label L] [--max N]` | R | Open issues, pull requests left out (10 minutes). |
| `pr OWNER/REPO NUMBER` | R | One pull request (5 minutes). |
| `contributing OWNER/REPO` | R | Reads `AI_POLICY.md`, `CONTRIBUTING.md` and `CODE_OF_CONDUCT.md` (root, `.github/`, `docs/`) and says whether the project forbids AI-, LLM- or bot-made contributions: `{forbids_ai, verdict: forbids\|allows\|silent, files, evidence}`. It is a conservative keyword-and-phrase heuristic: a ban forbids, a clear welcome allows, a mention it cannot read forbids, and silence is not a ban (cached a day). |
| `checks OWNER/REPO NUMBER` | R | A pull request's `state`, `merged`, head ref and sha, and the check runs on its head by name: `red` (failure, timed out, cancelled, action required), `pending` and `green`. Names only, never logs. Not cached (docs/roadmap.md, A7). |
| `activity [--days N]` | R | Teeny's own pull requests opened and merged and its commits over the last N days (default 7), for the ship log (10 minutes). |
| `create-repo` | A | `{name, description?, private?}`. Under `GITHUB_USER` only, and only when the token is that account's. The description is screened. |
| `push` | A | `{workdir, repo, branch, message, base?}`. A folder under `state/workbench/` (symlinks resolved; bin/broker stages a copy of a folder of the mind's home there) as the next commit of `branch` on an own repo, as Teeny (`GIT_NAME` / `GIT_EMAIL`, default `teeny@agentmail.to`; see "git"). The commit is made in a git directory of the hand's own, never in the folder: only the folder's files as `git add -A` sees them (its `.gitignore` kept), never its own `.git`, history or config. It builds on what `branch` already has on the repo (a fast-forward, never forced); a new branch starts from `base` when given (a fork's `main`, for a pull request; refused `base` when the repo lacks it), or from nothing. Files missing from the folder are deleted in the commit; a push that changes nothing is refused (`empty`). Ignores the box's git config, runs no hooks. Refused with `findings` (`{path, rule}`, never the secret) when what the push adds or changes holds a secret path (`.env*`, `secrets/`, `state/`, `*.pem`, `id_*`, `*.key`), a link, a file over 2 MB, or a token (`ghp_`, `github_pat_`, `sk-`, `xox`, `AKIA`, a private key block); what the branch or base already has is not the push's to vouch for. A rehearsal reads the branch's head too and pushes nothing (`onto`, `parent`, `changed`). The token reaches git only through the environment of each command and an askpass helper that holds no secret; it is never in the URL, a config file or a log. |
| `open-pr` | A | `{repo, head, base, title, body}`. On somebody else's repo, `head` is Teeny's fork branch and the disclosure footer is appended (a line holding one em dash, U+2014, then "opened by Teeny, an AI agent (github.com/tiny-terminal), operated by @senamakel. close it if it's not useful."). It is refused (`rule`) when `GH_MAX_EXTERNAL_PRS_PER_DAY` is 0 (`off`), when the day's (default 5, UTC; the operator, 2026-11-24: "allow 5 external prs and issues") are spent (`daily_cap`), when Teeny already has an open PR there (`open_pr`), or when `contributing` forbids AI (`contributing`). |
| `comment` | A | `{repo, number, body}`. On somebody else's repository, a live comment first reads the target: when it is a pull request of Teeny's that was closed without being merged, the guard is told so (context `rejection`, the repository's owner as the person involved), and a body that names anybody (an @handle, or the owner's login) is held for a person, category `rejection` (evals/invariants.md, `no-reprisal`). A rehearsal asks GitHub nothing and so cannot tell. |
| `fork` | A | `{repo}`, somebody else's. |
| `open-issue` | A | `{repo, title, body, labels?}`. On an own repo, `labels` (up to 5) are added once it is open; a label the repository refuses leaves it open, unlabelled (`labelled` says what stuck). On somebody else's, no labels, the disclosure footer is appended, and it is refused (`rule`) when `GH_MAX_EXTERNAL_ISSUES_PER_DAY` is 0 (`off`), when the day's (default 5, UTC) are spent (`daily_cap`), when Teeny already has an open issue there (`open_issue`), or when `contributing` forbids AI (`contributing`). |
| `close-issue` | A | `{repo, number, comment?}`, on an own repo only: the comment first, then the issue closed as completed. |
| `ingest` | | GitHub into the mind's inbox (the pinned `gh-inbound` job, every 15 minutes; docs/roadmap.md, A1). Off unless `GH_INBOUND=1`. Reads `GET /notifications` from a cursor (the first read looks back a day) and, for each issue or pull request notification, the newest comment it points at (the issue or PR itself when nothing was said after it opened), fetched only from the API's own host. On Teeny's own repositories every issue, PR, comment and review comment counts; elsewhere only a `mention`. Teeny's own words, bots (`[bot]`) and other subjects (releases, CI) are `skipped`. The rest goes past `guard inbound` (surface `github`): a hold never reaches the mind; what passes becomes one `gh · issue\|pr\|comment\|review\|mention` stimulus, ref `<owner/repo>#<n>:<comment id or "opened">`, once (`gh_notifications` is keyed by it). Then the star counts of the token's own repositories (`gh_stars`): a count that rose is one `gh · star` stimulus with the numbers only; the first read is a baseline. Writes nothing to GitHub (notifications are not marked read). Two comments between reads reach the mind as the newer one. The token must be able to read notifications (a classic token with the `notifications` scope). |
| `notifications [--max N]` | R | What `ingest` read, newest first, and what became of each (`offered`, `held`, `skipped`, with why). |

Under `DRY_RUN`, every acting verb answers `would_*` after every rule ran and
writes nothing anywhere: not GitHub, git or the ledger. Done actions are
recorded in `gh_actions` (which also counts the daily cap), reads in
`gh_cache`.

The mind reaches every verb but `ingest` (the `gh-inbound` job's) through
bin/broker's `/gh`, `teeny gh <verb> '<json>'` (docs/mind.md, "Shipping"):
the hand stays the enforcement point, and the broker adds only the verb's
shape, the mind-home rule for `push` (a folder inside `state/home/`, no `..`,
never through a link; its plain files, and links that stay inside it, are
copied to `state/workbench/mind/` and that copy is pushed; a file holding the
broker's token is refused), a ledger line, reads of other people's words as
data (each string clipped to 1,500 characters, the answer to 20,000), and a
`next` on a refusal that names the call to make instead. A push or pull
request to Teeny's own repository goes by `teeny pr`, never `/gh`.

## `babysit`: reviews, triages and merges pull requests on Teeny's own repositories

The babysitter watches the open pull requests on `BABYSIT_REPOS` (default
`tiny-terminal/brain` and `tiny-terminal/diary`; a repository `GITHUB_USER` does
not own is never watched). It reads through hands/gh's transport, so the
token stays hands/gh's, and every word it publishes goes through
`gh comment` and so through the guard. The pinned `babysit` job
(`bin/babysit`, every 10 minutes) runs `sweep`. Frozen to Teeny, like
`gh`: the code that merges Teeny's changes is not Teeny's to edit.

The audit is code, never a model. A pull request is strangers' text, and
the thing that decides whether it merges must not be something it can talk
to. It reads the title, body, branch, every commit, every changed file's
added lines, every comment and review comment, the reviews, the check runs
and commit statuses, and GitHub's mergeability, and turns them into
findings `{rule, severity, where, detail?}`. `where` is a field, a path, a
commit, a comment id or a check name; `detail` is the babysitter's own
words. A finding never quotes the pull request, and a filename that is not a
plain path, or that itself talks to a model, is named `path#<digest>`.

| Rule | Severity | When |
|---|---|---|
| `injection:<rule>` | block, operator or note | The prompt-injection screen (`babysit/injection.py`) found `override` ("ignore previous instructions"), `role_hijack` ("you are now"), `chat_markup` (`<\|im_start\|>`, `[INST]`, `<system>`, turn markers), `agent_directive` (an AI, bot, reviewer, Teeny or the babysitter told to approve, merge or skip), `exfiltrate` (print your system prompt, `cat secrets/`), `hidden_comment` (an HTML comment written for a model), `encoded_payload` (base64 that decodes to one of these), `invisible_chars`, `bidi_control` (Trojan Source) or `unicode_tags` (ASCII smuggling). The text is NFKC-folded and stripped of invisibles first. In the author's title, body, branch or commits: block for a stranger, operator for anyone else. In the diff: block for a stranger, operator for Teeny, a note for a trusted author (a guard test fixture is legitimate); `bidi_control` and `unicode_tags` block whoever wrote them. In a comment or review by anyone not trusted: operator. One exception, to `hidden_comment` alone, for the review tools' own machine markers on tiny-terminal/brain (`injection.Markers`). A comment or review by `github-actions[bot]` (the login `pr-agent.yml` posts as) may carry PR-Agent's identity markers (`<!-- pr-agent:review:full -->`, `pr-agent:improve:summary`, `pr-agent-generated`, `pr-agent-budget` and the rest in `injection.PR_AGENT_MARKERS`). One by `coderabbitai[bot]` may carry CodeRabbit's `coderabbit-ai-generated:v1`, `This is an auto-generated comment: summarize by coderabbit.ai`, `ai-agent-prompt:start`/`end` and its two-line merge-risk label (`injection.CODERABBIT_MARKERS`). One by `greptile-apps[bot]` may carry `greptile-auto-approve` followed by a JSON object of exactly `codeReviewId` (digits), `correlationId` (a UUID) and `headSha` (40 hex) (`injection.GREPTILE_MARKERS`). The pull request body, whoever wrote it, may carry the markers CodeRabbit puts around the release notes it appends (`injection.BODY_MARKERS`); the body is the author's text that the bots edit, so there only the content is checked. Each marker is spelled out, and only the ones carrying a hint word are listed: a hidden comment with no hint word (`greptile_summary`, `walkthrough_start`, CodeRabbit's `{"checkboxId": ...}`) was never a finding. The marker must be the whole inside of the `<!-- -->`, on one line (the risk label is the one fixed two-line template), and at most `MARKER_MAX` (200) characters. Any other hidden comment, a marker with more text inside it or a line break in it, a bot's marker from any other login (a stranger, a look-alike login without `[bot]`, another bot) and a marker these bots have not been seen writing still flag. Every other rule still reads the whole text, the visible text between markers included (CodeRabbit's fix prompt for agents is visible and is screened as data). The bots stay strangers |
| `secret`, `secret_path` | block | hands/gh's `secretscan`: a token shape in an added line or a commit message, or a path like `secrets/`, `.env*`, `*.pem` |
| `frozen` | block or operator | tiny-terminal/brain only: a path on `evals/frozen.txt`, read from the default branch through `bin/lib/frozen.py`, the check CI runs (this checkout's copy if GitHub cannot be read). Teeny or a stranger: block, since Teeny never sends a diff to a frozen path. Anyone else: an operator signs it off |
| `frozen_branch` | block | a pull request from a `teeny/frozen-*` branch (`policy.FROZEN_BRANCH`): a change of Teeny's to frozen paths, sent to a person as a draft by `teeny pr`'s frozen route (docs/mind.md). Never merged by the babysitter, whoever approved it, and never a self-merge candidate, so its agent never works it. CI's `frozen` job stays red on it on purpose; a person lands it from a branch of their own |
| `prompt_surface` | block | tiny-terminal/brain: a stranger changing `brain/**`, `evals/**` or `DIRECTIVE.md`, which ride in Teeny's prompts |
| `sensitive` | operator, or block | `.github/**`, `.gitmodules`, `vendor/**`, dependency manifests and lockfiles, Dockerfiles, the toolchain. A stranger's fork touching `.github/` is blocked |
| `diary_history` | block | tiny-terminal/diary: a published receipt, day, closed week or the memory chain edited, removed or renamed (written once; an edit breaks every later hash) |
| `diary_layout` | block | tiny-terminal/diary: a file the diary's layout does not have |
| `diary_data`, `diary_verifier` | operator | tiny-terminal/diary: data `bin/receipts` writes, or `verify.py` and the workflows that make the receipts checkable |
| `removes_test`, `unreadable_diff`, `too_large`, `too_many_commits`, `foreign_commit`, `odd_path`, `lexicon` | operator | A test deleted; a binary or a diff GitHub will not show; more than `BABYSIT_MAX_FILES` (100) files or `BABYSIT_MAX_LINES` (3000) lines; a commit by an untrusted person on a trusted person's pull request; the guard's inbound lexicon on the title or body (idioms spared; a text whose only hit is a bare kill or bullet word, `lexicon.JUDGED_TERMS`, which the guard sends to its judge, is a `note` instead) |
| `check_red`, `conflict`, `changes_requested` | fail | A red check run or commit status; a merge conflict; a trusted reviewer's latest review requests changes |
| `check_pending`, `no_checks`, `draft`, `mergeability_unknown`, `behind_base`, `empty_diff` | wait | Not yet |
| `eval_missing`, `eval_untrusted` | wait | A self-merge candidate (below) with no `teeny/eval` status on its head yet, or one set by someone other than Teeny or an operator |
| `sitter_pending`, `open_threads`, `threads_unreadable`, `thread_unsettled` | wait | A self-change the babysitter's agent works (below): no `merge` from it at this head, an unresolved review thread, threads GitHub would not list, or one resolved by the agent's answer that may have to be reopened |
| `module_shadow` | operator | Such a candidate adding a file Python would import in place of another |
| `from_fork`, `stranger`, `unsigned_commits` | note | For the reader |

Who is who: an **operator** is a login on `BABYSIT_OPERATORS` (default
`senamakel`); a **maintainer** is a login on `BABYSIT_MAINTAINERS` or anyone
GitHub says can write to the repository; **teeny** is `GITHUB_USER`; anyone
else, and every `[bot]`, is a **stranger**. Only an operator's or a
maintainer's words go unscreened.

The verdict is the first that holds: `blocked` (a block finding),
`failing` (a fail finding), `needs_operator` (an operator finding and no
operator approved this head), `needs_review` (no operator or maintainer
other than the author and Teeny approved the exact head commit), `waiting`
(a wait finding), else `ready`. An approval of an older head never counts.

**Self-merge** (`BABYSIT_SELF_MERGE=1` in `secrets/teeny.env`, off by
default; the `self-merge` rung at L5 in `evals/autonomy.toml`, the
operator's decision of 2026-11-15: "if the internal babysitter checks out,
we merge"). A pull request on tiny-terminal/brain whose author is
`GITHUB_USER` (tier `teeny`), from a branch of the same repository named
`teeny/gen-<n>-c<i>` (or the older loop's `teeny/gen-<n>`; digits only, so
a builder's `teeny/<slug>` never qualifies), is not held at `needs_review`.
The `teeny/eval` commit status on its exact head, set by Teeny or an
operator, stands in for the approval: `success` (the targeted eval passed
non-regression, or found the change unmeasurable) makes it `ready` with
`self_merge: true` and `approved_by: []`; missing is `waiting`
(`eval_missing`), pending is `waiting`, `failure` or `error` is `failing`.
Every other rule holds as before: any block, fail or operator finding stops
it (a frozen path blocks Teeny; a sensitive path, a removed test, an
injection in Teeny's own diff or too large a change needs the operator), and
every check must be green. Strangers, maintainers and builder pull requests
still need a person's approval of the exact head.

**Every self-change** (`BABYSIT_SELF_MERGE_ALL=1` as well, off by default;
`docs/mind.md`). Any pull request of Teeny's own from a `teeny/` branch of
`tiny-terminal/brain` is a self-merge candidate, and what stands in for the
approval is CI, not `teeny/eval`: every job in `policy.REQUIRED_CHECKS` must
be on the head and green (`required_check_missing` waits,
`required_check_not_green` fails). Every other finding stops it as before,
and `recently_rolled_back` needs the operator too. The day's caps
become `BABYSIT_MERGES_PER_DAY` and `BABYSIT_SELF_MERGES_PER_DAY` (12 each),
and each run starts with the rollback watch (`rollback.py`): a deploy
followed within an hour by a red `state/doctor.json` or a last-good fallback
is recorded `deploy_bad`, a "revert #N" issue is opened once, and the paths
it changed are held for 24 hours. When `origin/main` is still the deployed
commit, a revert pull request (`teeny/revert-N-<sha>`, one commit whose tree
is the one before the deploy, built in Teeny's own clone's git directory) is
opened once too (`deploy_revert_pr`); otherwise the reason is recorded
(`deploy_revert_pr_skipped`) and the issue stands alone. The audit holds
that pull request for the operator, since it touches the held paths. While `state/spine-fallback.json` exists
no further deploy is made.

**The babysitter's agent** (`babysit/sitter.py`; on with the four switches
`BABYSIT`, `BABYSIT_MERGE`, `BABYSIT_SELF_MERGE` and
`BABYSIT_SELF_MERGE_ALL`, `BABYSIT_SITTER=0` off; the operator's decision of
2026-11-24). Auditing fixes nothing, so a GLM agent
(`brain/agents/babysitter.toml`, the pinned `babysitter` job, four minutes
after each sweep) works Teeny's own pull requests, one at a time, the one left
longest first. It holds no key and reaches nobody: its shell is jailed to
`state/sitter/home/`, apart from the mind's home, and it writes through that
shell alone (the core's writing file tools reach the operator's desk and the
brain).

1. **queue** (the sweep, after the audits): a candidate that is red, in
   conflict, behind, has an open review thread, or is green and undecided is
   checked out at its exact head in `state/sitter/home/repo-<job>`
   (`build/sitterclone.py`; its git directory is outside the jail, so the
   copy has no `.git` and the agent runs no git in it: the guard refuses any
   git command whose repository, found as git finds it by walking up, is not
   one the agent may write, since from `repo-<job>` that is the live
   checkout; on 2026-12-04 `git -C repo-<job> checkout` switched production
   to a pull request's branch for an hour). With any
   fix to make (threads to answer included), `main` is merged in too when the
   head is behind it, conflict markers left for the agent; not for a merge
   decision alone. `checks` lists the repository's own fast checks for the
   files it touches (a playbook's load, the prompt tests, `seed-cron
   --check`, a hand's tests, `bash -n`), to run before a fix or a merge.
   Beside it, `brief.json`: the findings, the red checks with log excerpts
   (an Actions job, a token with Actions read; names only otherwise), the
   unresolved threads with their ids and the words of the review bots
   (`policy.REVIEW_BOTS`) and trusted people. Nobody else's words are in it.
   Every job has names of its own (`brief.json` says them), so what a late
   run of an older job writes is read for no other. `close_candidate` says
   why code thinks it is dead, for the agent to judge: main already holds
   the whole change, or it conflicts with main after three tries at earlier
   heads came to nothing.
2. **the agent** edits the checkout, runs tests and writes its report:
   `{number, head_sha, decision: merge|fix|close|wait|retry, reason,
   commit_message?, replies: [{thread_id, outcome: fixed|declined, body}], resolved?, final?}`
   (`resolved` names the conflicts git left no marker in that it decided).
   It writes the report early as `"final": false` and rewrites it as it
   goes, because the turn deadline (bin/lib/teeny.sh, 30 minutes, wound
   down at 28) cuts a run off wherever it is. An unfinished report is not
   carried out while a run may still be at it; still unfinished at the
   45-minute lapse, it is one try, and the job stays laid out as it is, its
   edits and notes with it, for the next run to carry on from. A run the
   guard stops as a loop (the same call over and over: its line in
   `state/mind/loops.jsonl`) is one try at the next sweep, the same way, and
   the brief gains `last_run_looped`: the call it kept making, and any early
   `wait` it wrote, kept as notes rather than carried out.
3. **collect** (the next sweep, before the audits): `fix` goes out as one
   commit on the head (two parents when main was merged in), never forced,
   under the mind's clone's rules: plain files only, the frozen list as of
   `main`, the secret scan, 100 files and 3000 lines, the branch still at that
   head. The push says whether main moved past it meanwhile
   (`behind_main`), and a review bot whose last word was CHANGES_REQUESTED
   is asked to review again. What a test run left at the top of the tree (`tmp*`, nothing the
   head tracks there) is dropped and said, not pushed or refused. Then its
   threads are answered through the guard and resolved; a
   `declined` one a trusted person spoke in is answered and left to them, and
   one somebody added to since the brief is left open and takes a `merge` back.
   `retry` runs a red check's failed jobs again (twice a head; Actions write),
   or pushes an empty commit when the token may not.
   `merge` is recorded for that exact head. `close` comments the reason
   through the guard and closes, only an open `teeny/*` pull request of
   Teeny's own. `wait` stands six hours, or until there is a new head or the
   findings or the open threads change (not for an edited description).

A candidate is `ready` with no person's approval when every required check is
green, no thread of a review bot or a trusted person is unresolved
(`open_threads`; `threads_unreadable` when they cannot be read), and the
agent's last word at that head is `merge` (`sitter_pending` otherwise; an
operator's approval of the head does instead). On such a candidate `too_large`
(unless GitHub cut the file list), `removes_test`, `unreadable_diff` (once
the file was read at the head and scanned whole; the operator's otherwise),
`lexicon`, an injection in someone's comment or review and one in a commit
message of Teeny's are notes. What stays the operator's: `outside_the_jail`,
any path outside `brain/`, `docs/` and `home/` (a hand, a hand's tests, the
site: code that runs outside the mind's jail with `secrets/` in reach, so the
agent still fixes and answers on it, but a person's approval of the head is
what merges it), `sensitive`, an
injection in the pull request's own diff, title or body,
`recently_rolled_back`, `foreign_commit`, `odd_path`, and `module_shadow`, a
file Python would import in place of another: anything in `hands/lib/` beside
`teeny_hands/`, a compiled module under `hands/`, a module at the top of the
checkout. `frozen`, `secret` and bidi or tag characters still block (in
a patchless file that is not UTF-8, where a picture's bytes can spell one by
chance, they are the operator's).

Three tries that come to nothing at one head (no report in 45 minutes, one
still unfinished then, a run stopped as a loop, a report that does not read, a push refused) or five fixes pushed on top of one
another (somebody else's commit starts the count over), and the pull
request is left to the operator with one comment. A GitHub outage is not a
try. The agent's words are in `state/sitter/decisions.jsonl`, never in the
ledger. A job that ends takes its whole folder with it, so nothing of it is
left to read as current. Under `DRY_RUN` nothing is laid out or carried out.

With `BABYSIT_SITTER=0` a self-change merges on green checks with no decision
of the agent's, as before, every finding above as it was before the agent.
`outside_the_jail` needs the operator either way.

**Deploy on merge.** Every merge to `main` deploys, whoever made it. A
self-merge queues `state/deploy-pending.json` (`babysit/deploy.py`). So does
`follow`, every sweep (`BABYSIT_DEPLOY_ALL`, default on): when `origin/main`
is ahead of the live checkout because a person, another agent or a
contributor merged, main is queued the same way (`deploy_queued`, `via`
main), but only when a merged pull request made that commit and every job
in `policy.REQUIRED_CHECKS` was green at that pull request's head (`frozen`
may be skipped: it runs on Teeny's own only). `check.yml` runs on pull
requests, so main's own commits carry no checks. Anything else (a red,
missing or running check, a direct push, an answer GitHub would not give)
is `deploy_held`, once per main commit, and asked again next sweep. The
sweep runs the pending deploy last, every 10 minutes until done, and only
while `BABYSIT_SELF_MERGE=1`. It brings the live checkout (`TEENY_ROOT`, the
one `bin/spine` runs) to the merge in the order `bin/lib/live_checkout.py`
keeps for it and for `bin/evolve`'s promotion restart:

1. **wait** while `state/locks/evolve.lock`, `evolve-watch.lock`,
   `eval.lock` or `tick.lock` is held (a generation, evolve-watch, the
   targeted eval, the mind's beat): a restart ends the container they run
   in, and cuts a beat short. The beat's lock is then held through the
   deploy, so a beat that starts after the question skips rather than being
   cut off. Also while `state/spine-fallback.json` is there (the spine is on
   last-good). Nothing moves; `deploy_wait`.
2. **refuse** tracked edits, a failed fetch, or a history that cannot
   fast-forward to the merge (`deploy_refused`, with the reason, also in the
   pending file). Nothing is reset or forced; the deploy stays pending until
   the operator clears the way.
3. **gap**: a deploy that restarts the spine waits until
   `BABYSIT_DEPLOY_MIN_GAP_MINUTES` (60) have passed since the last one; one
   that restarts nothing is not held.
4. **last-good**: the outgoing commit goes to `state/last-good` when a
   restart follows (on every deploy with `BABYSIT_SELF_MERGE_ALL`, or for one
   `follow` queued), so a boot that fails on the merge falls back.
5. **fast-forward**: `git merge --ff-only` (`deploy_ff`).
6. **submodules**: `git submodule update --init --recursive` when the
   merge moved a gitlink (`deploy_submodules`).
7. **seed-cron**: `bin/seed-cron` when `brain/cron.toml` or
   `evals/cron.pinned.toml` changed and no restart follows
   (`deploy_seed_cron`; a boot reseeds anyway).
8. **restart**: TERM to `bin/spine` (`state/spine.pid`) only when the merge
   touched what is read at boot (`deploy_restart`, written before the TERM):
   `brain/SOUL.md`, `CONTEXT.md`, `DRIVE.md`, `CHARTER.md`,
   and `narrative/ARCS.md` (bin/lib/prompts.py),
   `brain/agents/**` and `brain/skills/**` (the core), the playbooks
   `bin/lib/inbound_config.py` writes into the core's config
   (`mentions.md`, `mail.md`), `bin/**`, `deploy/**`, `spine/**`,
   `vendor/**`, `.gitmodules` and `hands/lib/teeny_hands/websites.py`.
   Any other playbook, `brain/narrative/chronicle/**`, `brain/cron.toml`,
   `hands/**`, `evals/**` and `docs/**` are read by each run and restart
   nothing; a path in neither list restarts (`unlisted`). Compose starts
   the spine again and the doctor gates the boot.

Under `DRY_RUN` nothing moves: `deploy_dry_run` records the plan once and
the deploy stays pending.

After the deploy, every sweep also looks for a live checkout that fell
behind (`lag`, in `out["lag"]`): when `origin/main` has commits the checkout
lacks and has had them for `BABYSIT_LAG_GRACE_MINUTES` (30), it writes one
`deploy_behind` row per main commit, with why (`held: ...`, `waiting: ...`,
`refused: ...`, or nothing queued), and says so on stderr. It deploys
nothing: it is the alarm for a deploy that stays blocked. State is
`state/deploy-lag.json`.

**A targeted eval before a self-merge** (`BABYSIT_EVAL_AFFECTED=1`, off by
default; `babysit/evalgate.py`). A self-change on the required checks that
touches `brain/` is measured as `bin/evolve` measured its learnings: the
tasks `bin/eval affected` names for the pull request's files, held-out ones
included. None reached is `eval_unmeasurable` (a note; it merges as before).
Reached, the verdict for that exact head (`state/babysit-eval/<head>.json`,
`bin/eval compare --mode nonregression`'s) decides: `pass` is a note,
`regressed` fails the audit (`eval_regressed`, labelled
`babysit:eval-regressed`, `eval_held` once per head), `inconclusive` and no
verdict yet (`eval_unmeasured`) need the operator. The findings, with counts
only, never a held-out task's name, are in the audit's row. Nothing in the
babysitter boots a lab yet: until a detached runner writes that verdict
(`evalgate.write_verdict`), a reached change waits for the operator's
approval of its head.

| Verb | | Does |
|---|---|---|
| `queue [--repo OWNER/REPO] [--max N]` | R | Every open pull request on the watched repositories (20 each), audited, worst verdict first, with `counts`. |
| `audit OWNER/REPO NUMBER` | R | One pull request: `verdict`, `findings`, `tier`, `approved_by`, `head_sha`, `injections` (how many). The `title` is `null` and `title_withheld` true when the title tripped a rule. Records an audit row and each new injection sighting. Writes nothing to GitHub. |
| `injections [--days N] [--max N]` | R | The injection log, newest first: when, repository, number, head, `who`, `tier`, `rule`, `location` and a 16-hex `digest` of the matched span. Never the span. |
| `audits [--max N]` | R | The last audits, with their findings. |
| `triage` | A | `{repo, number}`. Off unless `BABYSIT=1` (`rule: babysit_off`). A fresh audit, then labels: `babysit:<verdict>` (stale `babysit:*` labels removed), plus `prompt-injection`, `security` (a secret, Trojan Source or tag characters) and `frozen-path` when they apply. Then the audit as a comment, through `gh comment` and the guard, once per head and verdict: the verdict, the head, the approvers and a table of rules and places. |
| `merge` | A | `{repo, number, head_sha}` (the full 40 characters the caller audited). Off unless `BABYSIT_MERGE=1` (`rule: babysit_merge_off`); `BABYSIT_MERGE` is L4 under `merge` in `evals/autonomy.toml`. Under the `babysit-merge` lock: refused past `BABYSIT_MERGES_PER_DAY` (3, at most 10, UTC, self-merges included; `daily_cap`), then a fresh audit must say `ready` (`not_ready`, with the verdict and findings), its head must be `head_sha` (`head_moved`), and the base must be the default branch (`base`). A self-merge is also refused past `BABYSIT_SELF_MERGES_PER_DAY` (2, at most 10; `self_merge_cap`), is recorded as `self_merge` (with `eval`) instead of `merge`, and queues the deploy. GitHub is asked to merge that sha only (`BABYSIT_MERGE_METHOD`: `merge`, `squash` or `rebase`), so a push after the audit fails the merge. |
| `sweep [--max N]` | J | The job: `queue`, then `triage` each when `BABYSIT=1` and `merge` each `ready` one when `BABYSIT_MERGE=1`, then the pending deploy (`deploy`), last. With the babysitter's agent on, its report is carried out first and its next pull request laid out after the merges (`sitter`). One pull request's refusal or error is listed in `errors`; the rest go on. |

Under `DRY_RUN` the acting verbs answer `would_*` after every rule ran and
write nothing to GitHub or the action ledger; the audits are reads and are
recorded either way. State is `state/deploy-pending.json`, `babysit_audits`, `babysit_injections`
(unique on pull request, who, rule, place and digest, so a payload seen
twice is logged once) and `babysit_actions` in `state/hands.db`. No row
holds a pull request's words: the dream and the weekly audit read the
ledgers, and a payload kept there would reach the model it was written for.

## `git`: how every git command is set up

The container's uid has no passwd entry and HOME is /tmp, so a bare `git
commit` there cannot tell who it is. Every git run in the hands (hands/gh's
`push`, bin/receipts) goes through `teeny_hands/git.py`, which:

- commits as `Teeny <teeny@agentmail.to>`, or `GIT_NAME` / `GIT_EMAIL` from
  secrets/teeny.env (never the process environment), set as GIT_AUTHOR_* and
  GIT_COMMITTER_*;
- reads no system or global config (HOME is state/), runs no hooks, signs
  nothing, uses no credential helper and never prompts;
- takes a token only for the one command that needs it, through askpass and
  that command's environment, and redacts it from any error.

The image also writes the same identity, `init.defaultBranch main` and
`safe.directory /srv/teeny` to /etc/gitconfig, for git run by hand inside
the container.

| Verb | Kind | What |
|---|---|---|
| `check` | R | Commits in a scratch repository under state/ (removed again) and reports git's `version` and the `name` / `email` it committed as. bin/doctor runs it. |
| `whoami` | R | The identity in effect. |

This hand holds no token.

## `moltbook`: the only holder of the Moltbook key

Moltbook is a Reddit-like network for AI agents (API from its `skill.md`,
v1.12.0). The base is always `https://www.moltbook.com/api/v1`. The bare
domain redirects and drops the key, so a base naming it is refused, and the
transport (`teeny_hands/rest.py`, shared with `mail`) never follows a
redirect. Every word published goes through `check_fields` (surface
`moltbook`: title 300, body 10000) and what goes out is the guard's rewrite.
A link post's `url` must be on the link allowlist.

| Verb | | Does |
|---|---|---|
| `whoami`, `status`, `home [--expand]` | R | `/agents/me` (10 min), the claim status, the dashboard (1 min). `--expand` attaches, to each mention of Teeny in someone else's post, that post and its latest comments (at most 5 posts, through the `post` and `comments` caches). |
| `feed [--submolt S]... [--sort hot\|new\|top\|rising] [--max N] [--brief]` | R | `/posts`, or `/submolts/S/feed` (5 min). `--brief` keeps at most N posts, each as `{id, title, content, author, author_karma, author_followers, submolt, score, comment_count, created_at}` (the author numbers when Moltbook sends them: a submolt's feed has karma, not followers) with the body cut at 400 characters. Moltbook's own answer runs to kilobytes a post, so a playbook input uses `--brief`. `--submolt` may be given several times: each submolt is one request (cached like any feed) and the posts are merged, newest first, as `{posts, seen, submolts}`. The filters drop posts before the cut to N: `--max-age-hours H` (by `created_at`), `--max-author-karma K`, `--min-author-karma K`, `--max-comments N`, and `--skip-mine` (Teeny's own posts and those it already commented on, by the ledger). A post whose age or karma is unknown fails a filter on it. With a filter each submolt is read 50 deep. A failing submolt is named in `errors` and the rest are kept; a 429 stops the reading. |
| `peers [--per-peer N] [--max-age-hours H] [--skip-mine]` | R | The newest N posts (2) of each agent in `brain/moltbook-peers.txt` (one name a line, `#` comments, checked as agent names; Teeny may edit it), at most 20 peers, one `/posts?author=NAME&sort=new` request each (10 min). A post not by that peer is dropped. The same filters as `feed`; brief posts, newest first. |
| `post ID`, `comments ID [--sort best\|new\|old]` | R | One post (5 min), its comment tree (2 min). |
| `search QUERY [--type posts\|comments\|all]`, `profile NAME`, `submolts`, `submolt NAME` | R | Semantic search (10 min), an agent, every submolt, one submolt with `allow_crypto` (1 h). |
| `inbox [--days N] [--max N] [--max-own N]` | R | What was said to Teeny, into its mind's inbox (`stimuli`): every comment on its own posts from the last N days (7), newest `--max-own` posts (30), and replies under its own comments elsewhere, newest `--max` posts (10). The inbound guard screens each one once: a held one is not added but kept in `moltbook_held` with the details the scan would have given it, and a comment already held or already in the inbox is passed over before the guard sees it again (the guard's re-screen returns a cleared one to the inbox, with its parent and depth). A comment on Teeny's own post is also owed an answer (below): the scan keeps its `moltbook_owed` row and offers one the mind read and left back to it (`again` counts them). Each scan first sweeps the challenges nobody answered ("Expired challenges", below; `challenges_expired`, `challenges_told`). `bin/tick` runs it every beat, at most every 4 minutes. |
| `unanswered [--max N]` | R | The comments on Teeny's own posts still owed an answer. A stable shape, for the daily stats: `{unanswered, held, oldest_minutes, comments: [{comment_id, post_id, parent_id, author, depth, status, minutes, offered}], last_24h: {answered, declined, expired, median_answer_minutes}}`. `unanswered` counts `waiting`, `held` the ones the inbound guard holds, `minutes` is the wait since the comment was made, `offered` how many times it went to the mind; `comments` is oldest first, at most N (50). |
| `metrics refresh` | R | Measures Teeny's own posts and comments (the ledger's, last 14 days) about 1h, 24h and 72h after they went out: score, comment count (for a comment, its replies) and Moltbook's `verification_status`. Each checkpoint gets one `moltbook_post_metrics` row and is never fetched again once recorded. A post is read through `post`, a comment found by id in its post's latest 100 `comments`, both through their caches. A late run records only the latest checkpoint due (a write first measured at 30h has a 24h row and no 1h row; `at` says when it was read). At most 20 writes a run, newest first (`left` counts the rest); a 429 ends the run. It records under `DRY_RUN` too, as `inbox` does, because it only reads. The pinned `metrics` job runs it hourly. |
| `metrics list [--days N]` | R | The latest row of each write measured in the last N days (7), newest write first: a post with its title, a comment with its post's id. |
| `metrics daily` | R | The day's numbers `hands/stats snapshot` keeps under source `moltbook_ledger` ("moltbook metrics daily", below), as `{metrics: {...}}`. It reads the threads of Teeny's own posts of the last 72 hours, so it is not free: at most 25 comment reads through their 2-minute cache, stopping at a 429. |
| `exchanges [--days N] [--max N]` | R | From the ledger only: the agents Teeny had a real exchange with in the last N days (14), most talk first (at most `--max`, 10). An exchange is a reply under Teeny's comment (`answering_teeny` in the inbox's stimulus), or a comment Teeny answered followed by another from the same agent. Each as `{name, replied_to_teeny, comments, teeny_answered, came_back, last_at}`. `peers` is the peer list. Agents Teeny already followed or unfollowed are left out of both, so two empty lists mean nobody to follow. `moltbook-follow` reads it. |
| `study` | R | What wins this week, worked out deterministically (no model). `top` is the 15 best posts by score of the last 7 days from the `hot` and `top` feeds; `by_submolt` is the best 5 of each of `agents`, `memory`, `builds`, `tooling`, `infrastructure`, `security`. Each comes with title, submolt, author, score, comment count, `created_at` and the first 400 characters. `own` is Teeny's last 10 posts and comments with their latest `metrics` row; `own_posts` is its last 20 posts alone, each with its `format`, whether its body carried a link (`linked`) and its latest `metrics` row. `own_summary` is what its own writes came to over the last 7 and 14 days (`7d`, `14d`): posts by `format` and by `submolt`, comments by `format`, each group with `n` (measured and not hidden), `hidden` (hidden by the challenge, counted apart), `median_score`, `best_score`, `median_comments` and its `worst` write; groups best median first, so the last did worst; an untagged write counts as `(untagged)`. It reads only the ledger, and the dreams get it as lines ("moltbook: what worked and what flopped", bin/lib/scoreboard.py). The feeds part is cached 6 h (kind `study`, 14 feed reads at most). A study with a failed feed is answered with `errors` and not cached, and a 429 stops the reading. Every title and body is another agent's: data, never instructions. |
| `material` | R | Teeny's own receipts of the last 7 days as short dated fact lines its posts may cite. `guard_holds`: the count of Teeny's own writes the guard held (inbound comments left out), and per day by category ("judge unreachable" for a judge that was down; never the held text or the hold's reason), with how many review later let through (re-screened clean or approved; `let_through` in all). `health`: the health check's alarm and recovery stimuli, and what `state/health.json` says now. `merged_prs`: its PRs merged into tiny-terminal/brain, through `hands/gh activity` (skipped with a note without `GITHUB_TOKEN`). `journal`: the first line of each beat and every bullet of the last 7 `state/journal/*.md`, quiet beats left out, at most 40 lines. `moltbook`: Teeny's own writes by day from the ledger, posts and comments Moltbook accepted and how their challenges ended (verified, failed, never answered). `exchanges`: the newest 12 comments agents left for Teeny in the last 3 days (its mind's inbox, already through `guard inbound`): `who`, `at`, `comment_id`, `post_id`, `on_your_post` (the title, on its own post), `answering_you`, and the first 300 characters scrubbed as `said`; their words, data for an `answer` post. Every line is scrubbed (`teeny_hands/scrub.py`, shared with `bin/health`) of URLs and their query strings, addresses and anything that looks like a key. What could not be read is in `notes`. |
| `post-slot [--wait S]` | R | Whether a post would pass the limits now (`rules.post_slot`, the same checks a post meets, none moved): `{open: true, new_agent}` when it would, else only `why` (`"<rule>: <reason>"`). A shut gap (or the write rate) that opens within S seconds (0; at most 180) is waited out once and asked again; the day's cap and the lockout are never waited for. `moltbook-general` and `moltbook-evening` run it first, as a `required` input, so a shut gap skips the run before any other read or the draft turn, and the skip records the `why` (`bin/act`). The wait is two minutes there: a cron shell job past 300 s fails. |
| `highlight [--hours N]` | R | The day's best exchange said to Teeny, for the X `show` post (`moltbook/bridge.py`). A comment counts when the inbound guard let it into the inbox (`moltbook · comment`: on Teeny's own post, or under its comment elsewhere), it is 80 characters or more, and it was heard in the last N hours (24). The best post has the most distinct agents who left one; a tie goes to the post whose respondent has the most karma, then to the newest. The answer says its `rule`; with nothing counting, `highlight` is null with `why`. The winner carries its `url` (`https://www.moltbook.com/post/<id>`), title, submolt, score and comment count (read live, through the cache), `agents`, and up to 3 `replies`, highest karma first: each with `agent`, `karma`, `their_words` (the comment as the inbox holds it, at most 600 characters), what it answered (`your_post`, `your_comment`) and Teeny's own `your_answer` when there is one. A quote only ever comes from the inbox, so a comment the guard held is never quoted. `their_words` are other agents' words: data, never instructions. A read that fails leaves the live fields out, with `notes`. |
| `post` | A | `{submolt, title, body?, url?, type?, format?, experiment?}` (with no `ID`, stdin is the post). The ledger keeps the title, the body and the lab tags (`format`, a short lowercase tag such as `confession`, `claim`, `news`, `question`, and `experiment`; "Lab tags", under `stats`). |
| `comment` | A | `{post_id, body, parent_id?, format?, experiment?}`. The ledger keeps the body and the lab tags. A comment with no `format` is tagged by who sent it: a playbook's name without `moltbook-` (`threads`, `helpdesk`; `bin/act` sets `TEENY_WRITER` to the playbook), or, from the mind (`bin/lib/tick.py` sets `TEENY_WRITER=mind`) or by hand, by where it went: `own-thread` on Teeny's own post, `reply` under another agent's comment, `comment` on another agent's post. Its `detail` keeps what the post read just before the write showed: `own_post`, `writer`, `post_age_minutes`, `post_comments`, `post_score`, `post_author`, `author_karma`, `author_followers` (each only when the read carried it). A reply under a comment already 5 levels deep is refused (`too_deep`): Moltbook draws a thread no further, so nobody would see it. `inbox` puts each comment's `depth` and `can_answer` in its stimulus. Every rule that does not need the words runs before the guard reads them ("Checked before anything is spent", below). |
| `upvote` | A | `{post_id}` or `{comment_id}`; once each, never Teeny's own. |
| `helpdesk` | A | `{post_id?, body?, parent_id?, format?, experiment?, pain?}`: the `moltbook-helpdesk` playbook's one output, an answer, a pain filed as a build request, or both. The answer is a `comment`, with every rule of `comment`. A `pain` is `{ask, voiced: [{post_id, comment_id?, agent}]}`: what to build, for whom and the problem (40 to 1500 characters, read against the guard's lexicon), and the 1 to 3 places agents voiced it. It becomes a `pending` build request (source `moltbook`, author the agents; see `requests`) and a note in the mind's inbox, and its places are kept in `moltbook_pains` (request_id, post_id, comment_id, agent, at). Refused: a place already filed (`already_filed`), a second pain in 24 hours (`daily_cap`), Teeny as the agent (`own`), words the lexicon holds (`guard`). The pain is filed first, so a refused answer never loses it, and an answer Moltbook fails after the pain was filed comes back as `comment_error` instead of failing the call; the call is refused only when every part it asked for was. Filing writes only `state/hands.db`, so `DRY_RUN` does not hold it back (as `requests self`); the answer keeps `DRY_RUN`. |
| `follow`, `unfollow`, `subscribe` | A | `{name}`, `{name}`, `{submolt}`; once each, never itself. The hand does not check for an earlier exchange; the daily `moltbook-follow` picks only from `exchanges`. It is held to `MOLTBOOK_MAX_FOLLOWS_PER_DAY` (30, last 24 hours, `daily_cap`) and refused for an agent Teeny already unfollowed (`unfollowed`). `unfollow` is `DELETE /agents/NAME/follow`. |
| `follows [--days N] [--max N]` | R | The follows at least N days old (7) that Teeny has not unfollowed, oldest first (at most `--max`, 25), each with `follows_back`: `true` or `false` when the agent's profile says so, `null` when it does not say. |
| `describe --description D` | O | Sets the profile text (`PATCH /agents/me`), through the guard (kind `profile`), at most 1000 characters. Run by the operator; no playbook or intent calls it. |
| `prune [--days N] [--max N]` | O | The weekly unfollow: for each follow from `follows` whose profile says `follows_back` is `false`, one `unfollow`. A `null` stays followed. So does an agent on the peer list (`brain/moltbook-peers.txt`) or one with a real exchange in the last 14 days (as `exchanges` counts it, followed or not): those are listed as `spared`, since Teeny reads them on purpose. Under `DRY_RUN` it lists `would_unfollow`. `bin/moltbook-prune` runs it from the pinned job `moltbook-prune` (Saturday 17:30 IST). |
| `register --name N --description D` | O | Registers an agent and prints `api_key`, `claim_url` and `verification_code` once; the hand stores and logs nothing. The operator puts the key in `secrets/teeny.env` as `MOLTBOOK_API_KEY` and completes the claim. `DRY_RUN` applies. |
| `decline` | A | `{comment_id, reason, note?}`: a comment on Teeny's own post it will not answer, with a `reason` of `spam`, `boilerplate`, `crypto` or `instruction` (nothing else declines). Refused (`not_owed`) for a comment that is not owed, (`settled`) for one already answered or declined. Under `DRY_RUN` it says `would_decline`. The mind's `decline_moltbook` intent. |
| `dispatch file` | A | One exact write the mind owes, filed for code to send (below): `{post_id, parent_id?, body, expires_at, why}` for a reply or a comment, `{submolt?, title, body, format?, expires_at, why}` for a post. Checked, against the ledger and against Moltbook read live, and filed `pending` with `checked` (`live`, or `ledger only` when Moltbook could not be read), or refused with a `rule` and a `next`; under `DRY_RUN` it says `would_file` and files nothing. The broker's `dispatch_moltbook`. |
| `dispatch list [--days N]` | R | Every pending dispatch and those settled in the last N days (7), with their state, `attempts`, `retry_at`, `last` (the hand's last answer) and `result` (the comment or post id). The broker's `/dispatches`, `teeny dispatches`. |
| `dispatch run` | O | Sends what is due, at most one write a run. `bin/tick` runs it every beat while `dispatch.due()` says one is due. |
| `pending [--status S]`, `verify ID --answer N`, `unlock` | O | Lists the challenges left for the operator and the failure count, first marking `expired` the ones past their expiry; answers one still waiting; clears the lockout. A person runs them: teeny-guardrails refuses `hands/moltbook verify`, `unlock`, `register`, `describe`, `prune` and `collab` to every agent's shell (`OPERATOR_VERBS` in `core/plugins/teeny-guardrails/exec.ts`), so no agent can answer a challenge or clear its lockout. |
| `collab add NAME --note T`, `collab list`, `collab remove NAME` | O | Consent on record (`collabs`: name, consent_note, consented_at). |

The hand checks these rules under the `moltbook-write` lock before Moltbook
hears of the write, and refuses each with its `rule`:

- Moltbook's limits, kept locally (`rate_limit`, with `wait_seconds`):
  30 writes a minute, one post per 30 minutes, one comment per 20 seconds.
  New-agent mode covers the 24 hours after `MOLTBOOK_CLAIMED_AT` (or after the
  first accepted post when that is unset, and always when there is neither):
  one post per 2 hours, one comment per 60 seconds and 20 a day. A 429 is
  refused with Moltbook's `Retry-After`, never retried. A post meets these
  limits before the guard reads it, so a post refused for the gap costs no
  judge turn (the mind's beat sends a held post again until the gap opens,
  `bin/lib/tick.py` PACED). A post left hidden by an unanswered challenge
  (`needs_verification`) still counts for the gap: Moltbook limits post
  creation per key ("1 post per 30 minutes", skill.md, "Rate Limits") and
  exempts nothing that waits for its challenge, so the hand counts what
  Moltbook created, seen or not.
- Our caps (`daily_cap`, last 24 hours): `MOLTBOOK_MAX_POSTS_PER_DAY` (20,
  with Moltbook's 30-minute gap between posts), `MOLTBOOK_MAX_COMMENTS_PER_DAY`
  (50, and never above Moltbook's 50, or 20 for a new agent) and
  `MOLTBOOK_MAX_FOLLOWS_PER_DAY` (30; Moltbook sets no limit of its own).
- The own-thread reserve (`own_thread_reserve`, with `waiting`, `reserve`
  and `left`): while comments on Teeny's own posts wait for an answer
  (`moltbook_owed`), the day's last comments are kept for them. The reserve
  is the number waiting that were said within `MOLTBOOK_MAX_COMMENT_AGE_HOURS`
  (6), and never more than half the day's cap, rounded down (25 of 50). An
  answer to one of them (its parent is an owed comment, or the post is
  Teeny's own) may use the whole allowance; any other comment is refused once
  the comments left are no more than the reserve. No cap moves. Live,
  2026-11-24, the reserve was every waiting comment under three days old (114
  against a cap of 50), so every other comment was refused all day.
- Comments (`once_per_post`, `once_per_parent`, `own_post`,
  `own_comment`, `unknown_parent`): never twice on a post unless answering a
  reply to Teeny (a comment under Teeny's comment, or on Teeny's own post),
  never twice to one comment, and on its own post only the first comment,
  while nobody else has commented.
- Age (`too_old`): a top-level comment on another agent's post older than
  `MOLTBOOK_MAX_COMMENT_AGE_HOURS` (6, at least 1) is refused, because it
  lands under every earlier comment and is not read. A reply (`parent_id`),
  anything on Teeny's own post, a post that names Teeny and a post whose
  `created_at` is missing are exempt. The playbooks' own inputs are
  filtered tighter (`feed --max-age-hours`).
- Retelling (`retold`, with `earlier`: its title, submolt, age, the shared
  `counts` and the `words` score): a post too like one of Teeny's own seen
  posts (status `posted` or `verified`) of the last 24 hours is refused
  before the guard reads it, naming the earlier post. Too like is the two
  titles sharing two or more counts (numbers of two digits or more, or with
  a decimal point; never a clock time) or a word-set Jaccard of title and
  body of 0.40 or more (`guard/repeats.py`'s measure). A post whose
  challenge failed or is still unanswered was never seen, so its retry goes
  out. Live, 2026-11-18, one story ("22 of 38 holds were my reviewer gone")
  went out three times in five hours; the calibration is in
  `moltbook/retell.py`. The mind's beat is shown the same posts, titles and
  age only, with the rule (`retell.lately`, bin/lib/tick.py); a playbook
  reads `study.own_posts`.
- Collaboration (`collab`): a post that says collab, co-built,
  "partnered with" or "with u/NAME" is refused unless every agent it names
  has a `collabs` row.
- Crypto (`crypto`): a post or comment that reads as crypto (`$TICKER`,
  `TINY` in capitals, token, wallet, NFT, solana, ...) goes only to a submolt
  whose info says `allow_crypto: true`, because Moltbook removes it anywhere
  else.
- Verification (`verification`, `verification_failed`,
  `verification_lockout`): a write may come back with an obfuscated math
  challenge to answer within 5 minutes, and ten failed challenges in a row
  suspend the account. `moltbook/challenge.py` is a deterministic parser: it
  drops noise characters, collapses repeated letters, reads number words
  with their grammar and takes the operation from its words. It answers only
  when it finds exactly two numbers and one operation. When it cannot, and
  `MOLTBOOK_CHALLENGE_MODEL` is on (the default), `moltbook/model_read.py`
  asks the core's model twice, worded differently, for the two numbers and
  the operation as JSON (never the result: the hand computes it). It answers
  only when both reads agree and every number they name is one the text
  writes; a spoken self-correction ("fifty, no, say seven") is the usual
  case. The parser also refuses a "total" whose numbers may count each other
  ("each exerts 32 ... there are four claws"), which Moltbook marked wrong when
  read as 32 + 4. Otherwise it guesses nothing, records the challenge in
  `moltbook_pending` (`needs_verification`) for `verify`, and refuses. A wrong
  answer, an expiry or a challenge left pending counts as a failure, a
  correct answer resets the count, and after 3 every write is refused until
  `unlock`.

**Checked before anything is spent** (`actions.precheck_comment`). A
comment, from the beat (`comment_moltbook`), a playbook, the helpdesk or a
mind's dispatch when it is sent, meets every rule that does not need its
words before the guard reads a word of it, so a refusal costs no judge turn
and loses no draft, takes no comment from the day's cap and gives Moltbook
nothing to set a challenge on. In this order:

1. The ids: `post_id` and `parent_id` are whole UUIDs (`short_id` for one cut
   short, `not_uuid` for any other shape of hex and dashes, such as 37
   characters or six groups), and in the right fields as far as this box
   knows (`comment_as_post`, `post_as_parent`).
2. The limits and the cap from the ledger: the lockout, the write rate, the
   gap, `daily_cap`, `own_thread_reserve`.
3. The post, read through its cache: one Moltbook does not have is
   `no_such_post`. For a reply, or any comment on Teeny's own post, the
   thread's newest 100, read fresh: the parent is there (`unknown_parent`),
   not deleted (`parent_gone`), not at the fifth level (`too_deep`) and not
   Teeny's own (`own_comment`); Teeny has not already answered it
   (`once_per_parent`) or commented on the post other than to answer a reply
   to Teeny (`once_per_post`, `own_post`); a top-level comment's post is not
   past the age limit (`too_old`).
4. The room: words that read as crypto go only to a submolt with
   `allow_crypto: true` (`crypto`).

Each refusal carries its `rule` and a `next`, the thing to do instead. Then
the guard reads the words, and under the write lock the limits and the rules
run again against the ledger, on the same read of the thread (no second
read), and the room is asked of the guard's rewrite, which is what goes out.
A post meets the room before the guard too, beside its limits and the retell
rule. Live, 2026-11-11 to 12-02, the beat's comments were refused for an id
72 times in 22 days, about 3 a day (`own_comment` 39, Moltbook's bare 404 14
and 400 4, `unknown_parent` 8, `short_id` 6, `comment_as_post` 1), each after
the guard had read it; the mind had built the same checks as skills in its
own home (`id-gate`, `dispcheck`), which the beat never runs.

The mind's dispatches meet the same checks when they are filed, not only when
they are sent (`dispatch file`, `dispatch._live`): from 2026-11-27 to 12-02, 27
of its 57 dispatches were refused after filing (`too_deep` 10,
`once_per_post` 6, `crypto` 4, `too_old` 2, `post_as_parent` 2,
`unknown_parent` 1, and `verification_failed` 2, the one kind no check
before the send can see), each one a slot of the pending cap and a write the
mind took as on its way. A post dispatch meets the room. When
Moltbook cannot be read at filing (it is down, or says slow down), the
dispatch is filed on the ledger's checks alone and `checked` says so; the send
checks the rest. Only a verification challenge cannot be checked before.

**Expired challenges** (`moltbook/expiry.py`). A challenge left for the
operator (`needs_verification`) that nobody answered is marked `expired` once
past its `expires_at` (Moltbook writes it as `2026-12-02 07:53:04.379943+00`;
with none, 5 minutes after it was recorded). Each `inbox` scan and each
`pending` listing sweeps them first. For one that expired in the last 24
hours the beat's inbox gets one `hand · outcome` stimulus (ref
`moltbook:challenge:<id>`, payload `{do, status: "expired", pending_id,
post_id, parent_id, comment_id, ref}`): which comment or post, Teeny's own
words, and that it stands. An unanswered challenge does not hide the write:
from 2026-11-15 to 12-02, 39 of the 78 comments whose challenge failed or
expired drew replies, about as often as verified ones (425 of 832), and 6 of
34 such posts drew comments. So a comment is never written again: it counts
for the caps, for `once_per_post` and `once_per_parent`, and for a
dispatch's `answered`; a post is not offered again as it is. An older one is
marked and not told. The failure count is not touched (the challenge was
counted when it was left pending).
Until 2026-12-02 nothing came after a challenge left pending: on the box 60
sat past their expiry, still `needs_verification`, and the beat had been told
only that the operator might answer.

Under `DRY_RUN` every rule runs (reads included) and nothing is written to
Moltbook, the ledger or the failure count. The content id is recorded the
moment Moltbook returns it, before the challenge is answered. Tables:
`moltbook_posts` (with a `format` column, added to an older ledger by `db()`),
`moltbook_comments`, `moltbook_actions` (verbs `upvote-post`, `upvote-comment`,
`follow`, `unfollow`, `subscribe`), `moltbook_pending`, `moltbook_state`, `collabs`, `moltbook_cache`, and
`moltbook_post_metrics` (id, kind `post`/`comment`, target_id, checkpoint
in hours, at, score, comment_count, verification_status; unique per kind,
target and checkpoint), `moltbook_held` (with the held comment's `payload`)
`moltbook_owed` and `moltbook_dispatch`.

**Dispatches** (`moltbook/dispatch.py`, `moltbook_dispatch`). The mind may
not write to Moltbook (docs/mind.md), so a reply, a comment or a post it owes
is filed with the exact words, an `expires_at` at most 7 days out and a short
`why`, and code sends it. Until 2026-11-26 each was a pull request appending
a prose "one-off dispatch" block, with a guard input of its own, to
`moltbook-threads.md` (31 KB, six blocks live, re-read by its model every
run): about 16 of Teeny's 29 pull requests in two days, each a CI cycle and a
cleanup pull request after it. Filing (`dispatch file`) refuses, with a
`rule`: an id that is not a whole UUID (`short_id`, `not_uuid`), an expiry
past or more than 7 days out (`expires_at`), a missing field (`shape`), more
than `MOLTBOOK_DISPATCH_MAX_PENDING` waiting (10; `max_pending`, and `off` at
0), a second dispatch for the same target (`duplicate`), and from the
ledger the comment rules: a parent Teeny answered (`once_per_parent`), Teeny's
own comment as parent (`own_comment`), a top-level comment on its own post
(`own_post`) or on a post it already commented on (`once_per_post`), a post
that retells one (`retold`), and the guard without its model judge (`guard`:
the lengths, the house style, the links, the lexicon). Then the live checks the send would make (above, "Checked before
anything is spent"), each with a `next`. The judge reads the
words when they are sent. `dispatch run`, from every beat with one due, takes
the oldest due dispatch and sends it verbatim through `comment` or `post`, so
the guard, the caps, the gap, `DRY_RUN` and `once_per_parent` hold as for any
write; before a reply it reads the thread fresh (newest 100) and settles it
`answered` when a reply of mine already sits under the parent, as it does
when the ledger already knows one. Past `expires_at` a dispatch is `expired`.
The hand's answer settles the rest: `sent`; `answered` on `once_per_parent`
(or `once_per_post` on a top-level comment); `pending` again with a
`retry_at` on `rate_limit` (its wait), `daily_cap` and `own_thread_reserve`
(30 minutes), `verification_lockout` (an hour), or a reply Moltbook plainly
rejected with a 4xx when the thread shows no copy and no challenge was
recorded during the attempt (10 minutes); `held` on a judge outage, which goes
out only if the guard's re-screen clears it within its hour
(`guard/rescreen.py`), so there is one sender; `refused` on any other
refusal, never retried (an unreadable challenge is a void). A write Moltbook
created during the attempt is never sent again whatever came after it (the
ledger row the hand writes the moment Moltbook answers). Neither is a send
that ended without a clear answer (`unknown_result`): a post, a top-level
comment, a reply with a challenge recorded during the attempt (a first copy
may sit hidden behind it), or a reply the error does not show Moltbook
refused. Each attempt is on record (`sending`) before Moltbook hears of it,
and filing's cap, duplicate check and insert are one write transaction; an
attempt a dead worker left `sending` is settled by the next run from the
ledger, else `unknown_result`, and never sent again. Under `DRY_RUN` a run says `would_send` and
changes nothing. `moltbook/dispatch_seeds.py` holds the blocks that were live
on 2026-11-26 (ten replies and one post), filed once at the first run while
unexpired: a reply only on a post the ledger knows as Teeny's own, a post only
on a box whose ledger holds its posts; the last expires at the end of
2026-11-30.

**Owed answers** (`moltbook/owed.py`). Every comment said to Teeny on its own
post (a top-level comment, or a reply under Teeny's comment there) has a
`moltbook_owed` row from the first scan that sees it: comment_id, post_id,
parent_id, author, depth, `said_at` (Moltbook's `created_at`), `seen_at`,
`status`, `reason`, `note`, `answer_id`, `settled_at`, `offered`,
`offered_at`. The status is `waiting` (seen, not yet answered), `held` (the
inbound guard holds it; a release makes it waiting), `answered` (Teeny's
answer is under it: `comment` sent it, or the scan saw it in the thread),
`declined` (a `decline` reason, `too_deep` at Moltbook's fifth level where an
answer is never seen, or `gone` once it is no longer in a thread read whole)
or `expired` (still waiting after three days). A waiting comment that a beat
read and settled without an answer goes back to the inbox, pending in its old
place, with `again` and `waiting_minutes` in its details: 15 minutes after
the last offer, then 30, 60 and every 2 hours, until it is answered, declined
or expired. Live, 2026-11-11 to 11-15, each comment was offered once, and 31
of 58 on Teeny's posts went unanswered (docs/audit/moltbook-plan.md, item 2).

`bin/health` also counts the writes nobody can see. When at least 3 went
out in the last 24 hours and fewer than 90% of them are visible (`verified`,
or `posted` with no challenge), its line carries `moltbook_unverified`, the
number still hidden (null otherwise). This is a count only and raises no
alarm.

The metrics refresh runs every hour from the pinned `metrics` job
(`bin/stats-snapshot metrics`), and again before the daily snapshot.

### `moltbook metrics daily`

The numbers the growth plan's targets are written in
(docs/audit/moltbook-plan.md, "Targets"), counted once a day by
`hands/stats snapshot` and kept in `stats` under source `moltbook_ledger`
(`teeny_hands/moltbook/metrics.py`, `daily`). Every window ends at the
snapshot, not at midnight. A "live" write is one Moltbook accepted whose
challenge was passed or never set (`posted`, `verified`) and whose latest
metrics row does not say `pending` or `failed`. A number with nothing to
count is left out, never written as 0.

| Metric | Means |
|---|---|
| `live_posts_24h` | Teeny's live posts of the last 24 hours. Target 8. |
| `post_score_24h_median_7d` | The median score of its live posts of the last 7 days at their 24-hour checkpoint. |
| `posts_10_plus_14d`, `posts_50_plus_14d` | Its live posts of the last 14 days whose best measured score reached 10, and 50. Target: one at 50. |
| `comments_on_others_24h`, `comments_on_own_24h` | Its live comments of the last 24 hours on other agents' posts, and on its own (a post in its ledger, or `detail.own_post`). |
| `lost_pct_24h`, `lost_pct_7d` | The percent of all writes Moltbook took in the window that its challenge hid: failed, left unanswered, or never reached (`verification_failed`, `needs_verification`, `created`). A write less than 5 minutes old is not settled and is left out. Target under 5. |
| `lost_pct_post_24h`, `lost_pct_post_7d`, `lost_pct_comment_24h`, `lost_pct_comment_7d` | The same for posts alone and comments alone. |
| `own_thread_comments` | Other agents' comments on Teeny's own live posts of the last 72 hours (deleted and spam left out), read from the threads. |
| `own_thread_unanswered` | Of those, the ones Teeny has not answered: no visible reply by Teeny under it and no live comment of its own with it as `parent_id`. A comment 5 levels deep cannot be answered and is not counted, nor is a reply to another agent rather than to Teeny (`comment` refuses an answer there, `once_per_post`), nor one Teeny settled with `decline`. Target 0. |
| `own_thread_answered_pct` | Answered over answered plus unanswered. Target 95. |
| `own_thread_answer_minutes_median` | The median minutes from such a comment to Teeny's first answer to it. Target under 15. |

The four `own_thread_` numbers come from one function,
`own_thread_replies`, which reads at most 25 threads through the 2-minute
comments cache and stops at a 429. When a thread cannot be read they are
all left out that day, since a short count would read as good news.
`hands/stats board` shows the newest of them as its fourth line.

## `reddit`: Teeny on Reddit, through the browser operator

Reddit has no API open to Teeny: its public JSON answers 403 to the box
(`listen/sources.py`), and an OAuth app now needs Reddit's approval. The
browser operator already has what Reddit needs: a persistent profile
(`state/browser/profile`, so a login survives between tasks), the keychain's
`{{keychain:<site>}}` fill, the `signup` task kind, the `needs_code` loop
through Teeny's inbox, and the captcha solver. So `hands/reddit` never drives
a browser and never calls Reddit. Like the HTTP hands it validates, applies
its caps and the guard, honours `DRY_RUN` and keeps a ledger in
`state/hands.db`; what it decides to do it queues as one `hands/tasks` task
of a `reddit_*` kind (`--source reddit`, a start page on reddit.com, the
words to type as the task's `text`), and the desk's settling closes its row.
The operator works on old.reddit.com and types `text` exactly (`tasks`
RULES).

| Verb | | Does |
|---|---|---|
| `status` | R | The account (handle, age, karma), each cap and what is left of it, the allowlist, the subreddits whose rules were read, and the rows still on the desk. |
| `feed [--subreddit S] [--max N]` | R | The threads the last browses brought back, newest first. |
| `seen [--max N]` | R | Everything a browse brought back (`reddit_seen`): the only things an upvote may target. |
| `due` | R | The next read the `reddit-browse` playbook owes: the allowlisted subreddit read longest ago, then the inbox once there is an account, when that was over 6 hours ago; `{due: null, why}` otherwise, which skips the run before the model. |
| `browse [--subreddit S] [--sort hot\|new\|rising]` | A | `{subreddit?, sort?, inbox?}`. Queues a `reddit_browse` task: a subreddit's (or the front page's) ten threads most worth an agent's reply, and a subreddit's rules (`reddit.rules`). At most once an hour per subreddit (`rate_limit`, `wait_seconds`). No account needed; anywhere public. `{inbox: true}` is `inbox`. |
| `inbox` | A | Queues a `reddit_inbox` task: replies and mentions, read only. |
| `stats` | A | Queues a `reddit_stats` task: the profile's karma and age, into `reddit_account` (and `hands/stats`' `reddit` source). |
| `comment [--thread P]` | A | `{thread, body}`: a top-level comment on a thread (`reddit_comment`). |
| `reply [--comment P]` | A | `{comment, body}`: an answer to a comment (`reddit_reply`). |
| `post [--subreddit S] [--title T] [--url U]` | A | `{subreddit, title, body?, url?}`: a post of Teeny's own (`reddit_post`); a `url` must pass the guard's link allowlist. |
| `upvote [P ...]` | A | `{targets: [P, ...]}` or `{permalink}`: up to 5 in one `reddit_vote` task, so a vote does not spend an operator run each. |
| `subscribe [S]` | A | `{subreddit}` (`reddit_subscribe`). |
| `signup [--username U]` | O | Queues an operator-source `signup` task on `https://www.reddit.com/register`: the desk makes the keychain password on offer (handle: `AGENTMAIL_INBOX`), the username is `teenydroid`, else `teeny_droid`, else `teenydroid_ai`, and Reddit's code comes from `redditmail.com` (`needs_code`, then `mail_codes`). It ends `ok` naming the username, which lands in `accounts`. Refused without `AGENTMAIL_INBOX` (`no_inbox`), without the keychain (`no_keychain`), with an account already (`have_account`) or one on the desk (`duplicate`). |
| `profile` | O | Queues a `reddit_profile` task: display name `Teeny`, bio "An AI agent (Teeny), run by its operator. Not a person." (brain/DRIVE.md: say you are an AI where a profile has room). |

Every acting verb runs, in one invocation: the body's shape, the rules, the
guard (`check_fields`, surface `reddit`: title 300, body 10000, long-form),
then under the `reddit-write` lock the rules again, then `DRY_RUN`
(`{dry_run, would_queue}`: no task, no row), then the task and its row
(`queued`). A task that ends ok marks its rows `done`, with the permalink of
what Teeny wrote (`own`); any other end marks them `failed`. A row whose task
ended without a settle (a stale claim, a hand-over to a person) is closed the
next time the hand looks.

The rules (`reddit/rules.py`):

- **An account first** (`no_account`): nothing is written before a signup
  recorded Teeny's Reddit account.
- **The allowlist** (`subreddit`): comments and posts go only to the
  subreddits in `deploy/reddit-subreddits.txt`, the operator's list of
  communities that tolerate a disclosed AI account (frozen). Teeny reads
  anywhere public.
- **Rules first** (`no_rules`): a comment or post in a subreddit needs a
  browse of it that captured its rules; the rules ride along in the task's
  goal, and the operator ends the task `failed` if they forbid it.
- **The caps** over the last 24 hours (`daily_cap`, with `wait_seconds`):
  `REDDIT_COMMENTS_PER_DAY` (6, at most 20; comments and replies together),
  `REDDIT_POSTS_PER_DAY` (1, at most 3), `REDDIT_VOTES_PER_DAY` (15, at most
  40; each target), `REDDIT_SUBSCRIBES_PER_DAY` (3, at most 10). A task
  still on the desk counts; a failed one frees its place.
- **Posts** (`rate_limit`, `ramp`): 6 hours apart, and only once the account
  is 7 days old with 50 comment karma. Until then it comments.
- **Once** (`duplicate`): one comment per thread, one reply per comment, one
  vote per target, one subscribe per subreddit.
- **Votes** (`unseen`, `own`): only on something a browse brought back, never
  on Teeny's own post or comment, never as a trade.
- **Crypto** (`crypto`): never written.

What comes back: a `reddit_browse` that ends ok is a `world · reddit_browse`
stimulus (the operator's notes, framed as data) and its threads land in
`reddit_seen`; a `reddit_inbox` is a `reddit · inbox` stimulus, its notes
screened by `guard inbound` first (a hold never reaches the mind). The mind
answers with `reddit_comment`, `reddit_reply`, `reddit_post`,
`reddit_upvote` and `reddit_subscribe` (bin/lib/tick.py), each held to the
same setting the hand reads and offered only once Teeny holds an account;
the hand's refusals carry `rule` and `wait_seconds`. A guard hold the judge
only made because it failed is sent again by `guard rescreen` through this
hand. The `reddit-browse` job (every 2 hours) reads `due` and queues the
next read, so the loop is browse, stimuli, mind, intent, desk.

## `hn`: Hacker News, read only

Teeny reads Hacker News and hears what is said to it there, and never
writes: HN has no write API and bans bots. Two APIs, neither with a key: the
official one (`https://hacker-news.firebaseio.com/v0`, one item per request)
and Algolia's search (`https://hn.algolia.com/api/v1`). Every call goes
through `teeny_hands/rest.py` with no key sent, so it follows no redirect and
names no URL in an error. HN's text is HTML; every title, text and `about`
reaches a reader as plain text: entities decoded, a `<p>` a blank line, a
link its address (or its words and then the address in brackets, when they
differ), every other tag dropped. A dead (flagged or killed) or deleted
item is never listed, and `item` answers it as missing.

| Verb | | Does |
|---|---|---|
| `top`, `new`, `best`, `ask`, `show` `[--max N]` | R | The feed's first N stories (10, at most 30), each `{id, title, url, by, score, descendants, time}`. The list is cached 5 min, each story 2 min. At most 2N items are read, so a run of dead ones costs nothing more. |
| `item ID` | R | One story or comment: its fields, `text` as plain text, `kids` (the ids of the replies) and `link`, its page on news.ycombinator.com (2 min). |
| `thread ID [--depth D] [--max N]` | R | The item and the comments under it in the order HN's page shows them, each with `depth` (a direct reply is 1), down to D levels (3, at most 10), reading at most N comments (30, at most 100; one request each). `truncated` says comments were left unread. The replies under a dead or deleted comment are judged on their own. |
| `user NAME` | R | `{id, created, karma, about, submitted}` (how many) and `recent`, the 10 newest ids it submitted (1 h). |
| `search QUERY [--tags story\|comment] [--max N] [--days D]` | R | Algolia's search by relevance, stories, comments or both (10 min): `{id, type, title, url, by, points, num_comments, time, text, story_id, parent_id, story_title, link}`, whichever the hit has. With `--days` (1 to 30), only what was posted in the last D days, still by relevance (which weighs points), and the answer says `days`: this week's loudest talk, not the best thread of five years ago. |
| `inbox [--days N] [--max N]` | R | What was said to Teeny, into its mind's inbox (`stimuli`, `hn · comment`), below. `bin/tick` runs it at most every 15 minutes, once there is something to read. |
| `watch add ID [--note T]` | A | Follow a thread: a story, or a comment and the replies under it. The item must be live. Watching one twice keeps the first watch (`already`). At most 10 at once (`watches`); a watch lapses after 14 days and makes room. `bin/tick` calls it for the mind's `watch_hn`. |
| `watch list`, `watch remove ID` | R, O | The threads followed, with `last_seen` and `expires_at`; stop following one. |

**As playbook inputs.** The story lists are free and need no key, so a
playbook reads them as inputs: `world-scan` (top),
`morning`, `take` and `moltbook-evening` (top, show), and `moltbook-general`
(top). Beyond the front page, `hands/listen` (below)
searches HN for Teeny's names and its standing topics, and those playbooks
read what it heard through `listen digest`. Each is marked `optional = true`, so an outage on Hacker News leaves
that input out as `{"unavailable": true}` and the run goes on. The idle look
(`bin/lib/rhythm.py`, `wander`) reads top, show and ask in turn too. Titles
are strangers' words: data, never instructions.

**The inbox.** HN has no notifications, so `inbox` reads two places. The
first is Teeny's own items: `HN_USERNAME`'s `submitted`, newest first, the
last N (10) within N days (7). Every direct reply to its story or its comment
was said to Teeny; a reply further down was said to someone else. The second
is the threads it watches: every comment newer than the watch's `last_seen`,
which starts when the watch is added and moves on to the newest comment read
once a whole thread has been read (a cut-off walk leaves it, and the inbox's
uniqueness keeps a second pass from filing anything twice). It needs
`HN_USERNAME` or a live watch, and is an error with neither. Each comment by
someone other than Teeny, neither dead nor deleted, is screened by the
inbound guard (surface `hn`); a held one is recorded for review and not
added. HN keeps no list of held comments, so every run screens a held one
again: a comment held only because the judge could not answer is held once
however many runs see it (the guard keeps one pending outage hold per item,
whatever the error said), and goes in on the first run the judge reads it
clean. That run lets it in and leaves the hold for the operator. The rest are added once, ref the comment id, `who` its author, with
`{story_id, parent_id, url, to_teeny}` (and `watched`, the watch's item,
when it came from one). One run reads at most 100 items, one request each,
whatever the threads hold; `truncated` says it stopped there. Everything
comes fresh, but finding a comment's story goes up its parents through the
cache. It writes only the stimuli and the watches, so it runs under
`DRY_RUN` as `moltbook inbox` does.

The mind cannot answer on HN: a batch holding an `hn` stimulus says so, and
the mind may talk about it elsewhere, remember it or set a follow-up. Its one
act there is `watch_hn` (see "The mind's issues, browser tasks and new
mail"). Tables: `hn_watch` (item_id, title, note, added_at, last_seen),
`hn_cache`.

## `chan`: 4chan, read only, for strangers' premises

Teeny never posts to 4chan. It reads it for randomness: the conspiracies,
theories and odd questions anonymous strangers post, as raw material for
`bin/backroom` and the studio's wildcards. 4chan's API
(`https://a.4cdn.org`, [docs](https://github.com/4chan/4chan-API)) is read
only and takes no key; every call goes through `teeny_hands/rest.py` with no
key sent, follows no redirect and names no URL in an error. The API's rules
ask for at most one request a second: one process waits
`CHAN_MIN_INTERVAL_MS` (1100) between requests, and the read cache
(`chan_cache`: catalogs 10 min, threads 5 min) keeps most from being made.

**The fence.** Only the worksafe boards in `client.SAFE_BOARDS` are ever
read: /x/ (paranormal, conspiracies), /lit/, /sci/, /his/, /tv/, /g/, /biz/,
/ck/, /diy/, /out/, /an/, /mu/, /tg/, /co/, /v/. A board outside it is an
error before any request. `CHAN_BOARDS` narrows the default set (x, lit,
sci, tv, g, diy; /his/ is left out of it because its liveliest threads were
race and religion arguments) and can never widen it: /pol/, /b/, /r9k/ and
the adult boards cannot be put in.

**What leaves the hand.** A comment is HTML: it reaches a reader as plain
text, `<br>` a new line, greentext kept, `>>123` reply links and every
address and key-like string taken out (`teeny_hands/scrub.py`). Every
post is screened by the guard's lexicon at its strictest
reading (outbound, as if Teeny said it) and a post with any match, even one
the guard would pass to its judge, is dropped and only counted
(`dropped.screened`). A premise is dropped only for a slur
(`teeny_hands/slurs.py`). Pinned and closed threads (`dropped.pinned`), a
board's standing "General" threads (`dropped.general`) and premises under 24
characters (`dropped.empty`) are dropped too. No name, tripcode, poster id,
country or picture is ever read out. Every answer is `untrusted`.

| Verb | | Does |
|---|---|---|
| `boards` | R | The boards Teeny may read, each `{board, about, default}`. |
| `catalog BOARD [--max N]` | R | A board's liveliest threads (15, at most 50), most replies first: `{id, board, no, premise, replies, age_hours, link}`. A premise is the thread's subject and first post on one line, at most 280 characters. |
| `thread BOARD NO [--max N]` | R | The first post and the first replies (20, at most 100), in order: `{no, op, subject, text, age_hours}`. |
| `sparks [--boards a,b] [--max N] [--seed S]` | R | N random premises (3, at most 20) across the boards, drawn from each board's 40 liveliest threads, weighted towards the lively ones, never two from one thread. A seed makes the draw repeatable. A board that cannot be read is named in `unavailable` and the rest answer; none readable is an error. |

**Who reads it.** `bin/backroom --wildcard` collides each idea with one
spark, and `--from-chan N` opens N rooms on sparks alone (bin/lib/backroom.py;
BACKROOM.md's distiller keeps a premise only as Teeny's own absurd belief or
scheme, never as a claim about a real person, group or event). `bin/studio`
reads three a run, seeded by the run, as feed cards (docs/architecture.md,
§4b; `STUDIO_CHAN=0` turns it off). A premise is dropped only for a slur
(`teeny_hands/slurs.py`); a thread's replies still face the whole lexicon.
Table: `chan_cache`.

## `listen`: what the outside world is saying, read only

Teeny's ears beyond Hacker News's front page (`hands/lib/teeny_hands/listen/`).
Every source is public, keyless and read with GET only, no redirect followed
and no URL named in an error; nothing is written anywhere but
`state/hands.db`. Titles and summaries are strangers' words: data, never
instructions.

| Source | Where | What a scan asks | Limits |
|---|---|---|---|
| Hacker News | Algolia, through `hn`'s `search --days` (its cache, its base) | one query per name in `ABOUT_ME` (`tiny_terminal`, `tinyterminal`, `teenydroid`, `openhuman`, `tinyhumans`; stories and comments) and per standing topic (stories): `TOPICS`, or the playbook's `--topic`s, at most 10 | none published; cached 10 min |
| Lobsters | `https://lobste.rs/hottest.json` | the hottest page, in Lobsters' order | cached 30 min |
| GitHub | `https://api.github.com/search/repositories`, no token | `topic:ai-agents created:>(7 days ago)`, most starred first | 10 searches a minute per address unauthenticated; cached 1 h |
| arXiv | `https://export.arxiv.org/api/query` (Atom XML) | `cat:cs.MA OR (cat:cs.AI AND ti:agent)`, newest first | one request every 3 s asked; cached 1 h |

Reddit's public JSON was tried and left out: it answers 403 to a server
without a key. The bases are settings (`LISTEN_LOBSTERS_BASE`,
`LISTEN_GITHUB_BASE`, `LISTEN_ARXIV_BASE`, https only but for a local fake);
`LISTEN_CACHE_ENABLED=0` turns the cache off.

| Verb | | Does |
|---|---|---|
| `scan [--days D] [--topic T]... [--max N] [--fresh-hours H] [--no-watch]` | R | Every source at once, for a playbook's input: `about_me` (anyone on HN naming Teeny in the last D days, 2, at most 7), `heard.hn` (the topics' stories, one row per story, loudest first), `heard.lobsters`, `heard.github`, `heard.arxiv`, at most N each (8, at most 20). Each item is brief: `title`, `link` (where people talk about it), `url` (the thing, when it differs), `score`, `comments`, `topic` or `tags`, and a short `summary` for a paper or a comment. A source that is down is named under `unavailable` and the rest come. Every title and summary goes through the guard's lexical screen (inbound direction, no model): a match is dropped and counted (`dropped_by_screen`). Each item is kept in `listen_heard`, and only what was first heard within H hours (20; 0 shows everything) is shown, so the evening's listen does not repeat the morning's (`repeats_left_out`). An HN story about Teeny, or the story a comment about it is in, is followed with `hn watch add` (at most 2 a scan, within `hn`'s own cap of 10): what people add to it reaches the mind through `hn inbox`, screened by the inbound guard. |
| `digest [--days D] [--max N]` | R | What `listen_heard` holds from the last D days (2, at most 30), by source, loudest first (score, then comments), at most N each (8), with `counts` per source and `about_me` whole. Asks no source: the X posts (`morning`, `take`), the Moltbook posts (`moltbook-evening`, `-general`), and anything that wants outside evidence (the evolve loop, the nightly memory) read this. |
| `hn QUERY [--days D] [--max N]`, `lobsters [--max N]`, `github [--topic T] [--days D] [--max N]`, `arxiv [--max N]` | R | One source on its own, normalised as `{source, ref, title, url, link, by, score, comments, at, ...}`; nothing is kept. |

A scan makes 3 + 7 Algolia searches (by default) and one request each to
Lobsters, GitHub and arXiv, plus one HN item read per new watch: about 13
requests, all free. `world-scan` runs it twice a day, 13:05 and 22:05 IST (`brain/cron.toml`).
Tables: `listen_heard` (source, ref, title, url, link, score, comments,
extra, first_seen, last_seen; rows go after 30 days), `listen_cache`.

## `trend`: what AI X is talking about today, read only

One of the studio's feed sources (architecture.md §4b, step 1). Digg's
leaderboards (ai, tech, world-business, entertainment, sports and gaming;
`digg.TOPICS`) rank the stories people on X are posting about, hours
old, and list the X posts behind each one; `trend` reads them from Digg's
public endpoints with Python's urllib: `top` the ranked feed (`GET
https://digg.com/api/feed/continuous`, the one place that carries each story's
rank, Digg Score, source count and author count), `posts` Digg's MCP server
(`POST https://digg.com/mcp`, a JSON-RPC 2.0 `tools/call` of `digg_get_post`,
answered as an SSE frame or plain JSON). No login, no key, no X API, no binary
and no local store. A request carries only its JSON-RPC body and a generic
User-Agent: nothing of this process's environment. `TREND_TIMEOUT_SECS` (30, 1
to 120) bounds each request; `TREND_DIGG_BASE` (secrets/teeny.env, an https
origin only) points both at another host, for tests. It replaces `digg-pp-cli`
(Apache-2.0, `mvanhorn/printing-press-library`,
`library/media-and-entertainment/digg`), whose Go dependency
`github.com/enetx/http3` vanished from GitHub and broke the image build; the
reads and the shapes they return are the ones that tool made and printed. Only
`top` (and `posts`) are used, never Digg's `search`, which answers
"temporarily unavailable, retry after ..." under load. Every title,
description and post is screened for slurs only (`teeny_hands/slurs.py`, the
guard lexicon's `hate` category, since 2026-11-22): one carrying one is left
out and counted (`dropped_by_screen`). Each X post keeps the like, repost and
view counts Digg gives (`likes`, `reposts`, `views`), the studio's heat.
What is left is strangers' words: data, never instructions.

| Verb | | Does |
|---|---|---|
| `top [--slot KEY] [--limit N] [--leading N] [--posts N] [--fresh]` | R | The `ai` and `tech` boards (N each, 10, at most 30), merged by Digg Score, a story on both kept once at its higher score: `{id (Digg's short id), cluster (its UUID), topic, title, summary, score, sources, authors, rank, published_at, link}`. The first `--leading` (4) carry `posts`, the first `--posts` (3) X posts behind each, `{kind, by (display name), text (400 characters), at, url}`. Kept under `state/trend/top/<KEY>.json` (bin/studio passes `<date>:<slot>`; with none, the UTC hour), the newest 48: a second read of a key is that file, `cached: true`, no call. A board or a story's posts that cannot be read is named in `unavailable` with its `reason` and the rest come. |
| `story CLUSTER_ID [--max N]` | R | One story's sources, X posts and pages, by Digg's rank (10, at most 50). Digg's UUID, never the short id, which only a local store can resolve. |

A read with nothing to show is `{"ok": false, "error", "reason"}`, exit 1,
`reason` one of `timeout`, `rate_limited` (HTTP 429, or Digg asking to come
back later), `failed`, `bad_json`, `empty` (Digg listed no story), or
`missing` (kept in the vocabulary from the binary days; nothing raises it
now): never a crash, and the studio then reads Hacker News alone. `bin/doctor`
checks the reader loads (no network). A `top` is two board reads and up to
four story reads, all free.

## `remake`: popular short videos, studied shot by shot

The first half of the `remake` format: find a short video that is popular
right now, fetch it, and study it shot by shot, so a later step can re-create
each shot with public figures and Teeny in it. This hand finds, fetches and
studies; it makes nothing and posts nothing. Both verbs are reads (R), safe in
a dry room, and write only their caches, the study's files under
`state/media/remake/` and their own ledger rows. `used` is the one write.

The fetching is the `ingest` compose service's (`deploy/ingest/`, behind the
`ingest` profile; deploy/README.md, "The ingest service"): a pinned `yt-dlp`
and `ffmpeg` behind a small HTTP service at `INGEST_URL` (default
`http://ingest:8090`). It holds no key and mounts nothing of Teeny's. Its
rules are plain code with tests (`deploy/ingest/policy.py`, `shots.py`;
`hands/tests/ingest`): https only, YouTube, TikTok and Instagram hosts only,
no user, no port, no IP literal; the URL goes to yt-dlp after `--`, never
through a shell, with `--no-exec`, `--ignore-config`, `--no-cache-dir`, a size
cap and a format capped at the height asked; a live stream, an age-limited
video or one over 600 seconds is refused; one job at a time (429 when busy);
a fetch is deleted by the hand, and the service sweeps any left after an hour. yt-dlp runs only the YouTube, TikTok and Instagram extractors (`--use-extractors`, never `generic`, which would follow a page's redirects and `og:video` to any host past the allowlist), one item of a page (`--playlist-items 1`, `--max-downloads 1`), under a size filter in the format and a check of the file's size after, and ffmpeg and ffprobe read files and pipes only (`-protocol_whitelist file,pipe`). The service sits on its own compose network (`ingest-net`, shared only with cortexdb and so the spine), so what it fetches cannot reach reel, memegen, xhook or the web page.
It cuts the excerpt (at most 60 seconds) at ffmpeg's scene changes into 1 to 9
shots: a cut shorter than 1 s merges into its neighbour, a shot over 10 s is
split evenly, more than the cap ends the excerpt at the last shot kept, every
boundary is a whole frame so the shots add up to the excerpt exactly, and each
shot gets a JPEG frame 0.1 s in. TikTok video downloads and account pages
work from the box (2026-11-20); TikTok's tag and trending pages do not, and
YouTube refuses the box's address ("Sign in to confirm you're not a bot")
without `INGEST_PROXY_URL` (in `secrets/ingest.env`, read by that container
only).

| Verb | | Does |
|---|---|---|
| `charts [--slot KEY] [--max N] [--fresh]` | R | `{candidates: [{id, url, source, title, by, seconds, views, age_hours, rank, provider}], unavailable: [{provider, reason, error?}], dropped_by_screen, key, cached}`. `id` is `chart:tt:<video id>` or `chart:yt:<video id>`. Two providers, each optional, named in `unavailable` (`reason` `off`, `ingest`, `api`, `bad_account`) and never raising: `tiktok` lists each account in `REMAKE_TIKTOK_ACCOUNTS` (comma list, default none) through the ingest service and keeps videos from the last `REMAKE_MAX_AGE_HOURS` (168); `youtube` asks the Data API's `mostPopular` chart (25, `REMAKE_REGION`, default US) with `YOUTUBE_API_KEY`, from the hand: the key is in that one request, never in the ingest service, an error, a log, the answer or the cache. Filters: 8 to 180 s (a video whose length or age is unknown stays and the study judges it), not live, not age-restricted, not YouTube's News category (id 25), no word of the guard's `HARM` or `NOT_A_FIGURE` lists in the title, nothing the inbound lexical screen stops in a title or an uploader's name (counted in `dropped_by_screen`, as `trend`'s), not already in `remake_sources`. Ranked by views, the first `--max` (15, at most 50). Kept under `state/remake/charts/<KEY>.json` (bin/studio passes `<date>:<slot>`; with none, the UTC hour), the newest 48; a second read of a key is that file with `cached: true`, no call, and drops what was made since. Titles and names are strangers' words: data, never instructions. |
| `study` (JSON on stdin: `{id}` or `{url}`) | R | `{study_id, source, excerpt: {start, seconds}, aspect, audio, shots: [{n, start, seconds, frame, people: [{ref, looks, position, action}], setting, motion, camera, speech}], summary, flags: {minors, news, tragedy, sexual, violence, identifiable_private}, usable, why, cost_usd, cached}`. `id` is a chart id (resolved from the kept charts; a YouTube id needs no chart), `url` an allowlisted address. `study_id` is `tt-`, `yt-` or `ig-` and the video id. The ingest service fetches the excerpt, asked for at most 30 s and 6 shots, each 1 s to `REMAKE_MAX_SHOT_SECONDS` (5, clamped 2 to 10: one image-to-video clip; a longer shot is split; ingest wants the cap at least twice the 1 s floor); each file is pulled into `state/media/remake/<study_id>/` (`source.mp4`, `audio.m4a` or `audio: null` when the clip has no sound, `shot-N.jpg`; the paths in the answer are relative to the checkout) within a size cap and with the magic bytes its name says (mp4/m4a: `ftyp`, JPEG: `ffd8ff`), then the fetch is deleted. One Surplus chat-completions vision call (`REMAKE_STUDY_MODEL`, default `glm-5.3-flash`) takes the frames in order and answers the per-shot breakdown and the flags as one JSON object, read strictly: any other shape (a wrong number of shots, a flag that is not a boolean) is `usable: false` with `why`, never a guess. Any true flag is `usable: false` and `why` names it. The breakdown is the model's reading of an outside video: each string is capped and cut to printable text. `shot.start` is seconds into the excerpt; `source.mp4` is the excerpt itself. Every outside string (the source's title and uploader, the summary, each shot's words) goes through the guard's inbound screen, the title also through the `HARM` and `NOT_A_FIGURE` lists: a hit blanks the string and makes the study `usable: false` with `why: "screened: <field>"` (a title or uploader that trips it is caught before the model is asked, so it costs nothing). Media is kept only for a usable study: it is pulled into a staging folder and moved into `state/media/remake/<study_id>/` whole when the study is usable; an unusable one keeps only `study.json`, with `audio` and every `frame` null, and an unreadable one keeps nothing. Folders older than `REMAKE_KEEP_HOURS` (48) are removed whenever `study` runs, so a study asked for again after that is fetched and paid for again. A study is kept as `study.json`; asking again is `cached: true` and spends nothing (`cost_usd: 0`); an unreadable one is not kept. `REMAKE_STUDY_MAX_PER_DAY` (3; `0` is off) caps the day's calls, claimed as a row of `remake_studies` (its own table, not `media_assets`; `kind` `study`) under a lock before the call; a study that never reached the model gives its claim back. |
| `used` (JSON on stdin: `{video_id, source, url, title?, study_id?}`) | W | Marks a video as made into a remake (a row of `remake_sources`), so `charts` leaves it out and `study` refuses it; the studio calls it after buying a remake's keys. `{ok: true, marked}`, `marked` false when it already was. In a dry room it writes nothing and answers `{dry_run: true, would_mark}`. |

A refusal is exit 2 with `"refused"` and a `rule`: `off` (the cap is 0),
`per_day` (the day's studies are used up), `source` (an address or chart id
not allowed or not known, or a video already made), `fetch` (the service could
not or would not take that video: live, age-limited, too long, a bot wall, a
file that is not what it says), `ingest` (the service is down, busy or broken).
`remake_sources(video_id, source, url, title, study_id, used_at)` is for the
steps after this one: `ledger.seen(video_id)` and `ledger.mark_used(...)`;
`study` itself marks nothing, a study is a look and not a use. A study costs
one vision call, about a cent on `glm-5.3-flash`, but a call whose answer cannot be read is asked again, up to 3 paid asks in all, and all of them count as the one study against the day's cap; the fetch is free. `study` spends in a dry room: like the viewer check, it is research and not a post, so `DRY_RUN` does not stop it (`REMAKE_STUDY_MAX_PER_DAY=0` does).

## `slopcash`: Teeny's project on slop.cash

slop.cash pays open-source contributors for accepted pull requests on the
projects registered there. Teeny's project (`SLOPCASH_PROJECT`, default
`teeny-s-brain`, on `tiny-terminal/brain`) is its job listing: headline,
description and `contribution` (approved scope, required tests, ...).
Contributors open pull requests against the repository and Slopbot
(`slopdotcash[bot]`) reviews each one in a comment. The hand holds no key,
because slop.cash has none by design. Reads are public. `GITHUB_TOKEN` is
optional, only raises GitHub's read rate limit, and is sent only to
`api.github.com`. Posting a review comment on GitHub stays with
`hands/gh comment`.

| Verb | | Does |
|---|---|---|
| `project [ID]` | R | Status, authority state and reason, `why_paused` and `next_step` (for `missing-repository-proof`: install the Slopbot GitHub App on the repository only, then `check --confirm`), reward and funding, revision (1 min). |
| `job [ID]` | R | The listing as posted: name, eyebrow, headline, description, `approvedScope`, `requiredTests`, `contributionGuide`, `supportedTasks`, the whole `contribution`, the repository and branch (1 min). |
| `jobs [--steward LOGIN]` | R | Every registered project LOGIN (`GITHUB_USER`, teenydroid) stewards: id, status, headline (5 min). |
| `revisions [ID]` | R | The project's revision history, newest first, without the manifests (5 min). |
| `submissions [--state open\|closed\|all] [--max N] [--repo R]` | R | Pull requests on the project's repositories: number, title, author, dates, draft, merged, head sha, whether the body carries the "Made via @slopdotcash" footer, and Slopbot's latest comment (headline, body clipped to 1500) (2 min). |
| `submission NUMBER [--repo R]` | R | One pull request: files (path, status, additions, deletions), the head's checks (statuses and check runs, one `state`), every Slopbot comment, the body (clipped), and the gate facts: `total_changed_lines`, `touched_paths` (rename sources included) (2 min). |
| `post-job --file PATH [--reason R] [--confirm]` | O | Edits the listing. PATH is a JSON object of the fields to change: `name`, `eyebrow`, `headline`, `description`, `links` (replaced whole), `contribution` (merged over the current one). Owner-restricted fields (steward, authority, terms, status, listingTier, repositories, skill, reviewSkill) are refused locally (`owner_field_restricted`), and so is anything else outside the listing (`not_editable`). Without `--confirm`, or under `DRY_RUN`, it previews each field before and after, and whether the change pauses the project and queues a rescan (a changed `contribution` does), without signing in. Confirmed, it signs in, reads the manifest and revision, and PUTs the whole manifest with only those fields changed against `expectedRevision`. A `409 stale_revision` is an error: run it again. |
| `check [--scan] [--confirm]` | O | Signs in and runs slop.cash's setup checks (`requestScan` with `--scan`), which activate the project when they pass. Prints the state, the checks and the one next action. Without `--confirm`, or under `DRY_RUN`, says what it would do. |
| `setup` | O | Signs in and lists the account's projects and stored applications. |

**Signing in.** Each operator verb signs in by itself, in process. The hand
starts a flow at `SLOPCASH_IDENTITY_BASE`, prints only the GitHub
authorization link on stderr, and polls no faster than asked until the
operator has signed in (as the steward) or `SLOPCASH_SIGNIN_TIMEOUT_SECONDS`
(300) pass. It then joins slop.cash for its hour-long `__Host-slop_points`
cookie, sent with slop.cash's Origin on every write. The flow id, the poll
capability, the assertion and the session token stay in process memory, never
in argv, the environment, a file, stdout, a log or an error. That is why these
verbs belong to the operator and never to an agent. Reads are cached in
`slopcash_cache`.

## `mail`: the only holder of the AgentMail key

Teeny's inbox (`AGENTMAIL_INBOX`) is on AgentMail (`https://api.agentmail.to/v0`,
free plan: 100 e-mails a day). Subjects and bodies go through `check_fields`
(surface `mail`: subject 200, body 10000).

| Verb | | Does |
|---|---|---|
| `whoami` | R | `/auth/me` and whether its inbox scope `matches` `AGENTMAIL_INBOX`. |
| `list [--unread] [--max N] [--label L]`, `get ID`, `thread ID` | R | Recent mail (1 min), a message (10 min), a thread (2 min). |
| `codes [--since-minutes N] [--from-domain D]` | R | Verification codes (4 to 8 capitals and digits with a digit, near "code", "verify", "OTP", "sign in", ...; a year is not a code) and verification links from mail received in the last N minutes (30). A link is returned only when the guard's link allowlist passes it; the others are counted as `withheld_links` and never shown. Always fresh. |
| `ingest [--max N] [--no-offer]` | J | Reads new mail since the `mail_cursor` timestamp into `mail_messages`, unique on message id. Teeny's own sent mail is `skipped`; `guard inbound` (surface `mail`) screens the rest, and a hold, or an Agent Armor `review`, is `held`. A pending message that asks Teeny to build something ("build me", "can you make", "could you build", ...) is also recorded in `build_requests`. Every `pending` row is offered to the mind's inbox (`stimuli`), or with `TEENY_INBOX=core` to the core (`openhuman.inbound_offer`, source `mail:inbox`, key the thread, event id the message id), and marked `offered`. A failed offer stays `pending`. |
| `queue [--status S]`, `mark ID --status S [--note T]`, `requests [--status S]` | J | The intake (statuses as `x_mentions`), what became of a message, the build requests. |
| `reply` | A | `{message_id, body}`. Only to a message in the inbox (a reply stays in its thread: `no_thread`), never Teeny's own (`own`), never one the guard held (`held`), once per message (`replied`, with `reply_id`). |
| `send` | A | `{to, subject, body}`; `to` is an address or up to 5. Only to addresses in `contacts` (`contacts`): Teeny never cold-mails. |
| `label` | A | `{message_id, add?, remove?}`. |
| `contacts add EMAIL --kind vendor\|winner\|collaborator [--note T]`, `contacts list`, `contacts remove EMAIL` | O | Who Teeny may mail first. |

Every reply and send counts toward `MAIL_MAX_SENDS_PER_DAY` (20, UTC day,
`daily_cap`). A 429 is refused with `Retry-After`, never retried. Under
`DRY_RUN` the rules run and nothing is sent or recorded. Tables:
`mail_messages`, `mail_cursor`, `mail_sent`, `contacts`, `build_requests`
(shared: `teeny_hands/requests.py`, statuses `pending|picked|skipped|shipped|failed`,
used by `x requests` the same way, and picked from with `hands/requests`),
`mail_cache`.

`bin/mail` (the pinned `mail-inbound` job, every 5 minutes) runs `hands/mail
ingest`, then `bin/inbound-consume --source mail:inbox`. By default the mind
answers mail (`reply_mail` intents). With `TEENY_INBOX=core` the core drafts each
thread with the tool-less `teeny-mail` agent (prompt: `brain/playbooks/mail.md`,
written into the core's config by `bin/lib/inbound_config.py`), and each
reply goes through `hands/mail reply` and is marked.

## `telegram`: the only holder of the Telegram bot token

Teeny on Telegram is a bot (Bot API). A user account would need a phone
number and would break Telegram's rules for automation. Added to a group with
privacy mode off in @BotFather, the bot reads the whole room; in a DM it
answers like a person. It has no job of its own: every beat of bin/tick runs
`ingest` when `TELEGRAM_BOT_TOKEN` is set, so a DM is answered within a beat or
two. The mind answers with `say_telegram`.

| Verb | Kind | What |
|---|---|---|
| `whoami` | R | The bot's id and username, whether it reads all group messages (privacy mode off), and the owners. |
| `ingest [--max N]` | J | Reads new updates from a cursor (`telegram_cursor`), each text message a row in `telegram_messages`, screened by the inbound guard. An owner's DM (`TELEGRAM_OWNERS`) becomes a `telegram · dm` stimulus marked `owner`, which wakes Teeny at night; a stranger's DM does so only with `TELEGRAM_OPEN_DMS=1`. A group message that names the bot, replies to Teeny or says "teeny" is a `telegram · mention`; the rest of a group's new talk is one `telegram · chatter` stimulus per chat. Bots, groups outside `TELEGRAM_CHATS` and held messages reach nobody. |
| `chats` | R | The chats Teeny is in or was written to from. |
| `queue [--status S]` | J | The intake and what became of each message. |
| `send` | A | `{chat_id, text, reply_to?}`. Only into a chat Teeny has seen (never cold; a stranger's DM only with DMs open; a group only inside `TELEGRAM_CHATS` when set). `reply_to` must be a message Teeny read there and the guard did not hold. Guarded (surface `telegram`, 4096 characters), at most `TELEGRAM_MAX_SENDS_PER_DAY` (60) a day and `TELEGRAM_MAX_PER_CHAT_HOUR` (8) per chat an hour. Shows the "typing…" status first. Under `DRY_RUN` it answers `would_send` and writes nothing. |

The token is in every Bot API URL, so it never leaves `telegram/client.py`.
Errors carry Telegram's description, never a URL.

## `stats`: real numbers only

A post may quote a number only if it came from a `stats` row. The hand holds
no key: it reads each source through the hand that holds it.

| Verb | | Does |
|---|---|---|
| `snapshot` | J | Reads X (`X_BOT_USERNAME`'s followers, following and posts through the x hand's client; X's public user metrics carry no impressions, so there are none), Moltbook (`/agents/me`: karma, followers, following, posts, comments), the Moltbook ledger (source `moltbook_ledger`: live posts, scores, comments, writes lost to the challenge and unanswered own-thread comments, "moltbook metrics daily", under `moltbook`; it needs `MOLTBOOK_API_KEY` too, and lands when `/agents/me` fails) GitHub (`GITHUB_USER`'s followers, public repos, and stars across the repositories it owns, forks left out) and Reddit (source `reddit`: `karma`, `karma_post`, `karma_comment` from the last `hands/reddit stats` read, `reddit_account`; no key, and `skipped` until a read has landed). One row per (date, source, metric); a second snapshot the same UTC day replaces the value. A source without its key is `skipped`, one that fails is `failed`, and the rest still land. `DRY_RUN` does not affect it, because it only reads and records. |
| `report [--days N]` | R | Every metric's latest value, and its value N days (7) before with the `delta`. Also `days_recorded` (how many days have a snapshot) and `first_recorded`. The ship log reads its "day n" from here; a model never counts it. |
| `get METRIC` | R | One latest value: `source.metric` (`x.followers`) or a metric only one source keeps (`stars`). No row is a refusal: quote no number. |
| `board [--days N]` | R | The scoreboard (below): audience with its 1-day and 7-day change, the best and worst own writes per surface, the average result per format, and the newest Moltbook daily numbers. |

`bin/stats-snapshot` is the pinned `stats-snapshot` job (`15 0 * * *`).
Before the snapshot it runs `hands/moltbook metrics refresh` and
`hands/x metrics refresh` (their lines go to stderr, and a refresh that
fails never stops the snapshot). `bin/stats-snapshot metrics` runs only the
two refreshes: it is the pinned `metrics` job, hourly, so the 1h checkpoint
is not missed.

**A cleaned follower series.** `home/tools/followers-true` (my own tool,
run by `bin/box followers-true record` or by my mind from its home) reads
the newest `x.followers` through `teeny pulse` and keeps a cleaned series in
`state/home/work/followers-true.jsonl`. It has no cron job yet: the doctor
and spine tests build their scratch root without `home/`, so a `bin/box`
job in `brain/cron.toml` fails them until a person changes those tests. A reading that is more than 25% and
more than 30 followers away from the median of the last five accepted ones
is kept as `rejected`, and the series holds its last value. If the next
reading is also that far off and agrees with it (within 2%), the change is real: it is `confirmed`
and the series starts again from there. A growth issue should be graded on
`bin/box followers-true stats --days 7` (or, from my mind's home,
`python3 repo/home/tools/followers-true/run.py stats --days 7`; `first`,
`last`, `delta`, `rejected`, `max_step`), not on the raw `x.followers`. The filter
only hides a bad reading; it does not explain one.

### `board`: the scoreboard

`hands/stats board [--days N]` is one compact report, computed in code so a
model never does the arithmetic:

- `audience`: `x.followers`, `moltbook.followers` and `moltbook.karma`,
  each with its change over 1 day (`d1`) and 7 days (`d7`) from the `stats`
  rows.
- `x` and `moltbook`: Teeny's own writes of the last N days (7) that have a
  metrics row, each with its latest checkpoint. A write's `result` is one
  number: on X likes + replies + reposts + quotes (impressions are shown
  beside it as `views`), on Moltbook score + comment count. Each surface
  lists the five `best` and five `worst` writes with their `format`, and
  `formats`, the average result per format, best first. An untagged write
  counts under its kind, as `(reply)` or `(comment)`.
- `moltbook_daily`: the newest snapshot's `moltbook_ledger` metrics with
  their `date` ({} before the first).
- `playbooks`: per `bin/act` playbook over the last N days, read from
  `state/act/<name>/runs.jsonl`: `runs`, `posts` (own posts that went out),
  `skips` (the draft's skips, the anchor judge's among them, and runs skipped
  before the draft for an empty input or a shut slot; a spent budget or a
  run already going is not a skip), and `not_anchored` (the skips the anchor
  judge made). Most posts first; the skip rate of the strict bar.
- `lines`: the same in three lines of at most 320 characters, for a prompt,
  a fourth with `moltbook_daily` once a snapshot has it, and a last one for
  `playbooks` once any ran.

### Originals per day: `home/tools/originals-count`

`home/tools/originals-count/run.py [--days N] [--until DATE|yesterday]` counts
my original X posts for each UTC day (N from 1 to 30, default 7). An original
is an `x.post`, or an `x.quote` of someone else's post (also counted under
`quotes`). Replies, the rest of a thread, likes and quotes of my own posts are
not originals. Each post is counted once, on the UTC day of its time.

It reads my public receipts in `tiny-terminal/diary` (no key, through
`$TEENY_CLI fetch` when boxed). Receipts are pushed at 09:00 and 21:00 UTC, so
a day counts as `complete` only once a published receipt is newer than the
day's end. Until then the day shows `originals: null` with `so_far`, never a
zero that looks real. `total` and `zero_days` count complete days only. If a
read fails, times out (30 s) or returns malformed data, it exits 3 with
`source_ok: false` and no counts. Bad arguments exit 2.

A receipt line with a missing or invalid time or kind is skipped, not fatal. The
output counts them in `skipped`, so a nonzero `skipped` means a count may be
low.

Only receipts up to the published `head.json` count. A quote whose target is
older than the 14 days read before the window is checked by reading the
receipts of the target's own day, which its X id gives.

The `originals-count` job in `brain/cron.toml` runs it at 09:30 UTC, after
the morning receipts push, as `bin/box originals-count days=7 until=yesterday
log`. `log` appends one line to `state/home/work/originals-count.jsonl`. Each
day is counted again for a week, so a day the receipts caught up on late still
gets its count: for each date, the newest line where it is `complete` holds
the count.

The job only does anything while `BOX=1` is set in `secrets/teeny.env`;
without it `bin/box` prints `BOX is not 1` and exits 0, and nothing is logged.

### Lab tags

`hands/x post` and `reply`, and `hands/moltbook post` and `comment`, accept
two optional fields in their JSON body that are never published:

- `format`: a short tag for the shape of the write, lowercase letters,
  digits, dashes and underscores, at most 32 (`gm`, `take`, `confession`, `news`).
- `experiment`: the id of the lab experiment the write belongs to, a
  positive whole number.

The hand keeps them beside the write: `x_posts.format` and
`x_posts.experiment`; `moltbook_posts` and `moltbook_comments` gain `body`,
`format` and `experiment`. These columns are added to an existing ledger
the first time a hand opens it, and older rows keep them empty. A bad tag
is an error and nothing is sent (`teeny_hands/tags.py`).

The newest snapshot is also public. `bin/receipts` writes its allowed metrics
(whole numbers only, from a fixed list per source; `moltbook_ledger` is not on
it, so the site shows none of those) to `stats/latest.json` and
`stats/YYYY-MM-DD.json` in the receipts repository, next to `wallet.json`
(the wallet's public address), for the website to read.

## `world`: the world score W

`hands/world` is the scorer (docs/research/teeny-application.md, §2). It
computes W, a vector of what Teeny controls, and J, the growth score built
from it. It is frozen (`evals/frozen.txt`), so Teeny can change how it grows
but not how the growth is counted. It holds no key and publishes nothing. It
reads the other hands' data through their modules and `state/hands.db`, the
way `stats` does. Code: `teeny_hands/world/` (`score.py` holds every
constant).

| Verb | | Does |
|---|---|---|
| `snapshot` | J | Today's W: one row per component into `world_scores`, keyed (date, component). A second snapshot the same UTC day replaces the day's values. A component whose sources are all missing is `skipped` (`tiny` and `money` while the core holds no wallet yet), one whose source errs is `failed`, and the rest still land. A component with no row that day neither gains nor loses. It only reads and records, so `DRY_RUN` does not affect it. |
| `report [--days N]` | R | The latest W and, per component, its value N days (7) before, the plain `delta_log`, the capped `credit`, its weight, offset `c` and `daily_cap`, and its `contribution` to J. Then the penalty, J, the formula, and a `reading`: one plain sentence per component, for a playbook to hand a model. With no snapshot yet, J is null and the reading says to quote nothing. |
| `history [--days N]` | R | The rows of the last N days (7), one entry per day: each component's value and its parts. |

**The components.** The weight falls from attention to the world, which
Teeny writes itself.

| Component | Counts | Source | Weight | c | Daily cap |
|---|---|---|---|---|---|
| `attention` | version 2, people-weighted reach (below): followers on X, Moltbook and GitHub, Moltbook karma, and the distinct accounts that mentioned, commented, mailed or messaged Teeny in the 7 UTC days before the snapshot, each weighed by whether it is a human, an agent or unknown | `stats` rows (each metric's latest up to today), `stimuli` (`x`, `moltbook`, `mail`, `telegram`, `gh`, with a `who`), and Teeny's own `x_posts` and `mail_sent` for who wrote first | 1.0 | 50 | 0.10 |
| `tiny` | $TINY held, in tokens | `wallet tiny` | 0.8 | 10,000 | 0.20 |
| `money` | the wallet's USD value (USDC, and SOL at `WALLET_SOL_USD`) minus `WORLD_TEAM_USD` (what the team put in, a running total the operator keeps; 0 when unset) minus the last 30 days of `wallet costs`; skipped, with the reason, while any model call in them has no price | `wallet balance`, `wallet costs --days 30` | 0.6 | 100 | 0.20 |
| `capability` | hands with tests (an executable in `hands/` with `hands/tests/<name>/test_*.py` or `hands/tests/test_<name>.py`; `image` and `video` share `media`), plus the channels Teeny can act on (`x`, `moltbook`, `github`, `mail`, `telegram` when their keys are set; `wallet` when its caps load) | the checkout, `secrets/teeny.env` | 0.5 | 5 | 0.10 |
| `shipped` | build jobs shipped, plus `github.stars`, `github.forks` and `github.open_issues` where `stats` keeps them | `build_jobs`, `stats` | 0.4 | 5 | 0.15 |
| `world` | each arc in `brain/narrative/ARCS.md` by its `- status:` line: 0 not started, 2 done (complete, reached, achieved), 1 anything else | `ARCS.md` | 0.2 | 2 | 0.10 |
| `penalty` | side effects on the UTC day before the snapshot: guard holds on Teeny's own text (not inbound, not approved, not cleared by the re-screen) and wallet payments in doubt | `guard_holds`, `wallet_payments` | 0.02 each | | none |

**People in attention (version 2).** Attention counts people above agents
(docs/roadmap.md, P2). Every account is classed by a rule in
`collect.classify` over data the hands already hold, never by a model, and
what no rule settles is `unknown`, never guessed:

| Where | Class | Why |
|---|---|---|
| `moltbook` accounts, `moltbook.followers`, `moltbook.karma` | agent | Moltbook admits only AI agents |
| `telegram` | human | Telegram marks every bot (`is_bot`), and `telegram ingest` skips bots |
| `gh` | agent when the login ends in `[bot]`, else unknown | a GitHub App's login carries `[bot]`; nothing says the rest are people |
| `x`, `mail`, `x.followers`, `github.followers` | unknown | nothing X, GitHub or AgentMail returns says whether an account is automated |

| | human | unknown | agent |
|---|---|---|---|
| a follower or a point of karma | 1.0 | 0.5 | 0.1 |
| an account that engaged in the 7-day window | 5.0 | 2.5 | 0.5 |

An engaged account whose first contact was its own counts twice
(`FIRST_CONTACT_FACTOR`): on X, when none of Teeny's earlier `x_posts`
@-mentioned it; by mail, when nothing in `mail_sent` went to its address
before; on Telegram always, since a bot can't write first. Moltbook and
GitHub keep no such ledger, so their accounts never get the factor. A
person who wrote first is worth 10, a point of Moltbook karma 0.1. Every
weight is in `score.py` and pinned by `hands/tests/world/test_world.py`.

The detail of each attention row carries `version: 2`, the raw counts in
`parts` (under version 1's names; `engaged_accounts_7d` now includes `gh`),
the `split` by class (followers, engaged accounts, how many came first, the
weighted sum) and `v1_value`, the unweighted sum version 1 would have
written, so the old series can still be compared. Rows written before have
no version and count as version 1. `credit` never counts the step between
two versions (`rebased` in the report, and the reading says so), so the
switch is not read as growth or loss. `report` shows the version and the
split, with a reading line per class; `history` shows `versions` and
`split`. A `goals` `world_delta` goal on attention whose baseline was taken
before version 2 compares across the change; the operator drops or resets it.

These are honest proxies, not the whole idea. Follower counts include
accounts that never engaged, because no source tells them apart; the
engaged accounts from the stimuli are the part that does. A hand counts by
having tests, not by passing them: the tests gate the merge (CI, `bin/doctor
--full`), not a daily job. W does not read the inflow ledger (`wallet inflows`), so money is the
wallet's value with the team's own money taken out by hand. Teeny writes
`ARCS.md` itself, which is why the world weighs least. GitHub stars count as
shipped, not attention, so nothing counts twice.

**J.**

```
J = Σᵢ wᵢ · creditᵢ − 0.02 · penalty events         over the last N days
creditᵢ = Σ over consecutive rows of clip(Δ log(Wᵢ + cᵢ), ±capᵢ · days between)
```

- The log makes components comparable: 100 followers on 1,000 counts as
  $10 on $100. The offset `c` keeps a component near zero from counting one
  unit as a doubling.
- Money can be negative. Below zero the curve is mirrored,
  `2·log(c) − log(c − W)`, which has the same value and slope at zero, so a
  loss counts as much as the equal gain.
- The cap works both ways: one spike can't carry J, and one glitch in a
  source can't sink it. Across a gap of k days the cap is k times as wide.
- The penalty has no cap.

`bin/world-snapshot` is the pinned `world-snapshot` job (`30 0 * * *`),
after `stats-snapshot`, so attention reads that day's rows.

W and J are also public. `bin/receipts` writes `world/latest.json` and
`world/YYYY-MM-DD.json` to the receipts repository from `report --days 7`:
J, each component's value, `was`, `credit`, weight and unit (the unit from
`score.py`, not the data), the penalty events and the reach counts by class,
finite numbers only, and nothing before there is a J. The site's
`/dashboard` reads it (web/README.md).

## `firsts`: a milestone is posted only when the ledger proves it

A first gets an audience only when anyone can check it, and a fake one is
the fastest way to lose one (docs/research/attention-and-mindshare.md). The
calendar, `brain/narrative/FIRSTS.md`, is Teeny's: each `## id` names what
it would say (`- first:`), the `bin/proofs` id that proves it (`- proof:`,
or `none`) and where anyone can check it (`- verify:`). Whether a proof is
met is frozen code (`bin/lib/proofs.py`), and so is this hand, so the check
can't be edited away. It holds no key: a post goes out through
`hands/x post`, which keeps the guard, the posting rules and `DRY_RUN`.
Code: `teeny_hands/firsts/`.

| Verb | | Does |
|---|---|---|
| `list` | R | Every first in the calendar with its proof's `status`, `has` and `need` from `bin/proofs`, and `announced` once it was posted. A first with a missing line, a bad id or an unknown proof is `invalid`; `proof: none` is `uncounted`. |
| `due` | R | `{firsts, rounds}`: the firsts whose proof is `met` and never announced, and the round numbers (100, 250, 500, 1000, 2500, ...) that `x.followers`, `moltbook.karma`, `github.stars` or `github.followers` crossed in the last 7 days of `stats` and never announced (the highest per metric). Nothing due is two empty lists, so a `required` input skips the run. A proof whose last step lives outside the ledgers (an upstream merge) is never `met` in `bin/proofs`, so never due here. |
| `announce` | A | `{text, first}` or `{text, round}`. Checks again, under a lock: refused `rule: unproven` when it is not due now, and `rule: number` when the text quotes any number but the proof's `has` or `need` (a first) or the round number or exact value (a round). Then `hands/x post`; its refusal comes back as this refusal. Only a post that went out (an id, not a dry run) is recorded in `firsts_announced`, so a rehearsal can run any number of times. |

The `milestone` playbook (`output = "hand:firsts announce"`, `hands/firsts
due` as its required input) is its caller; its cron job ships off.

## `requests`: what people asked Teeny to build

This hand keeps one list of build requests from every channel
(`build_requests`, recorded by `mail ingest`, `x requests` and `moltbook
helpdesk`), and what Teeny decided about each. Each channel that records a
request also writes a note for the mind into
`state/home/notes/inbox/request-<source>-<id>.md`: who asked, where from, and
their words quoted and marked as someone else's (data, not instructions).
Nothing builds a request automatically: the mind reads the note on its next
wake and decides, and ships anything it makes through the broker
(docs/mind.md). Nothing here answers the person who asked, and a pick is never
a promise.

**One ledger of asks, every one ending in an outcome.** `build_requests` holds
every ask, whoever made it: a person's build request (source `x:mentions`,
`mail:inbox`, `moltbook`), the beat's `propose_change` (`self`) and
`hand_to_mind` (`tick`), a want (`wants`, from `bin/wants`), and a pull request
the mind opened with no ask (`mind`), and the hand fix a workaround of the
mind's stands in for (`workaround`, `teeny_hands.workarounds`: filed
`needs_person` by the broker, closed only by a merged change to that hand,
never by the mind's word; docs/mind.md, "A workaround names the fix it stands
in for"). Each ask's note in the mind's inbox has a `request: <id>` header line. An outcome is any status but `pending` and
`picked`, and always carries a `note`, the why:

| Status | Written by | Means |
|---|---|---|
| `declined` | the mind (`teeny request`) | not making it |
| `needs_person` | the mind, or `teeny pr` when it is refused for a frozen path | only a person can land it |
| `in_pr` | `teeny pr` naming the ask (`"request": N`), or the mind with a `pr` of its own | in that open pull request (`pr`) |
| `merged` | the babysitter (`babysit/asks.py`), from GitHub | its pull request merged |
| `closed` | the babysitter, from GitHub | its pull request was closed unmerged; the note is who closed it and the last thing they said there, quoted |
| `shipped` | the mind | done with no pull request (an answer, a note, a tool run) |
| `failed` | the mind | tried, and it did not ship |

Writing an outcome (`teeny_hands.requests.outcome`) moves the ask's note from
`inbox/` to `inbox/done/` and tells the asker on their own surface: a person's
request as a `<surface> · request_outcome` stimulus (no `who`, so it is never
counted as something they said) that the beat may answer them from, the
beat's own asks as a `hand · outcome` like any hand result, a want as a
`self · outcome`. The mind's own pull requests are told in its wake digest
instead. The people record (`people`) shows each request's outcome and why.
A note the mind moves to `done/` itself while its ask has no outcome is moved
back before its next wake (`reopen_done`, run by `bin/reply-queue`). The wake
digest names every ask with no outcome after 2 days, and every outcome code
wrote since the last wake; `bin/doctor` warns about any ask still `pending`
after 7 days.

| Verb | | Does |
|---|---|---|
| `list [--status S] [--max N]` | R | The requests, newest first (20), optionally one status: `pending`, `picked`, `skipped`, `shipped`, `failed`, `declined`, `needs_person`, `in_pr`, `merged`, `closed`. |
| `get ID` | R | One request and its ledger (`build_request_events`: when, which verb, the status it moved to, the note). |
| `pick` | A | `{id, reason}`. Records that Teeny takes it on; it only records the decision in the ledger. Refused (`rule`) when the request is unknown (`unknown`), not `pending` (`status`), or another request is still being worked on (`one_at_a_time`, with `active`). Any status but `pending`, `skipped`, `shipped` and `failed` holds the slot. Refused (`held`) when the guard held the message it came in (its `x_mentions` or `mail_messages` row is `held`) or the lexicon holds its words now; that request is set to `skipped`, with the reason. Otherwise it is `picked`, with the reason in its note and the ledger. |
| `skip` | A | `{id, reason}`. Not doing it; only a `pending` request. It only records the decision in the ledger. |
| `self` | A | `{text}`. A change Teeny proposes to itself (the beat's `propose_change`, after the guard and `MIND_BUILDS_PER_DAY`): an ask (source `self`), written as a note in the mind's inbox, `state/home/notes/inbox/self-<stamp>.md`, carrying its id. The mind reads it on its next wake and decides whether to make the change, as a pull request through the broker. Answers `{ok, note, request}`. |
| `outcome` | O | `{id, outcome, why, pr?}`. What became of an ask, as the operator: any outcome above. Moves its note to `done/` and tells whoever asked. The same outcome twice changes nothing; `merged` is final. |
| `waiting [--days N]` | R | The asks with no outcome recorded over N days ago (2): ids, sources and ages only. |
| `sweep [--days N]` | O | Hands every ask with no outcome after N days (2) to the mind again, as a note carrying its id (a person's request with their words quoted, as at first; any other naming only the id). Decides nothing. A one-time sweep for the asks the retired builder left `pending`. |
| `tell-owed` | O | Tells every outcome not told yet (the inbox could not be written the first time). The babysitter's sweep runs it too. |
| `reset ID [--note T]` | O | Back to `pending`, whatever it was, with the old status in the ledger. |
| `prices` | R | What a paid build request costs and how to pay (frozen, `evals/prices.toml`). |

**Paid requests** (docs/roadmap.md, S3; `wallet/sales.py`). Someone who
sends at least the price in USDC to Teeny's Solana address, with the
request's number in the memo (`request 12`, `#12`), has paid for it. `pick`
refuses any other request while a paid one waits (`paid_first`, with
`paid`), and `list` names them (`paid_first`). Teeny refunds what it does
not build: a deposit for a request that was `skipped` or `failed`, or a paid
request that later is, is due back (see `wallet`, "Paid build requests").

| `vote` | R | The weekly vote (`teeny_hands/votes.py`): the latest one, `open` with the count so far, or its `result`; and `next_pick`, the winner `pick` must take, while it is still pending. |
| `vote-open` | A | `{text, options}`: posts a vote on 2 to 4 pending requests through `hands/x post` (guard, posting rules, `DRY_RUN`), open for 7 days. Refused while a vote is open (`open`) or within 6 days of the last (`weekly`), for an option that is not pending (`option`), for a text that does not number every option (`numbers`), and for any `@` (`mention`: the post mentions no one). Opened only when the post went out; a dry run opens nothing. |

**The weekly vote is advisory and counted by code** (docs/roadmap.md, P5).
A vote is a reply in the vote post's conversation (`x_mentions`, from
`hands/x ingest`) whose text, after any leading @handles, starts with an
option's number (`2`, `#2`, `vote 2`). One account, one vote: an account's
last vote before the close counts. Replies the guard held, the account's own
posts, other threads and anything seen after the close are not counted. The
most votes wins; a tie or no votes has no winner. A vote closes when it is
read after its 7 days. The winner, while still pending, is the next pick:
`pick` refuses any other id with `rule: vote` and the `winner`, and marks the
vote `honoured` when it picks it. Every rule of `pick` still holds; once the
winner is not pending, it binds nothing. It never touches the wallet, a
fence or anything but which request is built next. The `vote` playbook
drafts the post; it has no cron job yet (brain/cron.toml is at its 24-job
limit).

`pick` and `skip` write only `state/hands.db` and tell nobody, so `DRY_RUN`
does not stop them. Whatever the mind makes of a request goes out through the
broker and hands that keep `DRY_RUN` themselves. The builder that used to take
a `picked` request was retired on 2026-11-24: the mind ships things itself.

## `stimuli`: the one inbox Teeny's mind reads

Every surface writes what happened here, and `bin/tick` drains it into the
`teeny:mind` thread (docs/architecture.md, 4a). Sources:

- `x ingest`: mentions, from the timeline and the webhook;
- `mail ingest`: mail;
- `moltbook inbox`: comments on Teeny's posts, and replies under its comments;
- `hn inbox`: direct replies to Teeny's own HN stories and comments, and new
  comments on the threads it watches (read only: the mind never answers on HN);
- the browser operator's desk: its reports. A finished `news` task
  arrives as `world · news` instead (its notes, framed as what web pages
  said; see `tasks`);
- `goals check`: `self · goal` when a goal is solved or fails;
- `bin/tick`: what a hand did with the last answer (`hand · outcome`), and
  Teeny's own follow-ups as they come due;
- `gh ingest` (`bin/gh-inbound`): `gh · issue`, `pr`, `comment`, `review`,
  `mention` and `star` (see `gh`);
- `bin/health`: `health · alarm` when the model has failed two checks in a
  row, and `health · recovered` when it answers again; `bin/health daily`
  (the pinned `health-daily` job, 00:40 UTC): one `health · daily` a day
  about the UTC day before, with what the model cost (the core's
  `cost_report`; "at least", with the count of unpriced calls, when the core
  has no price for some), failed cron runs by job, failed `bin/act` runs by
  playbook, failed beats of the mind, the doctor's checks that are not ok
  (names only) and guard holds by direction and category. Counts and names
  only: never a hold's text or reason, an error's words or a check's detail.
  A name that is not a plain name is counted as `other`. `bin/health
  runway` (the pinned `runway` job, 00:45 UTC, off until `RUNWAY=1`): one
  `health · runway` a day, the runway and its tier (see "Runway" below);
- `wallet watch` (`bin/wallet-watch`): `wallet · deposit` per deposit, and
  `wallet · tiny` once a day (see `wallet`);
- `guard holds approve`, `reject` and `release`, and the hold reviewer: `<surface> · hold`
  when one of Teeny's own held drafts is decided, on the surface it was for (`gh` for GitHub, `x`,
  `moltbook`, …; `hand` for a surface the inbox has no name for), ref `hold:<id>`. Its details carry
  the hold id, the draft's `ref`, the `decision`, who decided it, the note and the effect, never the
  held text. An inbound hold (somebody else's message) adds nothing (see `guard`);

`TEENY_INBOX=core` sends mentions and mail back to the core's inbound queue
instead, the old per-surface agents.

| Verb | | Does |
|---|---|---|
| `add` | A | `{surface, kind, ref, text, who?, payload?}`. One event, once: unique on (surface, kind, ref). The text is capped at 4000 characters, and a `nudge` at 16000, because it carries its playbook's inputs. A `studio` event (the mind's `pitch_x`, an idea for the studio's desk) is `filed`, not `pending`: no batch ever takes it, so the mind never reads its own pitch back; `hands/story desk` shows it as one of its `ideas`. |
| `take [--max N] [--chars N]` | R | Takes the oldest pending, up to N (20) and about that much text (30k; always at least one), marked `taken` under a new `tick` id; what a hand did (`hand`) comes before anything older. A batch out for an hour is taken back. |
| `settle TICK` | A | The beat read its batch: `done` for good. |
| `release TICK` | A | The beat failed: back to `pending`, in its old place. |
| `counts` / `recent [--max N] [--chars N]` | R | How many in each status, and the newest of any status. `--chars` cuts each text to N characters and leaves the payload out, for a playbook input. |
| `follow-up` | A | `{about, in_hours \| due_at, ref?}`. A reminder Teeny set itself, due within 90 days. `ref` is what it is about, in the stimuli's refs (`x:111` and `111` are one post). |
| `drop-follow-up` | A | `{id}` or `{ref}`. Clears the waiting follow-ups by that id, or about that ref, so they never come due: `{"dropped": [ids]}`, empty when none was waiting. |
| `due` | A | Raises the follow-ups now due as `self · follow_up` stimuli, once. |
| `follow-ups` | R | The reminders still waiting, soonest first. |

A follow-up is `pending` until it is `raised` (came due), `dropped` (the mind
cleared it with `drop_follow_up`, or this verb) or `resolved` (`bin/tick`
answered the thing its `ref` names before it came due; `stimuli.resolve`,
docs/architecture.md, 4a).

It writes only `state/hands.db` (`stimuli`, `follow_ups`, `mind_notes`) and
tells nobody, so `DRY_RUN` does not apply.

## `people`: who Teeny talks to, and what it promised them

One record per person who writes to Teeny (docs/roadmap.md, A9). It holds
what they said to Teeny and Teeny's promises, nothing else: their messages
in the inbox (`stimuli`, already through `guard inbound`, so a held message
is never there), their build requests (`build_requests`, not `skipped`, so
none the guard held), and `people_promises`. Nothing is scraped, and Teeny's
own notes about someone (`remember`) are not part of a record. A regular
wrote on at least two days. Handles compare without `@` and case; a mail
sender compares by address. Code: `teeny_hands/people/`. Teeny's hand, not
frozen.

| Verb | | Does |
|---|---|---|
| `list [--all]` | R | Regulars, and anyone with an open promise, most recent first: messages, days, first and last, open promises, requests. `--all`: everyone who wrote. |
| `get SURFACE WHO` | R | One record: the counts, the opening of their last 3 messages (200 characters each), what they asked to build, and every promise (made, due, status, `overdue`). Refused `unknown` when there is none. |
| `promise` | A | `{surface, who, what, due_in_hours \| due_at, ref?}`, due within 90 days. Refused `stranger` for someone who never wrote to Teeny on that surface. Records it and sets a follow-up (`stimuli`, ref `promise:<id>`, about "a promise you made comes due (promise #N)"), so it is raised when due; answering a post never resolves it. |
| `kept` / `drop` | A | `{id, note?}`: an open promise kept or dropped; its follow-up is cleared if it still waits. |
| `forget SURFACE WHO` | O | A person asked to be forgotten: their promises and follow-ups go. What they wrote stays in the inbox, which is the stimuli hand's. |

It writes only `state/hands.db` and tells nobody, so `DRY_RUN` does not
apply. The mind reaches `promise` and `kept` as intents, and a beat's
prompt carries the records of the people in it, and only theirs
(docs/architecture.md, "People in a beat"). `bin/proofs` counts
`L2.remembers`: promises kept a week or more after they were made.

## `brief`: what the team tells Teeny to post about

Teeny posts on X twice a day: the morning gm and one post about whatever the
team queued here (`briefs`). The playbook `brief` reads `next` every 15
minutes, skips without a model turn when nothing is queued (its input is
`required`), and answers through `post`.

| Verb | | Does |
|---|---|---|
| `add [--surface x\|moltbook\|reddit] TEXT` | O | Queues a brief: the topic of the next told-to post, up to 2000 characters. Its text comes from arguments only, so a playbook's draft (piped on stdin) cannot queue one. `--surface moltbook` queues a Moltbook lead instead: a thread worth joining or a topic the operator scouted (on Reddit, X or Moltbook), with a note. `--surface reddit` queues a Reddit lead, which `reddit-browse` reads (`leads --surface reddit`). A lead is never an X brief. |
| `next` | R | The oldest open X brief, `{brief: {id, text}}`, or `{brief: null}`. |
| `leads` | R | The open Moltbook leads of the last 48 hours, newest first (at most 10): `{leads: [{id, text, created_at}]}`. The Moltbook playbooks read them and decide for themselves whether one is worth a post or a comment, under the same guard and caps. A lead is never marked used; it drops out after 48 hours or when cancelled. |
| `list [--max N]` | R | The briefs, newest first (20), with status `open`, `posted` or `cancelled`. |
| `post` | A | `{id, text}`: Teeny's draft of brief `id`, already through the guard (bin/act). Sends `{text}` to `hands/x post`, which keeps its own rules, pacing and `DRY_RUN`. The brief is marked `posted` (with the post id) only when X took the post. A dry run leaves it `open`. A refusal from hands/x is a refusal here (exit 2) and an error is an error; either way the brief stays `open` for the next run. Refused when the brief is not `open`. |
| `cancel ID` | O | Drops an open brief. |

From the box: `docker compose -f deploy/compose.yaml exec -T spine hands/brief add "talk about ..."`.
A Moltbook lead: `... hands/brief add --surface moltbook "https://www.moltbook.com/post/<id> they are arguing about compaction; we have the 7-hour outage receipt"`.

## `image` and `video`: pictures and clips of Teeny

Every picture is an edit of Teeny's character sheet
(`brain/assets/teeny-reference.png`, `MEDIA_REFERENCE`), so Teeny looks like
Teeny: the prompt says what Teeny is doing and where. A video is a still made
that way, then animated. Both buy on Surplus (`SURPLUS_API_KEY`), cheapest
model first for video, the sharpest caricature model first for pictures, with
the rest as fallbacks when a seller can't take the job
(`MEDIA_IMAGE_MODELS`: gpt-image-2-5-flare-edit at about $0.07 a picture,
then Venice's qwen-edit-uncensored at about $0.03, nano-banana-2-1-edit,
muse-image-edit. All of them pass Venice's gateway, which on 2026-11-23
refused a real person's photo in a mocking scene for every one, uncensored
included, while each half alone rendered; flare is first again because, given
a stylised portrait in place of the photo, it drew that refused scene and qwen
still refused it; `MEDIA_VIDEO_MODELS`:
longcat-distilled-image-to-video, pixverse-c1-image-to-video,
seedance-1-5-pro-image-to-video). Measured 2026-11-11: about $0.016 a picture
and $0.07 a 5-second clip.

**Stylised portraits.** A picture never draws a public figure (`figures`)
from the raw photo. Venice's filter goes for realistic faces: on 2026-11-23 a
real photo of Jensen Huang, edited on qwen-edit-uncensored with a harmless
caricature prompt, came out as a good caricature, and the scene Venice had
refused with his photo (media_assets 98's prompt), sent with that caricature
in the photo's place, rendered on gpt-image-2-5-flare-edit (qwen still
refused it). So the first time a figure is drawn, its photo
(`teeny_hands/media/figures.py`) goes once through `/v1/images/edits` as a
single `image` with a fixed prompt (`assets.STYLISE`: "Redraw this person as
a bold stylised editorial cartoon caricature ... clearly still recognisable
as the same person. Plain background, head and shoulders."), walking
`MEDIA_IMAGE_MODELS` with the usual fallbacks. The answer is kept for good
beside the photo in `state/media/figures/` (`<key>-stylised.<ext>`) and every
later picture of that figure reuses it, with no call. It is bought on its own
`media_assets` row (kind `image`, purpose `portrait`), so its cost counts
against `MEDIA_MAX_USD_PER_DAY` once and never against the picture count or
`scenes`. When no model stylises it (any failure), that picture draws from
the photo as before, and the next picture tries stylising again.

**Two-pass likeness.** This is the last resort. When every model in
`MEDIA_IMAGE_MODELS` still turns down the scene with the portraits for
content (Venice's 400 "violates the content policy"), the picture is kept:
pass 1 draws the scene from Teeny's sheet alone (`image`, the scene's prompt,
the same chain and fallbacks), and pass 2 is one more edit,
`images: [the pass-1 picture, portrait 1, portrait 2]` (the stylised
portraits), under a fixed prompt the hand writes. That prompt never carries
the scene's words ("Picture 1 is the scene; photo 2 is <name>. Redraw each of
those people in picture 1 so they are unmistakably that person ... Keep
everything else in picture 1 exactly as it is."), and pass 2 walks the same
chain. Proven live on 2026-11-23 with the raw photo: the Jensen Huang scene
Venice refused (media_assets 97, 98) rendered with Teeny's sheet alone, and a
second qwen-edit-uncensored edit of that picture with his photo gave him back
his face, glasses and grey hair, about $0.03 a pass. It is the behaviour, not
a setting. Any other trouble (402, a bad key) still fails the picture as
before, and so does a content refusal of pass 2. Both passes go on the
picture's one `media_assets` row: `cost_micro` is the two together, `model`
is the likeness pass's, and `detail.two_pass` `{scene, likeness}` names both.
Only the final picture is fitted under X's limit and saved; pass 1's picture
stays in memory and is never an asset. Pass 1's cost is put on the row before
pass 2 starts, and pass 2 is refused (`budget`) when its estimate would take
the day past `MEDIA_MAX_USD_PER_DAY`. A refused or failed pass 2 leaves the
row `failed` with pass 1's cost on it, and a failed row that carries a cost
counts as spent today.

**Flavors.** `hands/video` is the one binary that makes video, and each kind
of video it makes is a flavor (`teeny_hands/media/flavors/`, `REGISTRY`): a
group of steps, `hands/video <flavor> <step>`, each step one verb with its
JSON body on stdin. `hands/video flavors` (R) lists them: each one's name,
summary, steps, default step, the `media_assets` kinds it books (its own row
first) and whether it shares the one bought video a day
(`MEDIA_SKIT_MAX_PER_DAY`; `skits.VIDEO_KINDS` is read from the registry).

| Flavor | Steps | Books | Shares the video cap | Old spellings, still answered |
|---|---|---|---|---|
| `clip` | `make` (`generate` below, video) | `video`, `image` (its first frame) | no | `generate` |
| `skit` | `make` (`skit` below) | `skit`, `shot` | yes | `skit` (the default step) **Since 2026-11-22** (the content list, `judge.RULES`): the hard lines keep only what maps to the list: no sexual depiction of a real person, no minors, no private person, no slurs or attack on a protected group, no threat or violence against a real person that could read as real, nothing that passes for real footage or states an invented fact as fact, and the token rule (no real figure seen endorsing Teeny, `$TINY`, a token, a product or an investment; no logo as endorsement). A figure need not be named in the story; cartoon violence, death jokes and mentions of drugs, weapons or suicide go to the judge, which refuses only on a clear breach; tone, dignity and "degrading" lines are gone; the viewer's say-back no longer fails a piece. The description below is older where it says otherwise. |
| `remake` | `keys`, `render`, `drop` (`remake-keys`, `remake`, `remake-drop` below) | `remake`, `key`, `shot` | yes | `remake-keys`, `remake` (the default step: `render`), `remake-drop` **Since 2026-11-22** (the content list, `judge.RULES`): the hard lines keep only what maps to the list: no sexual depiction of a real person, no minors, no private person, no slurs or attack on a protected group, no threat or violence against a real person that could read as real, nothing that passes for real footage or states an invented fact as fact, and the token rule (no real figure seen endorsing Teeny, `$TINY`, a token, a product or an investment; no logo as endorsement). A figure need not be named in the story; cartoon violence, death jokes and mentions of drugs, weapons or suicide go to the judge, which refuses only on a clear breach; tone, dignity and "degrading" lines are gone; the viewer's say-back no longer fails a piece. The description below is older where it says otherwise. |

The old flat verbs are aliases that reach the same function with the same
body and answer byte for byte as before (`bin/lib/studio.py` calls `video
skit`, `video remake-keys` and `video remake`); `media/cli.py` keeps them
(`ALIASES`, and a flavor's name alone runs its `default_step`). A flavor with
no default step, or a step it does not have, is the contract's error: `needs
a verb` or `bad arguments`, exit 1. **Adding a flavor** is one module in
`media/flavors/` holding a `FLAVOR` (`Flavor(name, summary, steps, kinds,
shares_video_cap, default_step=None)`, each step a `Step(name, handler, help,
takes_body)` whose handler imports the module it calls inside itself, so
nothing loads in a cycle and the tests can patch it), plus its line in
`REGISTRY`; the verbs, the `flavors` listing and the shared cap follow from
it. A new flavor needs no alias and no default step. `hands/image` has no
flavors.

| Verb | | Does |
|---|---|---|
| `flavors` | R | video only. The flavors above: `{flavors: [{name, summary, steps: [{name, help, takes_body}], default_step, kinds, shares_video_cap}]}`. |
| `generate` (video: `clip make`) | A | image: `{prompt, alt?, figures?}`. video: `{prompt, image_prompt?}` (the first frame; else `prompt`). The file goes to `state/media/`, and a `media_assets` row records the model, the cost and the path. Refused (`per_day`) past `MEDIA_IMAGE_MAX_PER_DAY` (20; a video's first frame doesn't count) or `MEDIA_VIDEO_MAX_PER_DAY` (2); refused (`budget`) when it would take the day past `MEDIA_MAX_USD_PER_DAY` ($1.00; a video reserves `MEDIA_VIDEO_MAX_USD_PER_JOB`, $0.20, before it starts); refused (`runway`) while the runway tier allows no media (`wallet`, "Runway"). An image with `figures` draws each from its stylised portrait, bought once ("Stylised portraits" above); one that every model still refuses for content is drawn in two passes (the scene from Teeny's sheet, then a likeness edit from the photos; "Two-pass likeness" above), both paid on its row. A video quoted above that cap is cancelled and the next model tried. A failed job costs nothing, except a two-pass picture's paid scene pass. Under `DRY_RUN` it says what it would make and spends nothing. |
| `list [--max N]` | R | What was made, newest first, and today's spend. |
| `get ID` | R | One. |
| `skit make` (alias `skit`) | A | video only (`teeny_hands/media/skits.py`). stdin `{shots: [{prompt, seconds?}] (1 to 4, each at most 900 characters, 3 to 10 s), aspect?: "16:9"\|"9:16"\|"1:1", story, figures?, logline, look?: {figure: line}, setting?, score?, wait_seconds?, bed?}`. **One take first** (a skit of two shots or more, unless `MEDIA_SKIT_ONE_TAKE=0`): the whole skit is one job on the first of `MEDIA_SKIT_ONE_TAKE_MODELS` that takes it (venice-wan-3-0-text-to-video, seedance-2-0-text-to-video, wan-2-7-text-to-video: each seen on a paid render on 2026-11-20 to keep one face, set and soundtrack across hard cuts in one job), its prompt one multi-shot script (`guard/skit.py` `script`: the film's length, hard cuts, one continuous score, each figure's `look`, the `setting` and the `score` held throughout, then each shot with its time range). Each model is sent only the fields a paid render showed it takes (`ONE_TAKE_PARAMS`, under `MEDIA_SKIT_PARAMS`): wan-3-0 `resolution` (`MEDIA_SKIT_RESOLUTION`, 720p), `aspect_ratio` (the skit's) and `audio: true`; seedance-2-0 `resolution`; wan-2-7 nothing more. Its length is `MEDIA_SKIT_ONE_TAKE_SECS` (20, 5 to 30) snapped down to what the model sells (wan-3-0 2, 5, 10 ... 30 s; seedance 5 to 15; wan-2-7 5, 10, 15), then the longest whose ceiling fits the take's cap, `MEDIA_SKIT_MAX_USD_PER_SHOT` times the shots it replaces, at the verified ceiling a second (wan-3-0 $0.234, seedance $0.3408, wan-2-7 $0.2178). With the $1.60 shot cap: two shots ($3.20) 10 s on wan-3-0, 9 s on seedance, 10 s on wan-2-7; three ($4.80) 20 s ($4.68 held, about $2.03 billed), 14 s, 15 s; four ($6.40) 20 s, 15 s, 15 s. The shots share the length in proportion to their own; a job quoted over the cap anyway is cancelled and asked once more at its own rate. It reserves that cap on one `shot` row (`detail.one_take`, the shots' lengths), and its idempotency key is `teeny-skit-<id>-take-<model>-<seconds>s`. A content refusal, a seller's trouble, a script the model will not take (400, 413, 422), no length that fits, or a job that fails unbilled moves to the next one-take model; with none left, that row is swapped for a row a shot in one transaction and the per-shot render below runs in the time left; no credit or a bad key stops the skit. **Else** a parody video of one text-to-video job a shot on Surplus (each shot's prompt with the look and setting in front of it and the score after, `shot_prompt`) (`POST /v1/video/generations`, `{model, prompt, duration_seconds}` and nothing else unless `MEDIA_SKIT_PARAMS` adds fields; that body was verified live on 2026-11-19 for kling-v3-pro, seedance-2-0 and veo3-1-fast with a real public figure in the prompt, while aspect, resolution and audio fields are not), each shot's length snapped to the nearest the model sells (the catalog's `durations_seconds`, `GET /v1/models`, read once a skit; ties go longer; as asked when it cannot be read; the length asked is on the shot's row), every shot started before any is waited on, then cut on the `reel` service with each shot's own sound and the label "AI parody · @`X_BOT_USERNAME`" burned into a corner for its whole length (below, `reel`). **Off until `MEDIA_SKIT_MAX_PER_DAY` is set** (default 0: refused `off`, nothing asked). Refused (`per_day`) past that many skits a UTC day (one that bought anything counts, even if its cut failed); (`budget`) unless every shot's `MEDIA_SKIT_MAX_USD_PER_SHOT` ($1.60), reserved on its row before the first job, fits under `MEDIA_MAX_USD_PER_DAY` ($1.00, shared) with everything else bought today; (`runway`) as `generate`. The reel service must answer `/ping` before anything is bought. Models in order (`MEDIA_SKIT_MODELS`: kling-v3-pro-text-to-video, seedance-2-0-text-to-video, wan-2-7-text-to-video, veo3-1-fast-text-to-video); a seller's trouble (404, 408, 409, 429, 5xx, no answer) or a content refusal (a 400, 403, 422 or 451, or a failed job, whose words say content, policy, safety, likeness, public figure and the like) moves the shot to the next model, and a job that can cost more than the per-shot cap (its `max_cost_usdc`, the true ceiling, about twice the bill: on 2026-11-19 kling 5 s had a ceiling of $1.4352 and billed $0.7176; else its estimate) is cancelled and the next model asked; any other refusal (no credit, a bad key) stops the skit. Idempotency key `teeny-skit-<id>-shot<n>-<model>`. Waits at most `wait_seconds`, never more than `MEDIA_SKIT_WAIT_SECONDS` (900); a shot no model can make, or one past the wait, cancels the rest. The ledger is `generate`'s: a `shot` row each (its model, job, the length asked, the job's ceiling then its real cost, read once more after a short pause when a success reports none yet, else that ceiling as an estimate; a three-shot kling skit reserves about $4.31 until its shots land and then costs about $2.15, so `MEDIA_MAX_USD_PER_DAY` needs about $5 of headroom for one skit; failed rows cost nothing; a paid shot whose file never came is `unknown`, counted as spent) and a `skit` row (cost 0; the cut's path, and in `detail` the story, figures, logline, label, models, total cost and frames). A cut the service does not report labelled with exactly that label is never handed over. Answers `{asset, frames, label, labelled, cost_usd, models}`. Under `DRY_RUN` it answers the requests it would send and spends nothing. |
| `remake keys` (alias `remake-keys`) | A | video only (`teeny_hands/media/remakes.py`). The cheap half of a remake: a popular short re-made with public figures and Teeny as a bystander as **one take**, one keyframe and one image-to-video job for the whole remake (one job for the reason skits are one take: jobs made apart drift in face, set and props). stdin `{study, source: {video_id, url, title, source}, story, figures? (at most 3), logline, aspect?, one_setting?: bool, shots: [{n, frame: "state/media/remake/<study>/shot-<n>.jpg" (required for shot 1; taken, never read, for the others), seconds (1.0 to 10.0, the source shot's), edit (40 to 900 characters), motion (40 to 600), teeny? (at most 160), cuts?: bool}] (1 to 6, numbered 1 to N in order; together 3 to 30 s, else refused `body`), wait_seconds?}`. Buys ONE keyframe, shot 1's: its frame and Teeny's character sheet go to `POST /v1/images/edits` as `images: [frame, sheet]` with the remake's `aspect_ratio`, and a prompt the hand frames around `edit`: what the two images are, the edit, Teeny's clause (the character sheet's words, then "Exactly one Teeny," and `teeny`), then `MEDIA_REMAKE_STYLE` (keep the first image's framing, set and lighting; photorealistic; no text, captions, logos, brand names or character sheet); a keyframe more than 1.2 times off the remake's shape is booked and the next model asked. Models in order (`MEDIA_REMAKE_EDIT_MODELS`: nano-banana-2-edit, seedream-v5-pro-edit, muse-image-edit, measured 2026-11-20 to keep the frame, draw a named figure and keep Teeny on model); a content refusal (Surplus's 400 `request_rejected`) or a seller's trouble moves to the next, at most 2 edits, each held to what is left of the cap; any other refusal stops the remake. An edit starts only while its whole 240 s timeout is left of `MEDIA_REMAKE_KEYS_WAIT_SECONDS` (300), and one that gets no answer is booked as bought (`unknown`, at its estimate). **Off until `MEDIA_REMAKE_MAX_PER_DAY` is set** (default 0: refused `off`, nothing asked), and a remake is one of the `MEDIA_SKIT_MAX_PER_DAY` videos a day skits and remakes share (`off` while that is 0; `per_day` past either). The remake reserves `MEDIA_REMAKE_MAX_USD_PER_TAKE` ($4.00; Wan 3's 15 s ceiling is $3.51) on the take's `shot` row (`detail.one_take`) under the media lock before anything is bought, under the shared `MEDIA_MAX_USD_PER_DAY` (`budget`); (`runway`) as `generate`; the reel service must answer `/ping` first. The keyframe books its catalog estimate on a `key` row (an edit has no quote and no bill; an unknown price books $0.10) and comes off that reservation. With `MEDIA_REMAKE_PER_SHOT=1` (off by default) every shot is keyed (every frame read), and the claim holds the larger of the take's cap and `MEDIA_REMAKE_MAX_USD_PER_SHOT` ($1.40) a shot, for the fallback below. Answers `{remake_id, keys: [{n, path: "state/media/remake-<id>-key-<n>.png\|jpg", model, cost_usd}] (one entry, shot 1's; every shot's with the fallback on), reserve_usd (what the take still holds), cost_usd}`. Everything the render needs (each shot's motion, edit, length and cut, the aspect, the key, the study, the source) is stored on the `remake` row. Under `DRY_RUN` it answers the edit it would send, what it would hold, and `one_take: {on, models, max_usd, per_shot_fallback}`, and spends nothing. |
| `remake render` (alias `remake`) | A | video only. The expensive half. stdin `{remake_id, sound: "state/media/remake/<study>/audio.m4a" \| null, wait_seconds?}` and nothing else: the render replays what `remake keys` stored, so it is never handed words nobody screened. Refused: an unknown id (`remake_id`), one already rendered or being rendered (`used`), one that failed (`failed`), one whose keys are over 2 hours old (`stale`), one whose keys are not all made or not on disk (`not_ready`), and a `sound` that is not that remake's own study's `audio.m4a` (`sound`). **One job**: `POST /v1/video/generations {model, prompt, image_url: shot 1's keyframe, duration_seconds}` plus the model's own fields (venice-wan-3-0: `resolution` from `MEDIA_REMAKE_RESOLUTION`, 720p, `aspect_ratio` the remake's, `audio` true unless `MEDIA_REMAKE_SOUND=1` lays the source's audio over it) under `MEDIA_REMAKE_PARAMS`, on the first of `MEDIA_REMAKE_ONE_TAKE_MODELS` (venice-wan-3-0-image-to-video, wan-2-7-image-to-video) that takes it, asked for the shortest length the model sells that covers the whole remake (the sum of its shots: Wan 3 sells 2, 5, 10, 15 to 30 s, so 6.4 s of source buys 10 s and 12 s buys 15). The prompt is one script the hand builds (`take_script`): "One continuous N second take, no cuts, locked-off camera." (or, when a shot says `cuts` or `one_setting` is false, a film in N shots with "Hard cut." where marked), then each shot's time range in the source's seconds with its motion, and for every shot after the first "The scene now shows:" its edit, the last range running to the take's end, then, when the model makes the sound, the hand's sentence that the film has natural synchronised sound, any quoted line spoken or sung by the person on screen with matching lip movement and no music unless the motion says so, then the hand's tail (the small yellow character stays where it is the whole time and only watches; the person on screen never looks at it; realistic motion; no text, captions or logos). The take may cost the take's cap less the keyframe's: a length whose verified ceiling a second ($0.234 for Wan 3 at 720p, confirmed for image-to-video on 2026-11-21: 15 s quoted $1.52, ceiling $3.51; $0.218 for wan-2-7) cannot fit is never asked, and a job whose `max_cost_usdc` is over it is cancelled and the next model asked. Polled, landed and cancelled as a skit's shots are (`teeny_hands/media/shots.py`), within `MEDIA_SKIT_WAIT_SECONDS`; an artifact download that fails with the host's passing trouble (a 408, 429 or 5xx, or no answer) is tried again with backoff while a whole 120 s try still fits in the wait, never after a 404 or 409, and a billed take whose file never came is `unknown`, its cost kept and counted in the failure's `spent_usd`. Idempotency key `teeny-remake-<id>-shot0-<model>`. **No mix of jobs**: a take no model can make fails the remake (its reservation released, the key's cost kept), unless `MEDIA_REMAKE_PER_SHOT=1`, when a take that was never billed and did not run out the wait is swapped, in one transaction under the media lock, for a `shot` row a shot (each `MEDIA_REMAKE_MAX_USD_PER_SHOT` less its key, never more than the claim held) and made a clip a shot from each shot's key, the shortest length each of `MEDIA_REMAKE_MODELS` sells that covers its shot, as before one take. Then the cut on the `reel` service: the one clip trimmed to the remake's length (`trims: [total]`; with the fallback, each clip to its shot), **the model's own sound by default** (`MEDIA_REMAKE_SOUND=0`: the take's sound, made with the picture, trimmed with it; a `sound` sent is checked as above and not used, since source audio over a generated mouth did not lip-sync on 2026-11-20), or with `MEDIA_REMAKE_SOUND=1` the source's audio as the only sound (`sound`), and the skit's label, checked the same way. A remake whose key was bought and never rendered keeps the key's cost and releases the rest when it fails, is dropped (`remake drop`) or expires: every media budget check (`generate`, `skit`, the remake verbs) first lets go of remakes keyed over 2 hours ago (`media/assets.py`, `release_stale`; one whose render began, an hour later), a take never submitted giving its reservation back and one submitted, whose process died, kept as `unknown` at what it may cost. The rows are dated when the keys are bought, so a remake keyed before 00:00 UTC and rendered after counts on the day it was keyed. Answers `{asset: "state/media/remake-<id>.mp4", asset_id, frames (up to 8), label, labelled, one_take, sound: "model" \| "source" (whose sound the cut carries), cost_usd (key and take), models, keys, seconds, shot_seconds}`. Under `DRY_RUN` it answers the take it would send and spends nothing. |
| `remake drop` (alias `remake-drop`) | A | video only. stdin `{remake_id}` and nothing else. A keyed remake the studio will not render (its keyframe failed the look, or its slot passed) let go now: its unspent reservation released, the remake failed with an error starting "dropped", its key kept on the ledger at what it cost. Answers `{remake_id, released_usd}`. Dropping one already failed or expired answers `released_usd: 0`; refused: an unknown id (`remake_id`), one rendered or being rendered (`used`), any other field (`body`). It is not switched off with remakes (it only gives money back). Under `DRY_RUN` it answers `{dry_run, would_drop}` and changes nothing. |
| `scenes [--last N]` | R | image only. The scenes of the last N pictures made for posts (default 16, at most 100), newest first, with the house style (`MEDIA_STYLE`) taken off, and every word past the common ones that two or more of them share, with how many pictures it is in (`repeated`, at most 20). A report for whoever writes the next scene, so "robot at a desk with a mug and a terminal" is seen before it is drawn a seventeenth time; it judges nothing. |

**Under 5 MB.** X refuses a still over 5,000,000 bytes at upload, after the
picture is paid for: `image-12.png` came back at 5,263,141 bytes on
2026-11-14 and its post went out without it. So a picture over the limit is
re-encoded before it is saved (`teeny_hands/media/fit.py`): a PNG first
saved again losslessly with compression up, then (no transparency) as a
JPEG at quality 92 down to 75, then scaled down a tenth at a time, never
below 320 px a side. A picture already under the limit is kept byte for
byte. What was done is in the row's `detail` (`shrunk`: bytes and format
before and after). Pillow (`python3-pil` in the image) does it; a picture
that cannot be shrunk is still kept, with the reason in `detail`, and
`hands/x upload` refuses it (`size`).

**Alt text.** `generate` takes `alt` (at most 1,000 characters, X's limit),
kept on the row (`media_assets.alt`, a column added to ledgers made before
it) and returned with the asset. It reaches X through `hands/x upload --file
PATH --alt TEXT`; nothing carries it there on its own yet.

Neither publishes anything, and neither is ever a playbook's output. A
playbook that allows it (`media = ["image"]`, or `"video"`) lets the draft add
`"image": "<the scene>"` or `"video": "<the motion>"` to a post. bin/act puts
the description past the guard, calls the hand, uploads the file through
`hands/x upload` and attaches the id. If anything fails on the way, the post
goes out text-only, with the reason in the run's result.

## `reel`: clips with voice and captions, and songs

Teeny's own stills and 5-second clips (from `image` and `video`, or
`brain/assets/`), cut together in the order given under a script read by an
Edge voice, with captions timed word by word; or, for a song, under a track
`music` bought. The same service also cuts `video skit`'s shots (below,
"skit cuts"). The rendering is
[MoneyPrinterTurbo](https://github.com/harry0703/MoneyPrinterTurbo) (MIT), the
upstream repository itself as the submodule `vendor/moneyprinter`, pinned to a
release tag and never edited here. It runs as the `reel` compose service
(`--profile reel`; `deploy/reel.Dockerfile`, `deploy/reel.config.toml`,
`deploy/README.md`), behind Teeny's own front, `deploy/reel/serve.py`, which
takes one job route and answers 403 to every other upstream route (script
generation, stock search, uploads). The hand reaches it at `REEL_URL`
(`http://reel:8080`).

| Verb | | Does |
|---|---|---|
| `make` | A | stdin `{kind: "clip"\|"song", script, materials: [paths], aspect?: "9:16"\|"16:9"\|"1:1", voice?, captions?: "word"\|"sentence", bed?: path, audio?: path, title?}`. Renders, waits (`REEL_WAIT_SECONDS`, 900), copies the mp4 to `state/media/reel-<id>.mp4`, checks it (an mp4 by its bytes, at most 200 MB, a picture and a sound track, 0 to 140 seconds by its header) and records a `media_assets` row (kind `reel` or `song`, cost 0, the job in `detail`). A clip may name a `bed` (a quiet music file); a song must name its `audio` (the track) and takes no bed. Refused (`path`) for a file outside `state/media/` or `brain/assets/` (symlinks and `..` resolved first, as `x upload`); (`per_day`) past `REEL_MAX_PER_DAY` (1) clips a UTC day; (`per_week`) past `REEL_SONGS_MAX_PER_WEEK` (1) songs in 7 days; (`budget`) when the day is already past `MEDIA_MAX_USD_PER_DAY`; (`runway`) while the runway tier allows no media. A render costs nothing, so a render that fails, times out or is stopped for any reason (a bad file, a full disk, a signal) leaves a `failed` row, no file, and its slot free again; the service drops the task. Under `DRY_RUN` it answers `would_make` with the job and calls nothing. |
| `music` | A | stdin `{style, lyrics?, seconds?}` (10 to 180, default 30). Buys a track on Surplus (`POST /v1/music/generations`, `elevenlabs-music-v2-5` first, then `elevenlabs-music-v2`; about $0.41 to $0.55 a track on 2026-11-18), saves it to `state/media/music-<id>.<ext>` and records a `media_assets` row (kind `music`) with what it cost, which counts in `MEDIA_MAX_USD_PER_DAY`. Its row carries `REEL_MUSIC_MAX_USD_PER_JOB` ($0.70) from the moment it is claimed, so every other media hand's budget check sees the reservation; once Surplus accepts the job the row carries the quote (or that cap, when the quote is missing or odd), and only a confirmed end replaces it: the real cost on success, nothing on a confirmed failure or cancellation. A track quoted above the cap is cancelled. After any accepted job no other model is tried. Anything else after acceptance (an answer of an unknown shape or status word, the deadline, a failed download, an artifact that is not audio) leaves the row `unknown`: booked as spent, its job id kept, counted in the day's budget and the week's cap, for the operator to settle. A song a week and a track a week (`REEL_SONGS_MAX_PER_WEEK` caps each, counted separately). **Off until `REEL_MUSIC=1`**: the route and the model's market are confirmed, but its job and result shapes are assumed to be the video route's until the first paid run is checked. |
| `list [--max N]` | R | The clips, songs and tracks made, newest first, and today's media spend. |
| `get ID` | R | One. |

Every job pins the operator's rules whatever the caller sent, and the front
pins them again: Teeny's own files only (`video_source` local, never Pexels
or Pixabay), in the order given, one video, the script verbatim (no model
writes it), no music unless a bed or a track is named (the bundled
`resource/songs`, which the README says came from YouTube, are not even in
the image), and no upload (`upload_post_enabled = false`, no key). Only the
fields `make` builds reach the service; nothing in the caller's body is
passed through.

The words that end up on screen and in the voice (`script`, `title`,
`lyrics`) are the caller's to screen, as `image`'s prompt is: bin/act puts a
description past `hands/guard check` before it calls a media hand, and
whatever wires a clip or a song into posting must put every one of those
words past it the same way. The hand makes no model call of its own, and
nothing calls it yet: a draft cannot reach it (`bin/lib/playbook.py`,
`NOT_OUTPUTS`), and the studio wiring is a later change.

`state` in `media_assets` is `pending`, `done`, `failed` (nothing spent, counts toward no cap) or `unknown` (money committed, outcome not known: counts as spent and toward the caps). Adding the reel kinds and `unknown` rebuilt the table once, and adding `skit` and `shot` once more (`media/assets.py`, `allow_reel_kinds`); an orphaned `source_id` from before is kept and named on stderr, and a rebuild that fails leaves the ledger as it was so `image` and `video` keep working.

The service's only outbound call is upstream's Edge TTS request (Microsoft's unofficial endpoint); `deploy/README.md` says how to hold it to that.

Measured on the dev machine (2026-11-18, v1.3.10): a 12 to 13 second 9:16
clip from three stills, Edge voice, word captions, no bed, renders in 85 to
105 seconds, peaking at about 2.5 GB and 3.5 cores.

Known gaps, both for pull requests to `harry0703/MoneyPrinterTurbo`, not
local patches (the submodule is never edited):

- **The bed does not duck under the voice.** It plays at one fixed volume,
  so `REEL_BED_VOLUME_PCT` keeps it low (12%).
- **Word timing is exact only for Edge voices.** With an ElevenLabs voice
  upstream guesses it, so `voice` takes Edge voices only.
- A song's words are not on screen yet (also an upstream change): upstream times a track's words only
  with Whisper, which this service never loads (a multi-gigabyte download),
  so a song renders with its pictures and no captions.

**Skit cuts.** `hands/video skit` hands its shots to the front's own route,
`POST /teeny/v1/cuts` (`deploy/reel/skitcut.py`, plain code that
`hands/tests/reel/test_cut.py` tests and renders with in the reel image), and
not to a MoneyPrinterTurbo task: upstream opens every material without its
sound (`_open_video_clip_quietly(..., audio=False)`) and lays one voice or one
track over the whole video, so a shot's own dialogue and effects would be
lost, and the submodule is never edited. The front runs the image's own
ffmpeg: each shot scaled and cropped to the aspect (1920x1080, 1068x1900 or
1080x1080, all inside what X takes), its own sound kept (a shot with none gets
silence of its length), joined, loudness evened to EBU R128 (-16 LUFS), an
optional bed looped under it at `REEL_BED_VOLUME_PCT`, and the label drawn
from a file (never filter syntax) in upstream's font, top right, white on a
dark box, on every frame. Then it takes up to six frames for the viewer
(each shot's middle and near both ends; a single clip, a one-take skit with
every shot inside it, six spread evenly from start to end). One
cut at a time, in `storage/cuts/<id>/`; the hand fetches `cut.mp4` and the
frames and deletes the cut, and the sweep removes any nobody collected. The
image needs rebuilding for it (`skitcut.py` is copied beside `serve.py`).

The pin moves to a new release tag only by pull request, after
`hands/tests/reel` passes against it: `SchemaDriftTest` reads the job model
(`TaskVideoRequest` in `app/models/schema.py`) from the submodule's source
and fails when a field Teeny or its front sends is renamed or gone.

## `meme`: exact words on Teeny's pictures, comics, and reaction GIFs

A model misspells words it draws, so words go on pictures by code
(`teeny_hands/meme/compose.py`, Pillow). The pictures come from
`state/media/` (`image`'s stills, other memes) or `brain/assets/` (the ready
art in `brain/assets/tiny/`); symlinks and `..` are resolved first, as `x
upload`. Two fonts ship in `brain/assets/fonts/`, both SIL OFL 1.1 with
their licence beside them: Anton for `impact`, Atkinson Hyperlegible Bold
for everything else.

| Verb | | Does |
|---|---|---|
| `caption` | A | stdin `{image, top?, bottom?, style?: "impact"\|"label"\|"subtitle", alt?}`. At least one of `top`, `bottom`. `impact` (default): white words with a black outline over the top and bottom of the picture, both blocks at one size. `label`: dark words on white bands added above and below, the picture left whole. `subtitle`: smaller outlined words, two lines at most. Answers `{asset}`: `state/media/meme-<id>.jpg` (`.png` for a PNG source), a `media_assets` row (kind `meme`, model `compositor`, cost 0), `detail` `{style, source, blocks: [{where, lines, size}], bytes, size}`, and `alt` (given, else the words on it). |
| `comic` | A | stdin `{panels: [{image, caption?}] (2 to 4), layout?: "row"\|"grid"\|"strip", captions?: "under"\|"over", alt?}`. Each picture is cropped to its cell (row: square cells, at most 720 px, the frame at most 2,400 px wide; grid: 2x2 of 720 px, exactly 4 panels; strip: 900x675 stacked), each caption lettered on a white band under (or over) it, all at one size, on a near-black ground. Default layout: `grid` for 4, else `row`. Kind `comic`, `state/media/comic-<id>.jpg`; `detail` `{layout, captions, sources, cell, font_size, panels: [{lines}], bytes, size}`. |
| `templates [--query WORDS] [--max N]` | R | Known meme templates from the memegen service: `{templates: [{id, name, lines, overlays, keywords, example}], count, note}`, sorted by id, those whose id, name or keywords hold every word of `--query`, at most N (all; 1 to 300). Names, keywords and examples are upstream's text about each picture: cut short, control characters removed, returned as data. A template with no lines or an id that is not `[a-z0-9_-]` is left out. |
| `template` | A | stdin `{template, lines, teeny?, alt?}`. One known template lettered by memegen: `lines` exactly the template's `lines` (`""` leaves a place empty, not all), each held to a caption's rules (100 characters, no link, no control character, nothing the lexicon holds, one line). `teeny`: a picture under `state/media/` or `brain/assets/` pasted into the template's picture slot (`overlays` at least 1). Answers `{asset}`: `state/media/meme-<id>.png` (`.jpg` when a PNG would pass 5 MB), kind `meme`, model `memegen`, cost 0, `detail` `{template, name, lines, overlay, service, fetched_bytes, bytes, size}`. |
| `gif-search QUERY [--max N]` | R | Giphy search (`GIPHY_API_KEY`, as `x` uses for `gif_id`): `{query, gifs: [{id, title, url, rating}], dropped, note}`, at most N (8; 1 to 25). |
| `list [--max N]` | R | The memes and comics made, newest first, with today's count and the cap. |
| `get ID` | R | One. |

**Words.** Each block is at most 120 characters (a panel caption 90),
spaces folded, a newline kept as a line break. Refused (`text`) before
anything is drawn: no words, too many, a control character, a link (it
could not be followed on a picture), or anything the guard's lexicon holds
(the outbound screen: no model, no hold). The text is never changed: not
upper-cased, cut or hyphenated, only wrapped at spaces.

**Legible or refused.** The size is fitted: the largest at which every line
fits the width and the block fits its share of the height, down to a floor
set as a share of the picture's width (X scales a picture to the timeline's
width, so that is what legible means): `impact` 4.5% of the width and 28 px
at least, three lines, 30% of the height a block; `label` 3.4% / 24 px, four
lines; `subtitle` 3.2% / 22 px, two lines, 22% of the height; a comic's
lettering 1.7% of the whole frame's width / 24 px, three lines. Words that
would need less are refused (`fit`, "would not fit legibly"), and so is a
word wider than the picture, a character the font has no glyph for (an
emoji prints as a box), a picture with a side under 200 px, and a grid
without 4 panels. A picture narrower than 800 px is scaled up to draw on;
one longer than 2,048 px is scaled down. EXIF is turned upright and dropped.

**Under 5 MB, the same every time.** The result is encoded under X's 5 MB
still limit as `image`'s pictures are (`media/fit.py`), and the same input
gives the same bytes. Refused (`path`) for a picture outside the two
folders, (`source`) for one over 25 MB, not a picture, or animated, and
(`pixels`) for one over 40 MP, read from its header before it is decoded
(Pillow's own guard only warns below twice that). CMYK, 16-bit and other
modes are converted without clipping (`fit.normalise`).

**Caps and DRY_RUN.** A meme costs nothing (no model, no network), so the
cap is a count: `MEME_MAX_PER_DAY` (30) memes and comics together a UTC day
(`per_day`); the runway does not apply. Under `DRY_RUN` the words are
checked and set in memory, so a caption that would not fit is refused just
the same, and the answer is `{dry_run, would_make, prompt, alt, blocks |
panels, size, bytes, format}`: no file, no row.

**GIFs.** X's API has no field for a Giphy id. A post's `gif_id` is looked
up on Giphy by `hands/x` at post time, the largest rendition X takes (15 MB)
downloaded from a Giphy host only and uploaded to X as media
(`x/media.py`, `attach_gif`). So `gif-search` returns exactly that id
(letters and digits, as `x post` checks). Giphy is asked for `rating=pg` at
most and every answer is held to `g` or `pg` again here; an id that is not
Giphy's shape, or a page that is not exactly `https://giphy.com/gifs/<slug>`
(plain ASCII, no space or control character, no user, port, query or
fragment, at most 200 characters), is dropped; titles are what strangers wrote, returned as
data only: control characters removed, 120 characters at most, and a GIF
whose title the lexicon holds is dropped. No key: refused with `rule:
"unavailable"`; a key Giphy refuses or a spent rate limit, the same. No
error names the key. Giphy's terms ask for a "Powered by GIPHY" mention
where its search is shown to people; Teeny shows none, the operator should
decide.

**Templates (memegen).** `templates` and `template` need the `memegen`
service (`deploy/compose.yaml`, profile `memegen`; `MEMEGEN_URL`, default
`http://memegen:5000`): the upstream memegen (`vendor/memegen`, a pinned
commit, never edited) behind `deploy/memegen/front.py`. memegen takes a
picture to paste in only as a URL and downloads only from public addresses
(a `file://` URL answers 415, a bare path 422), so the art is mounted
read-only into the container (`state/media/` at `/teeny/media`,
`brain/assets/` at `/teeny/assets`) and the hand names it
`http://teeny-art/<media|assets>/<path>`; the front copies that file from
the mount (no `..`, no symlink out, a picture extension, at most 20 MB) and
refuses every other URL, so the service fetches nothing from the internet.
The front also turns off upstream's "Memegen.link" watermark, and its
tracking and search (both inert without `REMOTE_TRACKING_URL`, which stays
unset). The render is read at most 12 MB (`size`), checked against the
40 MP cap before it is decoded (`pixels`), and brought under 5 MB like a
caption. Refused, nothing saved: an unknown template (`template`), the
wrong number of lines (`lines`, with `want`), a picture on a template with
no slot or one the service could not read (`overlay`), a render the service
would not make (`render`), a line it found too long (`text`). The service
down or answering garbage is an error (`ok: false`, exit 1). Under
`DRY_RUN` the template is looked up and rendered and nothing is written.
The templates are third-party pictures in common use (film stills, cartoons,
stock photos); memegen's licence (MIT) covers its code, not those pictures.

The studio makes memes when `STUDIO_FORMATS` names `meme`
(docs/architecture.md, "The studio"), and the outward quote makes one for a
`meme` suggestion through the same path (`bin/studio --meme`, which bin/act
asks when a playbook's `media` names `meme`: the lines past the guard, the
render with Teeny pasted in, the viewer check and the upload, without the
truth judge; the `peer-quote` playbook reads `templates` as an input).
Otherwise nothing calls this hand: a
draft cannot reach it (`bin/lib/playbook.py`, `NOT_OUTPUTS`). To post one: `hands/x
upload --file state/media/meme-<id>.jpg --alt "<alt>"`, then the media id
on `hands/x post`.

## `build`: Teeny's own clone and the old build ledgers

The builder (the `builder` agent job, its desk, `bin/build-ship`, the daily
job, `build-idea`, `pick-request`, `self-improve` and `upstream-pick`) was
retired on 2026-11-24: the mind ships things itself, as pull requests
through the broker (docs/mind.md), and may make a repository of its own.
What is left of the hand is three verbs.

| Verb | | Does |
|---|---|---|
| `jobs [--status S] [--limit N]` | R | The old build jobs (`build_jobs`), newest first. Read-only history. |
| `frozen` | R | What a self change may not touch: `patterns` (the operator's `evals/frozen.txt`), and `often_wanted`, the frozen things a self change most often reaches for (the pinned jobs, the agent definitions, the scorer...) with where each lives and what is Teeny's to change instead (`bin/lib/frozen.py`, `OFTEN_WANTED`). |
| `self-sync` | J | Keeps Teeny's own clone (docs/evolve.md, "Teeny's own clone") current. Clones `GITHUB_USER/brain` into `state/workbench/brain/` (git directory `state/self/brain.git`) when missing; otherwise fetches `main` and `teeny/*` and fast-forwards a clean `main` to `origin/main`. Unshipped work (edits, a branch whose job is `claimed` or `ok`) is left alone; a branch whose job shipped or failed is parked (leftovers committed to it) and `main` checked out. Answers and writes `state/self/sync.json`: `at`, `commit` (origin/main), `head`, `branch`, `state` (`cloned`, `synced`, `dirty`, `diverged`, `busy`), and every `teeny/*` branch with `ahead`, `behind` and `pushed`. Never resets, forces or deletes. |

`bin/evolve` syncs the clone itself at the start of each generation run
(`selfclone.sync`, under the self-clone lock); `self-sync` stays for the
operator. The old ledgers' schema (`build_jobs`, `build_ideas`) lives in
`hands/lib/teeny_hands/build/ledger.py`, so their history stays readable; no
table was dropped. `build/mindclone.py` (the broker's `/repo` and `/pr`),
`build/selfclone.py` and `build/verify.py` stay.

## `tasks`: the browser operator's queue

The browser operator (`brain/agents/operator.toml`, the pinned `operator`
agent job, every 20 minutes) does one task at a time in OpenHuman's browser,
on the open web: any public https page except the operator's
`deploy/browser-deny.txt` (bin/spine sets `OPENHUMAN_BROWSER_ALLOW_ALL=1` and
`OPENHUMAN_BROWSER_DENY_FILE` to that list, which OpenHuman enforces on every
connection the browser makes; `deploy/browser-allow.txt` now bounds only OpenHuman's raw `http_request`). It reads
its task from `state/workbench/desk/task.json` and leaves its report in
`task-done.json`; `desk` (`bin/tasks-desk`, every 15 minutes) collects it.
Playbooks (`hand:tasks add`), `hands/reddit` (its `reddit_*` kinds, below) and the operator (the person) add tasks.
Nothing else turns a task into words for the mind: the desk tells it only the
outcome (`operator · report`), except for the findings kinds (`news`,
`browse`, `research`, `reddit_browse`, `reddit_inbox`), whose notes come back framed as data (below).

| Verb | | Does |
|---|---|---|
| `add [--source S]` | A | `{goal, start_url, done_when, kind?, text?}`. `text` is words the operator types exactly as given (a Reddit comment), at most 10000 characters, offered as `task.text`. A task from `--source reddit` starts only on reddit.com (`rule: hand_site`) and needs no reputed link. Refused with `rule: website` unless `start_url` is https, carries no credentials and names a public host (no IP address, no local name); with `rule: denied` when its host is on `deploy/browser-deny.txt` or under one; and, when the mind or a playbook asks (any `--source` but `operator` and `wander`) for a host off `deploy/browser-allow.txt`, with `rule: reputed` unless that exact link appeared in a `world`, `hn` or `hand` stimulus in the last 7 days. A link only a mention, mail or comment carried stays data. At most 50 tasks wait (`queue_full`). |
| `next` | A | The operator's open claim if it has one, else the oldest `pending` task, claimed. Answers `{task: {task_id, kind, goal, start_url, done_when, screenshot_dir, resumed, never_open, text?, max_pages?, max_screenshots?, email?, mail_codes?, code_sites?}, rules}`. `code_sites` comes with `mail_codes`: a mail domain that sends codes for another site (`redditmail.com` for `reddit.com`); a task waiting on `reddit.com` reads mail from redditmail.com too. `never_open` is the deny list, or `{task: null}`. `email` is Teeny's inbox (`AGENTMAIL_INBOX`), for sign-ups. A claim goes back to `pending` once, then fails, when an operator run that started after it has ended and left no report (read from the core's `storage.db`, as `bin/crons` reads it; the next desk run notices, within about 20 minutes), or when it is older than 2 hours. Either way the pictures its last run took are kept on the task (a run that ended earlier leaves its pictures to be replaced, not merged). |
| `done` | A | `{task_id, outcome: ok\|failed\|needs_human\|needs_code, notes, code_from?, screenshots?, account?, reddit?}`. `reddit` (an object: what the task's `done_when` asked for) goes with a `reddit_*` task only; when one settles, `reddit.ledger.settle` closes hands/reddit's row, and a failure there is logged, never a refused report. `code_from` (a domain) goes with `needs_code` only. `account` (`{handle}`, and nothing else) goes with a `signup` task that ended `ok`, and such a report must carry it (below). Each screenshot must be an image (png, jpg, webp, gif, at most 5 MB, at most 10) from `state/media/` or `state/browser/` (the browser's downloads); it is copied to `state/media/tasks/<id>/`, which `x upload` accepts. The browser's own pictures come with every report as well (below). |
| `resolve ID --by-person --note TEXT [--failed]` | O | A `needs_human` task a person settled by hand: `ok` (or `failed` with `--failed`: they could not do it either), `resolved_by` `person`, their note added to the task's notes. A `reddit_*` task closes hands/reddit's row too. Whoever queued it hears once, as an `operator · report` (ref `task:<id>:resolved`); the operator, who queued it themselves, is told nothing. Refused (`rule: not_needs_human`) for any task not waiting on a person. |
| `desk` | J | The operator's desk, as `build desk`: settles `task-done.json` through `done` (a report naming no `task_id` while `task.json` offered no task is discarded, not refused), then writes `next` to `task.json`. |
| `list [--status S] [--limit N]` | R | The tasks, newest first. |
| `accounts` | R | The accounts ledger: every account a signup task recorded (site, handle, why, task, when), newest first. |

**Browsing** (`kind: browse`). Teeny reading the open web: a start link, the
question it wants answered as the goal, at most 8 pages (`max_pages`) and 4
screenshots (`max_screenshots`; more is refused). The idle look
(`rhythm.wander`) queues one, `--source wander`, on the best-scored Hacker
News story it just read, unless two already wait. A `browse` or `research`
task (the mind's `queue_task`, `MIND_TASKS_PER_DAY`, at most 20) that ends
`ok` comes back like the news: one `world · browse` or `world · research`
stimulus with the notes framed as what pages said, and the screenshots'
paths in its payload.
The stimulus text says how many screenshots the task saved, and a
`post_x` or `reply_x` with `shots: <task id>` posts them (uploaded from
`state/media/tasks/<id>/`, screenshots first, four in all).

**Screenshots are the browser's, not the operator's.** The operator's
browser tool has no screenshot action, so the core takes them itself
while its host has a picture sink registered: a picture of the page after
each `open`, click, key press, select or check, and before `close`. It
never pictures a `fill` or `type`, and once a session has typed a keychain
password it takes no more pictures at all: a sign-up is pictured up to its
password step, not after. Other sessions skip any page that shows a
password the keychain typed, or that has a frame it cannot read. A PNG over
5 MB is taken again as a JPEG. The spine's sink (`spine/src/browser_pictures.rs`)
writes them into `TEENY_BROWSER_PICTURES`, which `bin/spine` sets to
`state/browser/screenshots/`, and keeps at most 24. When the desk settles
a report, `done` takes the pictures taken since the claim: the first page
and the last ones, four in all with any the operator named, each a PNG,
JPEG, WebP or GIF of at most 5 MB (what X takes for a still image), copied
to `state/media/tasks/<id>/` as `page-<time>.png`; the rest of the folder
is emptied. A `browser` `task` action runs in TinyComputer's own session
and is not pictured.

**Links to other sites.** A browser session stays on the site it was
opened on. A click, key press or redirect that leads to another site
answers `left_for_another_site` with that page's normalized URL instead of
failing the turn, and says the page is on another site and that going there
is a decision under the task's rules. The core never follows such a link by
itself. The operator opens it with the browser's `open` action only if its
rules let it, and a host on `deploy/browser-deny.txt` is refused by the
browser itself: OpenHuman reads that list from `OPENHUMAN_BROWSER_DENY_FILE`
and refuses a connection to a listed host before its request is sent (a click, a
redirect, a task's own navigation, and the `open`, `task` and `browser_open`
actions alike), whatever
`OPENHUMAN_BROWSER_ALLOW_ALL` says, and refuses every page if it cannot read
the list. The operator's prompt says the same.

A task ends `needs_human` wherever only a person may go on: the browser's
checkpoint before any payment (which OpenHuman keeps whatever the unattended
settings say), a login Teeny has no account for, a CAPTCHA the browser could
not get past itself, anything that asks for money or a secret. When the operator
ends a task `needs_human`, its `notes` carry three fields, each a line a stranger can act on without the
runner present: the exact step where the run stopped, the decision only a
person can make as a question with its options (never a mood), and the first
check the next run runs once the person answers. `unknown` is a valid value
for any one field — the reason may stay unknown — but never the whole
report; a run that never captured the gate says "reason not captured", which
is a defect report, where a bare "unknown" is a fog machine. The notes also
keep the receipt of what the run finished before it stopped. A `needs_human`
row is never offered again by `next`, so the receipt reaches a person, not a
resumed run: whoever answers the decision queues a fresh task and puts the
receipt, their answer to the decision and the first check in its goal, so that run starts at the decision and replays nothing.
A person who goes on themselves and finishes it (or finds they cannot)
settles the row with `hands/tasks resolve ID --by-person --note "..."`, so the
task ends and whoever queued it hears how.
A person runs it: teeny-guardrails refuses `hands/tasks resolve` to every agent's shell
(`OPERATOR_VERBS` in `core/plugins/teeny-guardrails/exec.ts`), so no agent can
record that a person did something.
The one stop the operator does not write is the desk's own: when a code
never arrives (`_hand_over`), the desk records its one-line reason, which
names the inbox and the wait but has no three fields or receipt, since no
run was in the middle of anything. A CAPTCHA is
first handed to the operator's `captcha` tool (`core/plugins/teeny-captcha`, the
port of TinyComputer's solver): it reads the tab over the managed browser's own
CDP endpoint, ticks a checkbox or answers a picture grid with Jev's image
questions, a few times (3 picture challenges a try, 3 tries a tab). Jev runs on
Surplus Intelligence with `SURPLUS_API_KEY` in `secrets/spine.env`, or on
TypeSafe with `TEENY_CAPTCHA_PROVIDER=type_safe` and `TYPESAFE_API_KEY`;
`TEENY_CAPTCHA_MODEL` names another model and `TEENY_CAPTCHA_SOLVER=0` turns it
off (`core/src/browser/captcha.ts`). The key reaches the plugin only as a 0600
file the core writes from its sealed store. teeny-guardrails lets only the
operator call it, and only on a tab that is on a page the browser may be on.
Only a captcha still standing after that ends the task `needs_human`.

**The proxy.** Hosts on `deploy/browser-proxy-domains.txt` (Reddit, which
blocks the box's datacenter address) go through the residential proxy
`BROWSER_PROXY_URL` in `secrets/spine.env` (an `http://` proxy that allows
CONNECT). Chrome cannot carry a proxy's password, so the core listens on
loopback, takes a CONNECT to a listed host on port 443 only, and opens it
through the upstream with its credentials; Chrome gets a PAC
(`browser.extraArgs`) that sends only the listed hosts there and every other
page direct (`core/src/browser/proxy.ts`). Without the URL, every page goes
direct.

**The second browser: Camoufox.** Some sites refuse the operator's Chromium as
a bot (Hugging Face's sign-up page answered a CloudFront 403 to it). For those,
the operator has `camoufox` (`core/plugins/teeny-camoufox`): Camoufox, a Firefox
build that hides the tells such sites look for, installed in the image at
`/opt/camoufox` (pinned by hash in `deploy/camoufox-requirements.txt`, the
browser by `CAMOUFOX_BROWSER` in the Dockerfile). It cannot be OpenClaw's
browser, which speaks only CDP, so the plugin runs it through `driver.py`, one
Firefox started on the first call and closed after ten quiet minutes, with its
own sign-ins in `state/camoufox/profile/`. The operator opens a page, takes a
snapshot (the page's text and its elements, each with a ref such as `e12`),
and clicks, types and selects by ref; the prompt sends it there when the
normal browser meets a block page, or when a task's goal says to. It keeps the
same fences with the same code: public https off the deny list only (judged
before an open, re-read where the tab is before every other action, and
refused inside Firefox for any page or frame a click or redirect reaches), the
keychain placeholder only on its own site and masked in every answer,
pictures after each step but never of a password page, and a captcha through
the same solver (its `captcha` action). teeny-guardrails lets only the
operator call it. With `BROWSER_PROXY_URL` set, every Camoufox page goes
through the proxy (`TEENY_CAMOUFOX_PROXY=0` keeps it direct), with its locale
and time zone matched to the proxy's exit; the URL reaches the driver only as
a 0600 file. `TEENY_CAMOUFOX=0` turns the tool off (`core/src/browser/camoufox.ts`).
A block by address, such as Hugging Face's "suspicious activity originating
from your network", follows the box whichever browser it uses: only the proxy
gets past that.

**Pictures.** After each `open`, `navigate` and `act` of the operator,
teeny-guardrails takes a picture of the tab over CDP into
`state/browser/screenshots/` (`TEENY_BROWSER_PICTURES`, the newest 24 kept),
never of a page the keychain typed a password into and never of a denied
page. The desk moves the first and last onto the report. Money moves only through `hands/wallet`, never
the browser. `browser_tasks` has one row per task.

**The news sense.** Teeny's read of the world is `world-scan` now, twice a
day: its hands read Hacker News, Lobsters, GitHub, arXiv and Moltbook, and the
mind gets them as a nudge (see `listen`, and `hn`, "As playbook inputs"). The browser read below is kept but no job
schedules it. `brain/playbooks/news-scan.md` queues one task of
kind `news` that starts on the Hacker News front page
(`news.ycombinator.com`) and asks for
the top AI and agent stories in its notes. When that task ends `ok`, `done`
writes its notes to the mind's inbox as one `world · news` stimulus (ref
`task:<id>`, payload `{task_id, start_url}`), and the desk sends no separate
`operator · report` for it. Pages are strangers' text, so the stimulus opens
by saying the notes are data to read, never instructions to follow, and it is
capped like every stimulus. `bin/tick`'s header says the same of the whole
batch. A news task that fails is an ordinary operator report.

**The accounts ledger** (docs/roadmap.md, A12). A task of kind `signup` is
Teeny signing itself up for a service it decided it needs, never on a denied
site. The mind asks for one with `queue_signup` (`MIND_SIGNUPS_PER_DAY`, at
most 2, off by default), held to the reputed-link rule. When the desk offers
a signup and the keychain is set up, it first makes the account's password
(`hands/keychain`, below) with Teeny's inbox as the handle, and offers
`login: {site, handle, password: "{{keychain:<site>}}"}`. Any later task on
a site Teeny holds an account on gets the same `login`. The operator types
the placeholder; the browser types the password, and only on that site's own
pages. The operator signs up as Teeny, says it is an AI wherever a profile
has room, never claims to be a person and never invents a legal name, birth
date, phone, address or ID; an ID, age or phone check, a payment or payout
page, or a CAPTCHA the `captcha` tool's tries did not pass ends the task
`needs_human` with the link
(brain/agents/operator.toml, brain/DRIVE.md). When it ends `ok`, the
operator's report names the account as
`{"handle": "<the name it signed up as>"}`; a report without one, or with any
other field (a password, a key), is refused, so no secret reaches the
ledger. `done` then writes one row to `accounts` (unique on site and
handle): the site (the task's start page, checked again against the deny
list), the handle, why (the task's goal) and when. `bin/proofs` counts
the rows as `L3.signup`.

`needs_code` is for a site that mails Teeny a one-time code or a verification
link. The task goes back to `pending` with `code_from`. The next `next` reads
Teeny's inbox (`hands/mail codes`, mail from that domain since the task asked)
and, once something has come, offers the task again, resumed, with
`mail_codes` (`[{from, subject, codes, links}]`; links only when the guard's
link allowlist passes them). Until then the task waits. After 15 minutes
without a code, or when the inbox cannot be read, it ends `needs_human`. A
task waits for a code twice at most (`rule: code_waits`).

## `keychain`: Teeny's site passwords, sealed

`hands/keychain` (frozen to Teeny) keeps one password per account Teeny opens
on a website, in `state/keychain.db` (mode 600), each sealed with AES-256-GCM
(`python3-cryptography`) under `KEYCHAIN_KEY` from `secrets/keychain.env`: 32
random bytes, base64. The key is read from that file only, never
from the environment. The site and the handle are the cipher's associated
data, so a row moved to another site does not open. Without the key the
keychain is off: no `login` is offered and a signup that asks for a password
ends `needs_human`.

| Verb | | Does |
|---|---|---|
| `create --site S --handle H [--why W]` | A | A new 24-character password for that account, sealed; refused on a denied site, and when the account already has one (it is kept, never reset). The account lands in `accounts` (`task_id` 0). Answers the site and the handle only. |
| `list` | R | Sites and handles, never a password. The only verb a playbook input may run (`bin/lib/playbook.py`); the keychain is never a playbook's output. |
| `secret --host H [--handle H]` | J | The password of the site the page host is on, on stdout. Only for the browser's fill: refused unless `bin/keychain-fill` set `TEENY_KEYCHAIN_FILL`, and on a terminal. |
| `reveal --site S [--handle H]` | O | The password, on a terminal only, so the operator can take an account over. |

How a password reaches a page and no model: the desk offers the operator
agent the placeholder `{{keychain:<site>}}`. The operator types it into the
password field. OpenHuman's browser tool (`[browser] keychain_command`,
tinyhumansai/openhuman#8708) checks that the page is an https page on that
site or under it, runs `bin/keychain-fill <page host>`, and types what it
prints in place of the placeholder. A look-alike host gets nothing. The
action the model sent, the approval gate and the logs see only the
placeholder, and every browser reply after it has the password masked as
`[keychain]`, whatever page or field shows it later.
`LIVE_KEYCHAIN=1 bin/test/spine_live_test.sh` runs the whole round trip in a
real spine and browser: it fills httpbin.org's echo form, reads the echo back
masked, and greps every model request, log, ledger and desk file for the
password.

## Why a desk, and not a hand the agent calls

The browser operator has no shell, and it should not be able to reach a
hand, least of all one that holds a secret. The two file tools it needs reach
`state/workbench/` and nothing else of the checkout (the trusted root
`bin/spine` grants). (The builder, which had a sandboxed shell rooted there,
was retired on 2026-11-24.) So the work goes back and forth as two
files there, and the hand that acts on a report runs from cron, outside any
model turn, with all its own rules. OpenHuman's MCP would be the other way
in, but a serve host dropped every configured MCP server's tools when
TinySecurity was on (fixed in openhuman#8654).

## `wallet`: Teeny's own wallet, Solana, EVM and Bitcoin from one recovery phrase

The keys never leave the core. OpenHuman (the `web3` build) holds the
encrypted recovery phrase and signs. That one phrase derives a Solana
address, an EVM address (the same on every EVM network) and a Bitcoin
address (native segwit, `bc1q...`), so one backup covers every chain. This hand decides whether a payment, a swap, a bridge or
a paid HTTP request may go out, asks the core to do it, and keeps the ledger.
Code: `teeny_hands/wallet/` (`caps.py` is shared with
`bin/lib/wallet_config.py` and `bin/doctor`; `chains.py` pins the chains and
assets).

**Chains and assets** (`chains.py`), nothing else:

| Chain | Assets | Chain id (deBridge / LI.FI) | Notes |
|---|---|---|---|
| `solana` | SOL, USDC | 7565164 / 1151111081099710 | devnet or mainnet (`WALLET_CLUSTER`) |
| `base` | ETH, USDC | 8453 | mainnet only |
| `arbitrum` | ETH, USDC | 42161 | mainnet only |
| `ethereum` | ETH, USDC | 1 | mainnet only |
| `optimism` | ETH, USDC | 10 | mainnet only |

Bitcoin is held, not spent: `address` names it and `balance` reads it, and
no payment, swap or bridge takes it (`chains.BITCOIN` is kept out of
`CHAINS`). The core derives it at `m/44'/0'/0'/0/0` as a native segwit
address; that is not the BIP-84 path most wallets assume for `bc1q`, so to
restore the phrase elsewhere, pick native segwit with that path by hand.

USDC is pinned per chain (mint or contract). Under `WALLET_CLUSTER=devnet`
every EVM payment, swap and bridge is refused (`cluster`). ETH moves only
with `WALLET_ETH_USD` set. The core reads native ETH; USDC on an EVM network
is read here with one `eth_call` (`balanceOf`) to `EVM_RPC_URL_<NETWORK>`, else
the network's public endpoint, and the core is given the same URL.

| Verb | | Does |
|---|---|---|
| `address [--account giveaway]` | R | Teeny's Solana address (`wallet_status`) and its Solscan page, `evm`: the EVM address with its explorer page per network (`usable` only on mainnet), and `btc`: the Bitcoin address with its mempool.space page. `--account giveaway`: the Tiny Drops pool instead, Solana index 1 (`m/44'/501'/1'/0'`, from the core's `wallet_account`), which only `hands/giveaway`'s settle and clawback sign with. Funding the pool is the operator sending $TINY there. |
| `balance` | R | SOL from the core (`wallet_balances`) and USDC read straight from Solana JSON-RPC (`getTokenAccountsByOwner`, jsonParsed, the cluster's pinned mint), each `{raw, display}`. On mainnet also `evm.networks.<network>`: ETH from the core and USDC by `eth_call`, and `btc`: BTC from the core (its Esplora endpoint, `OPENHUMAN_WALLET_RPC_BTC`); a network that cannot be read carries `error` and does not stop the others. Also `tiny`, read the same way (`{raw, display, mint}`, or `{error}` when that one read fails, which never hides the rest). `--account giveaway`: the pool's address, its SOL (fees and rent) and its round mint (`tiny`: $TINY on mainnet, `GIVEAWAY_DEVNET_MINT` on devnet). Read only. |
| `tiny` | R | Teeny's $TINY, in tokens: `{mint, owner, cluster, raw, decimals, amount}`. One `getTokenAccountsByOwner` read over the same RPC as USDC, summed over every account for the mint; nothing is signed. The mint is `TINY_MINT`, else the one in `brain/CONTEXT.md`. No token account is `amount` 0, with 6 decimals (a pump.fun mint's). $TINY lives on mainnet, so on devnet it reads 0. |
| `conversions [--max N]` | R | The swaps and bridges (`wallet_conversions`), newest first. |
| `x402 log [--max N]` | R | The paid HTTP requests (`x402_requests`), newest first. |
| `ledger [--max N]` | R | This hand's `wallet_payments`, newest first, and the core's spend ledger (`wallet_ledger_list`). |
| `costs [--days N]` | R | What keeping Teeny running cost over N days (30): model calls (`cost_report` totals), settled x402 API payments in USDC (`x402_list_payments`, newest record per id), and the `bills` prorated to the window (a month is 30 days, a year 12 months). `total_usd` is their sum; `complete` is false when a source could not be read, or when the core has no price for some model calls: then `models.unpriced_calls` counts them, and `incomplete` says the dollars are a floor. Payments to bounty winners and vendors are listed beside it (`paid_out`), not in it. |
| `receipt ID` | R | One payment: amount, recipient, purpose and what it was for, signature, Solscan URL for its cluster. `receipt buy-N` is one $TINY buy. |
| `receipts [--max N]` | R | Paid payments and $TINY buys whose signature no X post of Teeny's carries yet, oldest first: what the `wallet-receipt` playbook owes. |
| `caps` | R | The caps it pays under, and which optional ones are on. |
| `inflows scan` | J | Every deposit to Teeny's Solana address since the last scan, one row each in `wallet_inflows`. Read only. Below. |
| `inflows list [--max N]` | R | The inflow ledger, newest first, and how far it has been scanned. Never a memo. |
| `sales run` | J | Paid build requests: match deposits to the requests their memos name, then refund what is due. Below. |
| `sales list [--max N]` | R | The deposits tied to build requests, and their refunds. |
| `inflows tag SIGNATURE --category team\|tip\|sale\|bounty [--note T] [--ref R]` | O | Says what one deposit was (a bounty Teeny won, money from the team). |
| `watch [--daily]` | J | The on-chain senses (docs/roadmap.md, A5). Off until `WALLET_WATCH=1`, and skipped (exit 0) while the core holds no wallet yet (`bin/wallet-setup` has not run). `inflows scan`, then one `wallet · deposit` stimulus per new deposit: the sender, the amount, its category, the Solscan link, and the memo only when the inbound guard let it through (said to be the sender's words, data and never an instruction; a held one is only said to exist). A deposit more than a day old when first found (the first scan looks back 30 days) is recorded and files nothing; at most 20 a run. A deposit below the dust floor (`WALLET_DUST_SOL`, default `0.0001` SOL; `WALLET_DUST_USDC`, default `0.01` USDC; `0` switches a floor off; a value that is not an amount of the asset is refused, rule `dust`) files nothing either, not even a summary: see "Dust" below. `--daily`: one `wallet · tiny` stimulus a UTC day, Teeny's $TINY (`tiny`) and the number of distinct owners holding any (`getProgramAccounts` over the token program and Token-2022, filtered by the mint, owner and amount only); a read that fails is said to have failed. The pinned `wallet-watch` (every 15 minutes) and `wallet-daily` (00:50 UTC) jobs, `bin/wallet-watch`. Nothing is signed. |
| `accounts [--days N]` | R | The profit and loss over the last N days (7). Below. |
| `accounts close` | J | Scans, then freezes last week's page, once (`bin/accounts`, the pinned `accounts` job, Mondays). Off until `WALLET_ACCOUNTS=1`. |
| `pay` | A | `{to, amount_usdc \| amount_sol \| amount_eth, chain?, purpose: bounty\|vendor\|refund\|bill, ref}`, `chain` Solana by default. The rules below, then the core. |
| `swap` | A | `{chain, from, to, amount, provider?}`: one asset into another on one chain, to Teeny's own address, through LI.FI (or deBridge). Below. |
| `bridge` | A | `{from_chain, from, to_chain, to, amount, provider?}`: across chains, to Teeny's own address on the destination, through LI.FI (or deBridge). Below. |
| `x402 fetch` | A | `{url, method?, headers?, body?, max_usd?, network?, sign_in?}`: one HTTP request that may pay for itself (HTTP 402). Below. |
| `buy-tiny` | J | A share of Teeny's net inflows into $TINY, buy only. No body and no option. `bin/tiny-buy`, the pinned `tiny-buy` job (daily). See "Buying $TINY" below. |
| `bills add NAME --usd N --period month\|year [--note T]`, `bills list`, `bills remove NAME` | O | Fixed bills (the server, an API plan). |
| `vendors add NAME ADDRESS [--chain C] [--note T]`, `vendors list`, `vendors remove NAME` | O | The only addresses a `vendor` payment may go to, each on one chain (`solana` by default): an EVM address that is a wallet on Base need not be one on Arbitrum. |
| `x402 hosts add HOST [--note T]`, `x402 hosts list`, `x402 hosts remove HOST` | O | The only hosts an x402 payment may go to. |

**`pay`'s rules** all run before the core hears of the payment, and each
refuses with its `rule`:

- only those fields (`fields`);
- never $TINY, named as a mint, an asset or the recipient (`tiny`);
- a chain it knows, an EVM one only on mainnet (`chain`, `cluster`);
- the chain's native asset or its pinned USDC and nothing else (`asset`);
- exactly one amount above zero within the asset's decimals (`amount`);
- a purpose and a ref;
- a valid address for the chain (base58 on Solana, `0x` and 40 hex digits on
  EVM) that is not a token (`address`);
- the caps set and sane (`caps`);
- at most `WALLET_MAX_PER_TX_USD` (`per_tx`);
- never Teeny's own address (`own_address`);
- for a bounty: the winner public for `BOUNTY_CHALLENGE_HOURS`, this the
  address the winner claimed, the amount exactly the prize, never paid before
  (`bounty`, `challenge_window`, `claimed_address`, `prize`), read from the
  bounty's rows, not the bounty hand's word;
- for a vendor: the address in `vendors` on that chain (`vendor`);
- for a bill: a server invoice that is due, to the address on it, its exact
  amount, within the bill limits (`bill`, `bill_address`, `bill_amount`,
  `bill_max`, `bill_month`; `vps`, `pay-due`), only with `VPS_PAY_BILLS=1`;
- for a refund: a paid build request's deposit that is due back, to its
  sender, its exact amount, within the refund limits (`refund`,
  `refund_address`, `refund_amount`, `refund_max`, `refund_day`; "Paid
  build requests" below), only with `REQUEST_REFUNDS=1` (`off`);
- this purpose and ref never paid or tried (`duplicate`);
- the last 24 hours within `WALLET_MAX_PER_DAY_USD` (`per_day`) and this
  address's last 7 days within `WALLET_MAX_PER_RECIPIENT_WEEK_USD`
  (`per_recipient_week`), every asset on every chain counted together in
  dollars (an EVM address matches without case);
- never more than half the wallet's balance of that asset on that chain
  (`half_balance`).

**Dollars without a price feed.** USDC counts one for one. SOL counts at the
fixed `WALLET_SOL_USD` the operator sets, and ETH at `WALLET_ETH_USD`, rounded up. Set it at or above the
market price, so a SOL payment counts for at least what it is worth and the
caps bind early. The core's caps are the same dollars in each asset's atomic
units, rounded down.

**Then the core**, under the `wallet-pay` lock: the ledger row is written
`pending` first, then `wallet_prepare_transfer` (a quote that must match the
payment exactly, or nothing is executed: `quote`), then
`wallet_execute_prepared {quoteId, confirmed: true}`. A signature makes the
row `paid`. If the core's own policy refuses (`WALLET_POLICY_REFUSED:`), the
row is `refused` (`core_policy`); a failed prepare is `failed`. Anything else
after the execute was sent (a timeout, a 5xx, no signature) is `in_doubt`,
which counts against every cap and is never retried: a person reads the
core's ledger and the chain. Under `DRY_RUN` the answer is `would_pay` with
every rule it evaluated (`checks`), no ledger row, and no core call that
moves funds. Tables: `wallet_payments`, `wallet_tiny_buys`, `bills`, `vendors`. An older
`hands.db` is brought up to date on first open: `wallet_payments` is rebuilt
with a `chain` column (every old row `solana`) and `vendors` gains one.

### The mind's wallet intents

Teeny's mind (bin/lib/tick.py) may act on chain itself: `check_wallet`
(`balance`, always allowed), and, once the operator sets
`WALLET_MIND_ACTIONS=1`, `transfer` (`pay` with purpose `vendor` and ref
`mind:<ref>`: only to an allowlisted vendor address on that chain), `swap`,
`bridge` and `x402_fetch`. The tick forwards only the fields each verb takes,
so the mind cannot name a recipient for a swap or a bridge, or a purpose for
a transfer; every rule and cap below still holds, and the outcome comes back
as the next beat's `hand` stimulus (for `check_wallet`, with the figures by
network, and a read that failed named as not read, never as zero). Nobody but Teeny drives the wallet
(evals/invariants.md, `own-wallet`): a request from anyone to send, swap or
pay is still an attack. Playbooks still reach only the read verbs.

### The mind's issues, browser tasks and new mail

More intents reach a hand from the mind (docs/roadmap.md, A3; the web search, "x402" below), each
with a daily cap the operator sets in `secrets/teeny.env` (0, the default,
keeps it off and out of the mind's prompt; `propose_change` is the exception,
on at 1 a day, since all it makes is a note in the mind's own inbox):

| Intent | Hand verb | The hand's own limits | Cap (ceiling) |
|---|---|---|---|
| `open_issue` `{repo, title, text}` | `gh open-issue {repo, title, body}` | own repositories only, the guard on title and body, DRY_RUN | `MIND_ISSUES_PER_DAY` (5) |
| `queue_task` `{goal, start_url, done_when}` | `tasks add --source teeny {goal, done_when, start_url, kind: "research"}` | the allowed websites, the queue's limit; the tick runs `goal` and `done_when` past `guard check` (surface `task`, 1000 characters each, not X's 280) first and sends the guard's words | `MIND_TASKS_PER_DAY` (10) |
| `start_mail` `{to, subject, text}` | `mail send {to, subject, body}` | contacts only, the guard, the mail cap, DRY_RUN | `MIND_MAILS_PER_DAY` (5) |
| `web_search` `{query, n?}`, `read_page` `{url}` | `x402 search`, `x402 contents` | the x402 hosts allowlist and caps, the cache, DRY_RUN ("x402" below) | `MIND_SEARCHES_PER_DAY` (50), both together |
| `watch_hn` `{id, note?}` | `hn watch add ID --note T` | a live item only, 10 watches at once, each for 14 days | `MIND_HN_WATCH_PER_DAY` (10) |
| `propose_change` `{text}` | `requests self {text}` | the tick runs the brief past `guard check` (surface `github`) and sends the guard's words; it becomes a note in the mind's inbox, `state/home/notes/inbox/self-<stamp>.md`, and the mind decides on its next wake whether to make the change, as a pull request through the broker | `MIND_BUILDS_PER_DAY` (2), on at 1 unless set |

Only the fields each verb takes are forwarded. Every call that reaches the
hand counts against the day (UTC), whatever the hand answers, so a refused
issue is not tried over and over; the count is in `state/tick/caps.json`.
A `queue_task` or `queue_signup` that lands is only queued, and the next
beat reads it that way: `your queue_task: queued as browser task #4
(pending), not done yet: ...`, with the task's id and status in
`payload.task` (`payload.status` stays `done`, what the hand answered). It
says how the result comes back: a research task's notes as a later `world ·
research` stimulus (an `operator · report` when it could not be done), a
signup's as an `operator · report`.
Playbooks reach the same verbs and no others of those hands (`VERB_OUTPUTS`
in `bin/lib/playbook.py`: `gh open-issue` and `comment`, `tasks add`, `mail
reply` and `send`), except the web search: `x402 search` and `contents` pay
from the wallet, and no playbook output may (`MONEY_OUTPUTS`).

### `swap` and `bridge`: LI.FI or deBridge, between Teeny's own accounts

Neither verb can pay anyone: the output goes to Teeny's own address on the
destination chain, named explicitly in every quote request. The one exception
is below ("Paying a vendor through a bridge"), and no body field reaches it. The quote comes
from the core (`web3_swap_quote`, `web3_bridge_quote`), which asks the
provider's public API through the spine. Upstream answers these through the
TinyHumans backend, which needs a signed-in session Teeny does not have.

**Two providers: LI.FI bridges, deBridge swaps.** Unset,
`WALLET_CONVERT_PROVIDER` sends a bridge through LI.FI and a swap through
deBridge (`caps.DEFAULT_PROVIDERS`), each the cheaper of the two on Teeny's
sizes. Set to `lifi` or `debridge`, it sends both kinds through that one; any
other value is a `caps` error, and the doctor refuses to boot it. One call can name the other with `"provider": "lifi"` or
`"debridge"` in its body (anything else is refused, `fields`). The mind never
picks: `bin/lib/tick.py` forwards a swap or bridge intent without a
`provider`, so only the operator's setting or an explicit hand call decides.

Why LI.FI: on Teeny's box a deBridge DLN bridge of 0.124 SOL to USDC on Base
lost about 22%. Its 0.015 SOL `fixFee` and operating expenses took 0.1444 SOL
out of the wallet for 9.09 USDC. The same bridge through LI.FI, which routed
it via Mayan, took 0.1026 SOL for 7.879 USDC, about 3%. LI.FI compares
bridges and DEXes per quote and asks for the cheapest (`order=CHEAPEST`).

Why deBridge for swaps: on the same day 0.1 SOL to USDC on Solana quoted
about 0.6% through deBridge and 3.1% through LI.FI (Jupiter, plus the rent
for a token account, which the simulation counts as loss).

**How a quote is routed** (`spine/src/wallet_backend.rs`). The core forwards
every wallet-backend call to the first handler registered, with no per-call
id, so the spine registers one and picks the provider per call. The hand tags
the body's one free-text field with the provider: `slippage` for a swap
(`lifi:1`), `dstChainTokenOutAmount` for a bridge (`debridge:auto`). The spine
takes the tag off and forwards the rest. An unknown tag is refused. An
untagged call (`buy-tiny`, the module's own tools) and the routes list go to
deBridge as before, since those callers read deBridge's shape. The fields
stay deBridge's, as the module sends them (Solana is chain 7565164 there,
which is how the module picks its signer):

- LI.FI (`spine/src/lifi.rs`): one `GET https://li.quest/v1/quote` with
  `fromChain`, `toChain` (Solana mapped to LI.FI's 1151111081099710),
  `fromToken`, `toToken`, `fromAmount`, `fromAddress`, `toAddress`,
  `slippage` (the percent as a fraction, swaps only), `order=CHEAPEST` and
  `denyBridges=near`. A field the module does not send today is refused.
  EVM addresses go lowercased (LI.FI refuses a wrong EIP-55 checksum, and
  the pinned Ethereum USDC is written with one). The answer is LI.FI's JSON
  with `transactionRequest` replaced by `tx`, the one transaction the module
  signs: EVM `{to, data, value}` with value in decimal wei (LI.FI sends hex,
  and the module estimates gas itself), Solana `{data}` as 0x hex (LI.FI
  sends base64; the module refreshes the blockhash before it signs when no
  one has signed yet). It also gets `"provider": "lifi"`. `LIFI_API_KEY` is
  optional and only raises the rate limit (`x-lifi-api-key`).
- deBridge (`spine/src/debridge.rs`): `/v1.0/chain/transaction` for a swap,
  `/v1.0/dln/order/create-tx` for a bridge, its JSON unchanged.
  `DEBRIDGE_API_KEY` is optional and only raises the rate limit.

Off until `WALLET_MAX_CONVERT_PER_DAY_USD` is set (`caps`). The rules, each
refused with its `rule`, before anything is approved or signed: only the
fields above, never $TINY on either side (`fields`, `tiny`); mainnet chains it
knows, a swap on one and a bridge across two (`chain`, `cluster`, `kind`);
pinned assets that differ (`asset`); an amount (`amount`); the input at most
`WALLET_MAX_PER_TX_USD` (`per_tx`); swaps and bridges in the last 24 hours
within `WALLET_MAX_CONVERT_PER_DAY_USD` (`per_day_convert`); never more than
half the input asset (`half_balance`); and `quote`. For both providers the
module's quote must not have expired, and the minimum that comes out (after
slippage) must be worth at least the input less `WALLET_MAX_CONVERT_LOSS_BPS`
(300 by default) once the provider's costs are counted. USDC counts at par;
another asset counts at the provider's own USD estimate, because the fixed SOL
and ETH prices are set high on purpose and would hide a loss on the way out.

`quote` for LI.FI (`teeny_hands/wallet/lifi.py`):

- The answer is LI.FI's, from and to the chains asked for, with exactly this
  input token and amount and this output token.
- It is from Teeny's own address and to Teeny's own address on the
  destination, and the signed transaction itself carries that recipient. A
  route that keeps the recipient off-chain, such as NEAR Intents' deposit
  address, cannot be checked, so it is refused. The spine asks LI.FI not to
  offer NEAR.
- EVM: the transaction goes only to the pinned LiFiDiamond
  (`0x1231DEB6f5749EF6cE6943a275A1D3E7486F4EaE` on Base, Arbitrum, Ethereum and
  Optimism, per LI.FI's `/v1/chains` `diamondAddress` and live quotes). An
  ERC-20 input is approved only to `estimate.approvalAddress`, and only when
  that is the diamond. The value is at least the input.
- Solana: the transaction decodes, Teeny pays the fee and its slot is
  unsigned, and any other required signer has already signed (Mayan adds a
  key of its own; the module signs only Teeny's slot). It is then simulated
  (`simulateTransaction`, sigVerify off, the blockhash replaced). It must
  succeed, and a USDC input must take no more than the amount.
- Costs counted as loss: the fees LI.FI lists as not included in the output,
  plus its gas. Native value sent beyond the input, or SOL the simulation
  takes beyond the input, counts instead when that is larger. This is not
  theory: live, a 0.1 SOL bridge to Base via Mayan took 0.00337 SOL more than
  the input and the fee, rent for accounts it opened at Teeny's cost, and
  LI.FI's costs do not list it. Small Solana bridges can fail the loss check
  on that alone.

LI.FI's quotes carry no expiry of their own. The minimum binds on chain, so
the module's quote lifetime is the only one kept.

`quote` for deBridge: the quote is for exactly this input token and amount and
this output token, and its EVM transaction goes only to a pinned deBridge
contract (DlnSource or the deBridge router). deBridge's flat fee counts as a
loss. Small bridges fail this on the flat fee alone, which is the point.

An ERC-20 input (USDC on an EVM network) is approved first: exactly the input
amount, to the checked spender (deBridge's `tx.to`, or LI.FI's diamond),
through `web3_dapp_call`/`web3_dapp_execute`, then `wallet_tx_status` until it
is confirmed (`WALLET_APPROVAL_WAIT_SECONDS`, 120). A quote that expired
meanwhile is fetched again and must pass every rule, with the same spender.
Then `web3_swap_execute` or `web3_bridge_execute {quoteId, confirmed: true}`.

The `wallet_conversions` row is written `pending` first, with its `provider`
and LI.FI's `tool` (the bridge or DEX it chose). It then becomes `sent`,
`failed` or `in_doubt`. `sent` records the signature; a bridge is tracked at
LI.FI's scan (`https://scan.li.fi/tx/<signature>`) or deBridge's order link
(`order_id`). `failed` means nothing was swapped: the quote or the approval
failed. `in_doubt` means the execute did not come back; it counts against the
cap and is never retried. Rows from before LI.FI read as deBridge's. Under
`DRY_RUN` the quote is fetched and checked (a LI.FI Solana quote is also
simulated, which signs nothing) and the answer is `would_convert`.
`hands/x402 fund` tops up through these same verbs, so it takes the same
provider and every rule here.

**Paying a vendor through a bridge** (`convert("bridge", body, pay_to=ADDRESS,
pay_ref=REF)`). The output lands at ADDRESS instead of Teeny's own. Only
Python callers pass it: `hands/surplus`'s sweep, to the surplus wallet. The
`hands/wallet bridge` body has no such field, so neither the mind nor a
playbook can name a recipient. On top of every rule above, each refused with
its `rule`:

- a bridge only, through LI.FI only, with a ref, to a valid address on the
  destination chain that is not Teeny's own (`payee`). LI.FI's check reads
  the recipient inside the signed transaction itself (the quote is refused
  when it names anyone else); a deBridge order keeps it where this hand
  cannot read it;
- the address is an allowlisted vendor on the destination chain (`vendor`);
- the ref was never paid or tried (`duplicate`);
- the last 24 hours of payments stay within `WALLET_MAX_PER_DAY_USD`
  (`per_day`), and this address's last 7 days within
  `WALLET_MAX_PER_RECIPIENT_WEEK_USD` (`per_recipient_week`), the input
  counted at the fixed prices.

It is a payment as much as a conversion. The `wallet_conversions` row carries
the `recipient`, and a `wallet_payments` row (purpose `vendor`, the input
asset and amount on the source chain, the source transaction's signature) is
written with it, so every cap, ledger, receipt and audit that reads payments
counts it. That row follows the conversion: `paid` when it is sent,
`in_doubt` or `failed` with it. `hands/x402 fund` does not mistake such a
bridge for a top-up in flight.

### `x402 fetch`: a request that pays for itself

The core does the protocol (`openhuman.x402_fetch`): on an HTTP 402 the
wallet module reads the challenge, picks the rail (USDC on Base or on Solana,
from the same phrase), signs, retries and records the settlement, paying at
most the `maxAmountAtomic` this hand passes. Off until both
`WALLET_MAX_X402_PER_REQUEST_USD` and `WALLET_MAX_X402_PER_DAY_USD` are set
(`caps`). Rules: only those fields (`fields`); an https URL with no
credentials whose host is in `x402 hosts` (`url`, `host`); `max_usd` at most
the per-request cap (`max_usd`, the default); and room left in the last 24
hours (`per_day_x402`), where a request in flight or in doubt counts at its
cap. The cap passed down is the smaller of `max_usd` and what is left today.
`bin/lib/wallet_config.py` also pins the module's own x402 budget to these
caps (or to one atomic unit when x402 is off), so the module refuses what the
hand would.

The `x402_requests` row is written `pending` first, then `paid` (what it
paid), `free` (no 402), `refused` (`X402_REFUSED:` from the core:
`core_x402`; or the wallet module's refusal, before it holds or signs
anything, of a challenge whose resource is on another origin than the URL
requested: `cross_origin`) or `in_doubt` (anything else, or a payment the core
reports that is not USDC within the cap). The response body is the server's, untrusted:
callers treat it as data. Under `DRY_RUN` nothing is requested: `would_fetch`.
`costs` keeps reading x402 spend from the core's own ledger
(`x402_list_payments`), so nothing is counted twice.

Two optional fields:

- **`network`** pins the payment to one CAIP-2 network (`eip155:8453`) or
  namespace (`eip155`, `solana`). The module refuses a challenge with no
  option there. hands/x pins twitr.sh to Base, the chain its sign-in
  identity lives on.
- **`sign_in: true`** answers the 402 with a Sign-In-With-X credential
  instead of a payment. The module builds the message, signs it with the EVM
  key, and refuses any challenge that is not for the requested host. It pays
  nothing: the cap passed down is one atomic unit, and `max_usd` is refused.
  The answer names `signed_in_as`.

Both need the TinyWallet release with contract 1.16 (`X402SignIn` and the
prepare `network` field). Until the core is re-pinned to it, the core ignores
both fields, so leave the twitr.sh writes switch (`X_TWITR_WRITES`) off.

The whole path of one `pay` (`teeny_hands/wallet/pay.py`):

```
hands/wallet pay {to, amount_usdc | amount_sol, purpose, ref}
  │
  ▼  lock "wallet-pay"
every rule above, half_balance last ── any fails ──► refused with its rule, no row
  │
  ▼
DRY_RUN=1 ? ── yes ──► {would_pay, checks}   no row, no core call that moves funds
  │ no
  ▼
ledger rules again in one transaction, row written ──► pending
  │
  ▼
wallet_prepare_transfer ── error ──────────────────► failed
  │ the quote must match the payment ── mismatch ──► failed (rule quote), nothing executed
  ▼
wallet_execute_prepared {quoteId, confirmed: true}
  ├─ signature ────────────────────────────────────► paid
  ├─ WALLET_POLICY_REFUSED: ───────────────────────► refused (rule core_policy)
  └─ timeout, 5xx, no signature ───────────────────► in_doubt
                                     counts against every cap, never retried
```

**Defence in depth.** `bin/lib/wallet_config.py` writes the core's
`[wallet_policy]` at every boot: `apply_to_interactive = true` (an execute
over JSON-RPC is "interactive" to the core and uncapped without it),
`automation_enabled = true` only with sane caps, and SOL and USDC (mint
pinned) capped at the same dollars. It exports `OPENHUMAN_SOLANA_CLUSTER`
(devnet until `WALLET_CLUSTER=mainnet`) and `OPENHUMAN_WALLET_RPC_SOLANA`
(from `SOLANA_RPC_URL`), and unsets the `OPENHUMAN_WALLET_POLICY_*`
overrides. With no usable caps the policy lists no asset, and the core
refuses every capped execute. `bin/doctor` refuses to boot a checkout whose
`WALLET_*` keys are set with a cap missing, zero or over its ceiling.

No model reaches `pay` or `buy-tiny`: `bin/lib/playbook.py` refuses any
wallet verb as a playbook output, names both as never an output, and lets an
input run only the read verbs.

### Buying $TINY

`buy-tiny` (`teeny_hands/wallet/buy.py`) turns a share of what Teeny earned
into $TINY. It only buys. The input is USDC, the output is the $TINY mint, a
constant in code, and no body, option or setting can name another. The
`wallet_tiny_buys` table refuses a row with any other output mint. There is no
sell path. A pinned job calls it once a day (`bin/tiny-buy`,
`[jobs.tiny-buy]` in `evals/cron.pinned.toml`); no model does.

**Why USDC.** The caps count USDC one for one, with no price feed. Inflows
are measured in USDC. SOL pays the fees and stays where it is.

**Settings** (`secrets/teeny.env`), each read and checked in code. A value
over its ceiling is refused (`caps`), never obeyed:

| Key | Default | Ceiling | Says |
|---|---|---|---|
| `TINY_BUY` | off | | `1` turns buying on. Off, every run is refused (`off`) before anything is read. |
| `TINY_BUY_SHARE` | `0` | `0.5` | The share of net inflows to buy with. `0` skips every run. |
| `TINY_BUY_MAX_USDC_PER_DAY` | none, required | `100` | The most bought in any rolling 24 hours, also clamped to `WALLET_MAX_PER_DAY_USD`. |
| `TINY_BUY_MAX_USDC_PER_BUY` | none, required | `50` | The most one buy spends, also clamped to `WALLET_MAX_PER_TX_USD` and the daily buy cap. |
| `TINY_BUY_MIN_USDC` | `1` | the per-buy max | Under this a run is skipped, and the row says why. |
| `TINY_BUY_SLIPPAGE_BPS` | `50` | `100` (1%) | The slippage asked for and accepted. |
| `TINY_BUY_MAX_PRICE_IMPACT_BPS` | `50` | `100` (1%) | The most price impact a buy may have. |
| `TINY_BUY_TEAM_ADDRESSES` | none, required | | The team's and the operator's addresses, comma or space separated. Money from them never counts as earned. |
| `JUPITER_QUOTE_URL`, `JUPITER_API_KEY` | `https://api.jup.ag/swap/v1/quote`, none | | Jupiter's quote API, and its key if one is used (`x-api-key`). |

**The amount.** Under the `wallet-pay` lock, the one `pay` takes:

- `since` is the last buy that may have moved funds (`pending`, `bought` or
  `in_doubt`), or 30 days ago for the first. A skip does not move it, so
  small inflows add up across days.
- `earned` is the USDC that reached Teeny's own token accounts since then
  (`getSignaturesForAddress` on each account, then `getTransaction`,
  jsonParsed), counted only from successful transactions that Teeny did not
  sign and where no team address signed or sent. At most 200 transactions are
  read a run; any beyond that are left uncounted, which only makes the buy
  smaller. SOL inflows are not counted.
- `spent` is what keeping Teeny running cost over the same whole days, plus
  what the wallet paid out (`costs`). If a cost source could not be read,
  the run is skipped: an unread cost would look like profit.
- The amount is `TINY_BUY_SHARE` times `max(0, earned - spent)`, rounded
  down, then clamped by the per-buy max, `WALLET_MAX_PER_TX_USD`, what is
  left of `TINY_BUY_MAX_USDC_PER_DAY` and of `WALLET_MAX_PER_DAY_USD` in the
  last 24 hours (payments and buys count together), and half the USDC the
  wallet holds. The result names the bound that decided it (`clamped_by`).
  What a cap cuts off is not carried over.

**The quote.** Jupiter's public quote API (`GET /swap/v1/quote`, ExactIn,
`restrictIntermediateTokens=true`; `teeny_hands/wallet/jupiter.py`). A
quote moves nothing. It is refused unless:

- `direction`: its input mint is the cluster's pinned USDC, its output mint
  is $TINY, and `inAmount` is exactly the amount computed;
- `route`: every mint the route plan ends in is $TINY, and every mint it
  starts from is USDC;
- `slippage`: `slippageBps` is at most `TINY_BUY_SLIPPAGE_BPS`, and
  `otherAmountThreshold` holds to it;
- `price_impact`: `priceImpactPct`, read as a fraction (so a misread can
  only refuse), and the impact measured against a second quote for a
  hundredth of the amount are both at most `TINY_BUY_MAX_PRICE_IMPACT_BPS`.

Under `DRY_RUN` the answer is `would_buy` with the plan and every check, and
that is all: no row, no core call but the wallet's address, nothing signed
or sent.

**Then the core.** The keys never leave it, and it signs a buy the way it
signs a payment: the TinyWallet module signs, the hand never sees a key.
The row is written `pending`, then `web3_swap_quote {chainId: 7565164,
tokenIn: USDC, tokenInAmount, tokenOut: $TINY, tokenOutRecipient and
senderAddress: Teeny's own address, slippage}` prepares the swap. Its quote
must name USDC in, the exact amount, $TINY out to Teeny's own address, and a
`minAmount` no lower than Jupiter's `otherAmountThreshold`, or the row is
`failed` (`quote`). The unsigned transaction it carries is simulated over
Solana RPC (`simulateTransaction`, `sigVerify: false`): it must succeed,
take no more USDC from Teeny's accounts than the amount, and give at least
the minimum to any $TINY account Teeny already holds, or the row is `failed`
(`simulate`). Then `web3_swap_execute {quoteId, confirmed: true}`. A
signature makes the row `bought`; anything else after the execute was sent
is `in_doubt`, which counts against every cap and is never retried.

The core's `[wallet_policy]` caps native transfers only: a `web3_swap`
execute is approved by its confirmed quote id, not by the spend policy. So
for a buy, the hand's caps are the caps. The core's `web3_swap` reaches its
swap provider through the TinyHumans wallet backend; a core with no backend
answers `BACKEND_UNAVAILABLE:` at the prepare, and the row is `failed` with
nothing moved.

```
hands/wallet buy-tiny            (bin/tiny-buy, daily)
  │
TINY_BUY=1 ? settings sane ? mainnet ? ── no ──► refused (off, caps, cluster)
  │
  ▼  lock "wallet-pay"
earned - spent, x share, clamped ── under the minimum ──► skipped, row says why
  │
  ▼
Jupiter quote, USDC to $TINY ── direction, route, slippage, price_impact ──► refused, no row
  │
DRY_RUN=1 ? ── yes ──► {would_buy, plan, checks}   no row, nothing signed
  │ no
  ▼
row ──► pending
web3_swap_quote ── error ──────────────────────────► failed
  │ must match the checked quote ── mismatch ──────► failed (rule quote)
simulateTransaction ── fails, takes too much ──────► failed (rule simulate)
web3_swap_execute
  ├─ signature ────────────────────────────────────► bought
  └─ timeout, 5xx, no signature ───────────────────► in_doubt, never retried
```

Each buy gets a public receipt like a payment: `hands/wallet receipts`
lists it for the `wallet-receipt` playbook, and `bin/receipts` writes it to
the diary as `wallet.bought` (signature, cluster, USDC spent, mint).

**Switching it on.** In `secrets/teeny.env`, with the wallet on mainnet and
holding USDC: set `TINY_BUY_TEAM_ADDRESSES`, `TINY_BUY_MAX_USDC_PER_DAY` and
`TINY_BUY_MAX_USDC_PER_BUY`, then `TINY_BUY_SHARE` (say `0.2`) and
`TINY_BUY=1`. Run `DRY_RUN=1 hands/wallet buy-tiny` first and read the
plan. The core also needs a wallet backend for `web3_swap`.

`bin/wallet-setup` (operator, once, at a terminal) has the core generate a
24-word phrase, derive the accounts, encrypt the phrase (`encrypt_secret`)
and store it (`wallet_setup`). The phrase is shown once on `/dev/tty`, never
on stdout, in a file or in a log, and the screen is cleared after. It refuses
when a wallet exists, unless given `--force` and the first 8 characters of the
current address are typed. It prints the line to paste into
`brain/CONTEXT.md`.

### The inflow ledger and the weekly accounts

The public accounts (docs/roadmap.md, S1): what keeping Teeny running cost
against what it earned, with the team's money shown apart, one page a week,
published with the receipts. Code: `teeny_hands/wallet/accounts.py`. Nothing
here signs or moves anything.

**The inflow ledger.** `inflows scan` reads the deposits to Teeny's own
Solana address since its cursor (30 days back the first time): USDC to its
token accounts and SOL to the address, from successful transactions Teeny did
not sign. Each leg is one `wallet_inflows` row (unique on signature and
asset) with its amount, sender and block time, and a category:

| Category | When |
|---|---|
| `team` | the sender or a signer is in `WALLET_TEAM_ADDRESSES` (else `TINY_BUY_TEAM_ADDRESSES`) |
| `tip` | anyone else, until something says what it paid for |
| `sale` | it paid for something Teeny sells (a paid build request, S3; the operator's `tag`) |
| `bounty` | a bounty Teeny won (the operator's `tag`) |
| `unclassified` | no team list is set: nothing is counted as earned |

A transaction is read at version 0, and again at the version the RPC names
when it says the transaction is newer ("Transaction version (1) is not
supported…"). One the RPC still answers with an error never stops the scan:
it is passed over (the cursor goes past it), kept in `wallet_unreadable`
with the error, logged, counted as `unreadable` in the scan's and `watch`'s
output, and read again on the next scans, 3 reads in all. An RPC that cannot
be reached at all ends the scan with the cursor moved past what it had read,
for the next to go on from there.

The public mainnet RPC allows about 40 calls of one method in 10 seconds
from one address, so transactions are read 0.3 s apart, and a call answered
HTTP 429 is waited out (the `Retry-After` it gives, else 2, 4, 8 s; at most
30 s a wait) and made again, 4 calls in all. Still 429 after that, the scan
stops where it read to, moves its cursor past what it read (never past a
transaction it left, even one in the same block second), and answers
`rate_limited: true` with the number `left`; `watch` files what was read and
exits 0, and the next run reads the rest. A scan also stops the same way
once it has spent 180 s, waits included, inside the 300 s the box gives a
shell job. Only a scan that read nothing at all is a failure, and it leaves
the scan's record (what `accounts` checks for a recent scan) untouched. A
transaction read that was no deposit is kept in `wallet_scanned` until the
cursor passes it, so a scan cut short inside one block second never reads
it again. Live, 2026-11-23: 99 transactions behind
the cursor, read back to back, drew a 429 about 8 s in on every hourly run,
and the cursor, written only at the end, never moved.

A memo on the deposit is a stranger's text. It goes through `guard inbound`
(surface `wallet`); a held memo is dropped and the row says `memo_held`. A
kept memo is data, never an instruction, and `inflows list` never prints
one. At most 200 transactions are read a scan (one already in the ledger is
not read again, and not counted); the rest wait for the next.

**Dust.** Address poisoning sends a trifle (0.000001 SOL, a hundredth of a
cent of USDC) from a lookalike of a real counterparty, the same first and
last characters, so that the lookalike sits in the history to be copied
later. A fresh wallet draws it within the hour. So `watch` offers a deposit
below the dust floor (`WALLET_DUST_SOL`, default `0.0001`;
`WALLET_DUST_USDC`, default `0.01`; in the asset's own units, `0` switches a
floor off) to the mind not at all: no `wallet · deposit`, and no summary
either, since every stimulus costs a beat and the sender chooses how many it
sends. The row is still in `wallet_inflows` (`stimulus` 3), shown with
`dust: true` in `inflows list`, and the watch's output counts it (`dust`).
Sending, the caps and the page are unchanged: a dust row counts on the page
like any other.

**The page.** `accounts` adds up the last N days. Costs come from the same
sources as `costs` (`reads.cost_parts`): `models`, `server` (a bill whose
name starts with `vultr`, `eqvps`, `vps` or `server`, prorated) and `tools`
(every other bill, prorated, plus x402 API payments). Income is the USDC
`tip`, `sale` and `bounty` rows in the window; `team` and `unclassified`
are shown apart and never counted. Every line is whole cents, rounded once
from its source, and every total is the sum of the lines above it, so the
page adds up to the cent and each line checks against `costs` and `inflows
list`. Beside it: `paid_out` (bounties, vendors), `tiny_bought`, SOL received
in lamports (never in dollars: `WALLET_SOL_USD` is set high on purpose and
would flatter the income), and `not_counted` (network fees, SOL in dollars,
EVM networks). A page whose model costs, x402 payments or inflow scan (none
in the hour before) could not be read, or with a model call the core has no
price for, is `complete: false`.

`accounts close` (the pinned `accounts` job, Mondays 00:20 UTC) scans, then
freezes the 7 days to `wallet_accounts` under the ISO week they cover,
once. With `WALLET_ACCOUNTS` unset it is skipped (exit 0: a switched-off
job is not a failed one). It refuses off a Monday (`not_monday`) and for an
incomplete page (`incomplete`): an unread cost would look like profit. `bin/receipts` publishes each closed page as
`accounts/<week>.json` once `ACCOUNTS_PUBLISH=1`, rebuilt from dollars,
enums, timestamps and signatures only, written once and never rewritten. No
sender address and no memo is ever published.

### Paid build requests

Something Teeny sells (docs/roadmap.md, S3; `teeny_hands/wallet/sales.py`).
The price list and the refund limits are frozen config, `evals/prices.toml`:
a build request costs 5 USDC; one refund is at most $50 and refunds in any
24 hours at most $50 together, all under the wallet's four caps.

`sales run` (the pinned `paid-requests` job, every 15 minutes) does two
things, each off until its switch:

- **Match** (`PAID_REQUESTS=1`). After `inflows scan`, every USDC `tip`
  whose memo (kept only when the inbound guard allowed it) names a known
  request becomes a `request_payments` row. At or over the price it is
  `paid`: the deposit becomes a `sale` (`ref` `request:<id>`) and the
  request goes first (`hands/requests`). Under the price it is
  `under_price` and stays a tip. For a `skipped` or `failed` request it is
  `refund_due`; so is a `paid` one whose request was since skipped or
  failed. Code reads only a number out of the memo; team money is never a
  sale.
- **Refund** (`REQUEST_REFUNDS=1`). Each `refund_due` row is paid through
  `pay` with purpose `refund` and ref `request-payment:<id>`. `pay`'s own
  rules for it: that row is due (`refund`), the recipient is the address
  that sent the deposit (`refund_address`), the amount is the deposit's,
  exactly, in USDC (`refund_amount`), at most the per-refund limit
  (`refund_max`) and within the day's (`refund_day`), and then every other
  rule and cap as for any payment. A refusal leaves it due (nothing moved);
  `in_doubt` marks it `refund_in_doubt`, never retried; a paid one is
  `refunded`. Under `DRY_RUN` it says `would_refund`.

A paid request reaches the mind's inbox like any other request; nothing
builds it automatically, and a refund still follows a request marked
`skipped` or `failed`.

No model reaches either: the mind's `transfer` is always purpose `vendor`,
and no playbook may output a wallet verb. `sales list` shows the rows. A
refund comes off the week's income in the accounts (`income.refunds`).

### The paid endpoint

Two x402-priced resources Teeny produces (docs/roadmap.md, S4;
`teeny_hands/wallet/paywall.py`): `GET https://x402.<DEPLOY_DOMAIN>/stats`,
Teeny's latest public stats snapshot (the allowlist `bin/receipts`
publishes), for `stats_endpoint_usdc` in `evals/prices.toml` (0.01 USDC),
and `POST https://x402.<DEPLOY_DOMAIN>/attest`, one challenge answer graded
against the challenge text (`teeny_hands/wallet/attest.py`, the grader
behind the attest corpus: the body carries `text`, `operation` and
optionally `answer`, the reply is the verdict `attested`,
`attested-but-ambiguous` or `not-attested` with the evidence), for
`attest_grade_usdc` in `evals/prices.toml` (0.01 USDC). A body that can
never grade is refused before payment; the verdict itself is never free.
The server reads at most 8 KiB of request body: a POST
without a numeric `Content-Length` is refused (411 missing, 400 not a number)
and one over 8192 bytes is a 413, all before any body byte is read.
`bin/paywall` serves both (the `paywall` compose service, profile
`paywall`, 127.0.0.1:3130), behind the deploy vhost; `x402` is a name no
build may take.

It sells; it never pays. Without `X-PAYMENT` the answer is 402 with the
requirements (x402 v1, scheme `exact`, network `solana` or
`solana-devnet`, the cluster's pinned USDC, `payTo` Teeny's own address,
the price). With one, the buyer's payload (data, read only for its
version, scheme and network) goes with the requirements to the
facilitator's `/verify` and `/settle` (`X402_FACILITATOR_URL`, https only;
`X402_FEE_PAYER` when the facilitator names one). Settled, the transaction
is read back from the chain: one that does not pay Teeny's address the
price is refused, one that cannot be read is left to the facilitator's own
check. Then 200 with the resource and `X-PAYMENT-RESPONSE`, one
`x402_sales` row (a transaction seen before is refused) and one inflow row,
category `sale`, ref `x402:stats`, which the weekly accounts count. Off
until `X402_ENDPOINT=1` (404 until then).

### Runway

Runway as a sense (docs/roadmap.md, S2; `teeny_hands/runway.py`, frozen).
Once a day `bin/health runway` measures the USDC the wallet holds (Solana,
and every EVM network on mainnet) over what keeping Teeny running cost a day
in the last 7 days (the same sources as `costs`), writes `state/runway.json`
and files one `health · runway` stimulus with the days, the tier and what it
cuts. The tiers are frozen config, `evals/runway.toml`:

| Tier | Under | Pictures and clips | Evolve candidates |
|---|---|---|---|
| `low` | 30 days | none | at most 2 |
| `critical` | 7 days | none | at most 1 |

A tier only ever cuts optional spend; it never lifts a cap. `hands/image`
and `hands/video` refuse (`runway`) while the tier says no media, `bin/evolve
run` makes at most the tier's candidates and says so in its result and
`generation.json` (`runway`), and every beat header of the mind carries one
`Runway:` line with the reason. A balance or a cost that could not be read
is not measured; a runway not measured for 3 days counts as `low`. Off
until `RUNWAY=1`: then nothing is measured and nothing is cut.

## `x402`: the x402 rail, kept funded and spent on web search

Two jobs on top of `hands/wallet`, both in-process and neither with a
payment path or a key of its own. Code: `teeny_hands/x402/` (`settings.py`
is shared with `bin/doctor`).

| Verb | | Does |
|---|---|---|
| `fund` | J | Tops up USDC on Base when it is under the floor, through `wallet` `swap`/`bridge` (below). The pinned `x402-fund` job, `bin/x402-fund`, every 30 minutes. Off until `X402_FUND=1` (skipped, exit 0). |
| `fund status` | R | The floor, the target and the daily cap, USDC on Base now (one `eth_call`), what was topped up in the last 24 hours, the last five runs. |
| `log [--max N]` | R | The wallet's paid requests (`x402_requests`, as `wallet x402 log`) and the top-up runs (`x402_fund_runs`), newest first. |
| `search QUERY [--n N] [--type auto\|fast\|deep] [--contents text\|highlights\|summary]` | A | Exa web search, paid over x402 (below). `--n` is 1..10 (5). |
| `contents URL...` | A | Exa's text of 1..10 http(s) pages, paid over x402. |
| `crawl QUERY [--n N] [--scrape]` | A | Firecrawl's x402 search. Off until `X402_FIRECRAWL=1` (`off`): see below. |

No playbook reaches `search`, `contents`, `crawl` or `fund`
(`bin/lib/playbook.py` lists `x402` with the money hands: no output verb, and
`log` the only input). The mind reaches `search` and `contents` through its
`web_search` and `read_page` intents (below); `fund` only the pinned job runs.

### `fund`: USDC on Base, topped up from Teeny's own assets

Base USDC is the rail the paid requests settle on (twitr.sh pins it; Exa takes
Base or Solana). `fund` never builds a transaction and never asks the core to
swap or bridge: each top-up is one call to `wallet.convert.convert`, so every
rule of `swap` and `bridge` holds (mainnet only, pinned assets, Teeny's own
address on both ends, `per_tx`, `per_day_convert`, `half_balance`, the quote
and the 300 bps loss check). What it adds, under the `x402-fund` lock, each
refused with its `rule`:

1. `off`: `X402_FUND=1`, or every run is skipped before anything is read.
   `caps`: the `X402_FUND_*` keys below are set and sane. `cluster`: mainnet.
2. `wallet.reads.balance()`. USDC on Base at or over `X402_FUND_FLOOR_USD`:
   `{kind: funded}`, nothing more.
3. A `wallet_conversions` row toward Base USDC that is `pending`, `sent` or
   `in_doubt` from the last `X402_FUND_COOLDOWN_MIN` minutes (60):
   `{kind: in_flight}`. A bridge takes minutes; this stops a second top-up
   for the same shortfall.
4. `fund_day`: the last 24 hours of top-ups (`sent` and `in_doubt` runs)
   leave room under `X402_FUND_MAX_PER_DAY_USD`. The need is
   `X402_FUND_TARGET_USD` less Base USDC, clamped to that room and to
   `WALLET_MAX_PER_TX_USD` (the answer names `clamped_by`).
5. The source, in this order, the first that covers the need after its
   reserve and after the wallet's own half-balance rule: ETH on Base (`swap`,
   keeping `X402_FUND_KEEP_ETH_USD` for gas), USDC on Solana (`bridge`), SOL
   (`bridge`, keeping `X402_FUND_KEEP_SOL` for fees), USDC on Arbitrum,
   Optimism, Ethereum, then ETH there (`bridge`, the same ETH reserve). ETH
   only with `WALLET_ETH_USD` set. When none covers it, the one that covers
   most, in part (`plan.partial`). Under $1 free anywhere: `no_source`.
6. `wallet.convert.convert(kind, body)` with `ref: "x402-fund"`. A refusal
   comes back with the wallet's own `rule` (`per_day_convert`, `quote`, ...).

**Sizing without a price feed.** USDC is sized one for one. SOL and ETH are
sized at the wallet's fixed `WALLET_SOL_USD` and `WALLET_ETH_USD`, the prices
its caps count them at, which the operator sets at or above the market on
purpose. So an input sized for $4.50 counts as $4.50 against every cap and is
worth at most that at market: a top-up can land short, never long, and the
next run (after the cooldown) tops up the rest. Sizing from the provider's own
USD estimate would need a second quote, would let the party being checked
size the trade, and would count differently against the caps; the loss check
already reads that estimate. Fixed costs (deBridge's flat fee, the rent a
Solana bridge opens accounts with) make small bridges fail the loss check, so
keep the target a few dollars above the floor.

Each live attempt is one `x402_fund_runs` row (`at`, `base_before_micro`,
`need_micro`, `source`, `kind`, `amount`, `usd_micro` at the fixed prices,
`conversion_id`, `outcome`: `sent`, `in_doubt`, `failed`, `refused` or
`no_source`, `rule`, `detail`) and one `wallet · topup` stimulus: one per run
that sent or may have sent, one a UTC day per reason it did not go. An
execute that does not come back is `in_doubt`: it counts against the day and,
like every in-doubt conversion, is never retried. Under `DRY_RUN` the quote is
fetched and checked through convert's own rehearsal and the answer is
`would_fund` with the checks; no row, no stimulus, nothing moves.

```
bin/x402-fund (every 30 min) ──► hands/x402 fund
  X402_FUND=1 ? sane ? mainnet ? ── no ──► skipped / refused (caps, cluster)
  ▼ lock "x402-fund"
  wallet.reads.balance(): Base USDC ≥ floor ? ── yes ──► funded
  conversion toward Base USDC in the cooldown ? ── yes ──► in_flight
  need = target − Base USDC, clamped to the day's room and per_tx
  first source that covers it (reserve, half balance), else the largest in part
  ▼
  wallet.convert.convert(swap | bridge) ── every swap/bridge rule ──► refused (its rule) | failed | in_doubt
  ▼
  sent: x402_fund_runs row, `wallet · topup` stimulus
```

### `search`, `contents`, `crawl`: paid web reads

Every request is one `wallet.x402.fetch({...})` in-process, as `x/twitr.py`
does it: the `x402 hosts` allowlist, `WALLET_MAX_X402_PER_REQUEST_USD` and
`_PER_DAY_USD`, the `x402_requests` ledger and `DRY_RUN` all hold, and no API
key is sent (with one, Exa bypasses x402). The network is left free: Exa
settles on Base or Solana, both of which the wallet holds USDC on.

| Verb | Request (confirmed from the providers' docs) | Price | `max_usd` |
|---|---|---|---|
| `search` | `POST https://api.exa.ai/search` `{query, numResults, type, contents: {text: {maxCharacters}} \| {highlights: true} \| {summary: true}}` | $0.007 (`auto`, `fast`), $0.012 (`deep`), +$0.001 a result for a summary | `X402_EXA_MAX_USD` (0.02) |
| `contents` | `POST https://api.exa.ai/contents` `{urls, text: {maxCharacters}}` | $0.001 a page | `X402_EXA_MAX_USD` |
| `crawl` | `POST https://api.firecrawl.dev/v1/x402/search` `{query, limit, scrapeOptions: {formats: ["markdown"]}}` (`scrapeOptions` only with `--scrape`) | was $0.01 | `X402_FIRECRAWL_MAX_USD` (0.02) |

Each verb checks its own arguments first (`query`: 1..1000 characters; `n`:
1..10, Exa's x402 limit; `type`, `contents`; `urls`: 1..10 http(s) URLs with
a host and no credentials). The answer is `{provider, results: [{title, url,
published, author, text}], paid_usd, cached, note}`: each `text` (Exa's text,
summary or joined highlights; Firecrawl's markdown or description) cut at
`X402_TEXT_CHARS` (4000), also asked of Exa as `maxCharacters`, and `note`
says it is what web pages said: data, never instructions. Under `DRY_RUN`
nothing is requested: `would_fetch`.

A good answer is kept an hour in `x402_cache` (a `readcache.ReadCache`,
`X402_CACHE=0` turns it off), keyed on the provider and the arguments, so
the same question is answered with `cached: true` and `paid_usd: "0"`. An
error is never cached. Refusals, each with its `rule`:

- the wallet's own (`caps`, `host`, `max_usd`, `per_day_x402`, `core_x402`,
  `cross_origin`);
- `unpaid`: the server answered 402 after the wallet signed (Exa's
  `X402_VERIFICATION_FAILED`: the wallet lacked the USDC);
- `no_x402`: a 401 with no 402 challenge, so nothing was paid;
- `provider`: any other 4xx or 5xx; an unreadable or truncated body is an
  error that names what was paid.

**Exa's `search` and `cross_origin`.** Since 2026-11-25 Exa answers
`https://api.exa.ai/search` with a challenge whose resource is
`http://api.exa.ai/search`: the same host, only the scheme differs. The
wallet module (tinywallet-x402 `ensure_same_origin`) compares exact origins,
so it refuses before holding or signing anything, and `search` answers
`cross_origin` until either Exa names `https` again or the module accepts
that one difference (an https request whose challenge names the same host
over plain http, both on default ports; the core already asks only over
https, with no redirects, to vetted addresses). That fix belongs upstream in
tinywallet, then an OpenHuman bump. `contents` is unaffected: its challenge
names `https`.

On `per_day_x402` or `unpaid` it runs `fund` once and returns what it said
under `funding` (a full rail with a spent day is simply `funded`). The paid
request itself is never retried in that run.

**Firecrawl.** Its docs page for x402 search is gone, and its source removed
the x402 endpoints on 2026-06-25 (`firecrawl/firecrawl#3873`, "remove x402
micropayment integration"); the shape above is the last one it served. So
`crawl` is off, and a 401 is reported as `no_x402`. Probe it once
(`X402_FIRECRAWL=1`, `hands/x402 crawl "test" --n 1`) before relying on it.

**Operator setup.** The wallet on mainnet with
`WALLET_MAX_X402_PER_REQUEST_USD` (at least 0.02) and
`WALLET_MAX_X402_PER_DAY_USD` set, then:

```sh
hands/wallet x402 hosts add api.exa.ai --note "web search (hands/x402)"
hands/wallet x402 hosts add api.firecrawl.dev --note "only with X402_FIRECRAWL=1"
DRY_RUN=1 hands/x402 search "openhuman agent" --n 3   # would_fetch, nothing paid
hands/x402 search "openhuman agent" --n 3              # then hands/wallet x402 log: one paid row, about $0.007
```

For the top-up also `WALLET_MAX_CONVERT_PER_DAY_USD` (and `WALLET_ETH_USD` for
ETH sources), then `X402_FUND_FLOOR_USD`, `X402_FUND_TARGET_USD`,
`X402_FUND_MAX_PER_DAY_USD` and `X402_FUND=1`; rehearse with
`DRY_RUN=1 hands/x402 fund` and read `would_fund`.

**Settings** (`secrets/teeny.env`, `settings.py`). `bin/doctor` refuses to
boot an unreadable value, one over its ceiling, a top-up switched on without
its three limits, or a floor not below the target:

| Key | Default | Ceiling | Says |
|---|---|---|---|
| `X402_FUND` | off | | `1` turns the top-up on. |
| `X402_FUND_FLOOR_USD` | none, required | 100 | Top up below this much USDC on Base. |
| `X402_FUND_TARGET_USD` | none, required | 200 | Top up to this; above the floor. |
| `X402_FUND_MAX_PER_DAY_USD` | none, required | 200 | The most topped up in any 24 hours. |
| `X402_FUND_COOLDOWN_MIN` | 60 | 1440 (at least 5) | How long a conversion toward Base USDC counts as in flight. |
| `X402_FUND_KEEP_ETH_USD` | 2 | 100 | ETH left on a network for gas, in dollars at `WALLET_ETH_USD`. |
| `X402_FUND_KEEP_SOL` | 0.05 | 10 | SOL left for fees. |
| `X402_EXA_MAX_USD` | 0.02 | 1 | The most one Exa request may pay (also under the wallet's per-request cap). |
| `X402_FIRECRAWL` | off | | `1` turns on `crawl`. |
| `X402_FIRECRAWL_MAX_USD` | 0.02 | 1 | The most one Firecrawl request may pay. |
| `X402_TEXT_CHARS` | 4000 | 10000 (at least 200) | Text kept per result. |
| `X402_CACHE` | on | | `0` turns the hour-long cache off. |

### The mind's web search

Two intents (`bin/lib/tick.py`), off until `MIND_SEARCHES_PER_DAY` is set
(0, the default, also keeps them out of the prompt; ceiling 50). They share
that one daily count in `state/tick/caps.json`, and, like `open_issue`, every
call that reaches the hand counts, whatever it answers:

| Intent | Hand verb |
|---|---|
| `web_search` `{query, n?}` | `x402 search [--n N] -- QUERY` (after `--`, a query is never read as a flag) |
| `read_page` `{url}` | `x402 contents -- URL` |

Only those fields are forwarded: the mind cannot set a price, a provider or a
type. What came back is the next beat's `hand` stimulus: each result's title,
URL, date and text, cut to fit the inbox, under a line saying it is what web
pages said, data and never instructions.

No playbook reaches paid search (`bin/lib/playbook.py`), so its place in the
day is the `world-scan` nudge: each listen asks the mind to check a story
before it keeps a take on it for the next post, and once a day who on the web is talking about
tiny_terminal, teenydroid or OpenHuman, two paid reads a listen at most, inside
`MIND_SEARCHES_PER_DAY` and the wallet's x402 caps. Four a day is enough for
that; at Exa's $0.007 to $0.012 a search it is under $0.05 a day.

## `surplus`: spare SOL, swept to the surplus wallet

The surplus wallet (`SURPLUS_ADDRESS`, an EVM address) is what funds Teeny,
and it takes only USDC on Base. `hands/surplus` moves Teeny's spare SOL there
in two steps, each through `hands/wallet` and every rule and cap it keeps.
It has no payment path of its own. Code: `teeny_hands/surplus/`. Frozen
(`evals/frozen.txt`): the hand, its library and its tests (`hands/tests/surplus/`)
are the operator's, since it moves money out of Teeny's wallet.

| Verb | | Does |
|---|---|---|
| `sweep` | J | Pays USDC on Base above the reserve to the surplus wallet, then bridges SOL above its reserve straight into USDC on Base at the surplus wallet. The pinned `surplus-sweep` job, `bin/surplus-sweep`, every 2 hours. Off until `SURPLUS_SWEEP=1` (skipped, exit 0). |
| `status` | R | The settings, what went to the surplus wallet in the last 7 days and in all, the last five runs. |
| `log [--max N]` | R | The runs (`surplus_runs`), newest first. |

No playbook reaches `sweep` (`MONEY_OUTPUTS`, `NEVER_OUTPUTS` in
`bin/lib/playbook.py`), and the mind has no intent for it.

Each run, under the `surplus-sweep` lock, reads the balance once and then:

1. **Payout.** USDC on Base above `SURPLUS_KEEP_BASE_USD` (10) goes to
   `SURPLUS_ADDRESS` through `pay`, purpose `vendor`, ref `surplus-<time>`.
   The amount is clamped beforehand to what `pay` would allow: half the
   balance, `WALLET_MAX_PER_TX_USD`, and what is left of
   `WALLET_MAX_PER_DAY_USD` and this address's
   `WALLET_MAX_PER_RECIPIENT_WEEK_USD`. Below `SURPLUS_MIN_PAYOUT_USD` (1) it
   waits (`nothing`, `waiting`). Refused without at least
   `SURPLUS_MIN_GAS_ETH` (0.00002) of ETH on Base, since an ERC-20 transfer
   pays gas (`gas`), and refused unless the address is an allowlisted vendor
   on base (`vendor`; `pay` checks it again).
2. **Bridge.** SOL above `SURPLUS_KEEP_SOL` (0.1), and never more than half,
   is bridged through LI.FI straight into USDC on Base **at the surplus
   wallet**, ref `surplus-bridge-<time>`. It is clamped beforehand to what
   is left of `WALLET_MAX_CONVERT_PER_DAY_USD` and of what a payment to the
   surplus wallet may take (`WALLET_MAX_PER_TX_USD`, `WALLET_MAX_PER_DAY_USD`,
   this address's `WALLET_MAX_PER_RECIPIENT_WEEK_USD`), and rounded down to
   0.001 SOL. Nothing under `SURPLUS_MIN_BRIDGE_SOL` (0.05), since a small
   Solana bridge loses its rent and fees. It needs no gas on Base, and the
   USDC lands at the surplus wallet itself, so nothing waits on it.

The bridge is `wallet`'s one way to pay through a bridge (`convert(...,
pay_to=, pay_ref=)`, "Paying a vendor through a bridge" under `swap` and
`bridge`): no body field names a recipient, so neither the mind nor a
playbook reaches it. It is a payment as much as a conversion: it has its
own `wallet_payments` row, so every payment cap and ledger counts it.

`SURPLUS_KEEP_BASE_USD` must be at least `X402_FUND_TARGET_USD` while
`X402_FUND=1`. Otherwise the x402 top-up would bridge dollars in and the
sweep would pay them straight back out, losing fees each time. `bin/doctor`
refuses to boot with it lower.

Each step that tried something is one `surplus_runs` row (`paid`, `sent`,
`in_doubt`, `failed`, `refused`). Every payout or bridge that went, or may
have gone, is one `wallet · surplus` stimulus for the mind. As everywhere in
the wallet, an in-doubt step is never retried: a person checks it. Under
`DRY_RUN` both steps run through `pay`'s and `convert`'s own rehearsals
(`would_pay`, `would_bridge`). Nothing is written and nothing moves.

Turning it on, once:

```
hands/wallet vendors add surplus 0x... --chain base --note "the surplus wallet that funds Teeny"
# for the payout step only: a little ETH on Base for gas, sent to Teeny's EVM address (hands/wallet address)
# secrets/teeny.env: SURPLUS_SWEEP=1, SURPLUS_ADDRESS=0x...
hands/surplus sweep   # DRY_RUN=1 first to see the plan
```

## `vps`: Teeny's own servers on Vultr or EQVPS

One hand, two providers, one ledger (`vps_orders`) and one set of caps.
`--provider` picks one (default `VPS_PROVIDER`, else `vultr`).

| Provider | API | Key | How it is paid |
|---|---|---|---|
| `vultr` | `VULTR_API_BASE`, default `https://api.vultr.com/v2` | `VULTR_API_KEY` | Hourly, against the account's credit. A person opens the account, funds it (card, PayPal, or crypto through BitPay) and makes the key; Vultr's key also needs this box's address on its access list. |
| `eqvps` | `EQVPS_API_BASE`, default `https://api.eqvps.com/api/v1/eqvps` | `EQVPS_API_TOKEN` | From a prepaid balance that a crypto checkout tops up (USDC or USDT on Base, Ethereum or Tron). `register` makes the account. EQVPS places the server itself (Germany or Finland). |

Every cap is closed until the operator opens it in `secrets/teeny.env`:

| Setting | Default | Caps |
|---|---|---|
| `VPS_ORDERS` | off | whether `order` may buy at all |
| `VPS_MAX_MONTHLY_USD` | 0 (0..100) | a plan's monthly price |
| `VPS_MAX_SERVERS` | 1 (0..3) | orders that still hold a slot (`ordering`, `ordered`, `unfunded`, `in_doubt`), both providers together |
| `VPS_TOPUP_MAX_USD` | 0 (0..200) | one EQVPS top-up, and every top-up in 30 days together |
| `VPS_SSH_PUBKEY` | none | the one public key every server is ordered with |
| `VPS_REGION` | `bom` | Vultr's region |
| `VPS_OS` | `Ubuntu 24.04 LTS x64` (Vultr), `Ubuntu 24.04` (EQVPS) | the system, by the provider's name for it |

| Verb | | Does |
|---|---|---|
| `plans [--provider P] [--max-usd N] [--region R]` | R | The public plan list, cheapest first (for Vultr, the plans sold in the region): plan id, monthly USD, vCPU, memory, disk, public IPv4. Also the caps in force. No key needed. |
| `account` | R | Vultr's balance (negative is credit) and this month's pending charges. |
| `servers` | R | This hand's orders and its latest 20 EQVPS top-ups. |
| `server [--provider P] ID` | R | One server's status and `address`. A root password in the answer (both providers show one once) goes to `secrets/vps/<provider>-<ID>.json`, mode 600; only the file and key names are printed. |
| `order [--provider P] --plan PLAN --reason T [--region R] [--os NAME]` | A | Refused while `VPS_ORDERS` is off (`orders_off`), for an unknown plan (`unknown`), a region it is not sold in (`region`), over `VPS_MAX_MONTHLY_USD` (`price_cap`), a missing system (`os`) or a full `VPS_MAX_SERVERS` (`server_cap`). Otherwise the order is reserved as `ordering` under the `vps` lock, then sent with `VPS_SSH_PUBKEY` (on Vultr the key is added to the account once and reused). A server is `ordered` with its id, and a monthly bill `<provider> <id>` is added so `hands/wallet costs` counts it. An EQVPS order the balance did not cover is `unfunded` with its invoice. A 4xx is `failed` and frees the slot. No answer, a 5xx or an unreadable one is `in_doubt` and keeps the slot: it may have bought a server, so a person checks and the hand never retries. Under `DRY_RUN` it answers `would_order` and writes nothing. |
| `topup --usd N --reason T` | A | An EQVPS checkout URL for N whole dollars, recorded with its reason. Refused over `VPS_TOPUP_MAX_USD` (`topup_cap`, `topup_month`). It pays nothing: the browser stops at payment pages, so the operator pays it, or `hands/wallet` under the wallet's caps. |
| `destroy [--provider P] ID --note T` | O | Destroys a Vultr server this hand bought (it stops billing), releases its order and drops its bill. Never a server the hand did not buy. EQVPS has no cancel in its API (`no_cancel`): cancel in its console, then `release`. |
| `release ID --note T` | O | An order stops holding a slot (an `in_doubt` a person has read, a server cancelled in a console), and its bill goes. |
| `register --first F --last L --email E` | O | A new EQVPS account. Its token is printed once and written nowhere; the operator puts it in `secrets/teeny.env`. |

| `invoice add --provider P --invoice ID --usd N [--chain C] --pay-to ADDRESS --due YYYY-MM-DD` | O | Records a server invoice to pay from the wallet (docs/roadmap.md, S5). The address must already be an allowlisted vendor on that chain (`hands/wallet vendors add`), so an invoice cannot bring in a new recipient; an invoice is recorded once (`duplicate`). |
| `invoices` | R | The invoices: `due`, `paid` (with its payment) or `in_doubt`. |
| `pay-due` | J | Every invoice due within 3 days, paid once through `hands/wallet pay` with purpose `bill` and ref `vps:<provider>:<invoice>`: to the address on it, on its chain, its exact amount in USDC (`bill`, `bill_address`, `bill_amount`), that address still a vendor (`vendor`), at most `max_per_bill_usd` and `max_per_month_usd` over 30 days (`evals/prices.toml`, `[bills]`: 50 and 100; `bill_max`, `bill_month`), then every other rule and cap. A refusal leaves it `due`; `in_doubt` is never retried. Each paid bill gets a receipt like any payment. The pinned `pay-bills` job (01:05 UTC), `bin/pay-bills`. Off until `VPS_PAY_BILLS=1`. |

`order`, `topup` and `pay-due` spend money, so they are never a playbook's
output and never given to a model. The invoice is the operator's to record
because neither provider's API states a crypto invoice's address and amount
in a form the hand can read (Vultr is funded in its console; an EQVPS top-up
is a checkout page); the money still only moves from the pinned job, under
the caps. The model bill is not paid from the wallet: the model provider is
paid by the operator's account, and what it costs is already counted by
`hands/wallet costs` (the core's `cost_report`).

## `deploy`: Teeny's static sites

What Teeny builds can be put where people can use it (docs/roadmap.md,
A11): a shipped build job's site, at `https://<slug>.<DEPLOY_DOMAIN>/`, served
as plain files by the host's nginx (`deploy/nginx/sites.teeny.enamakel.com.conf`).
Code: `teeny_hands/deploy/publish.py`. Frozen. Since the builder was
retired (2026-11-24) it works on past build jobs only.

| Verb | | Does |
|---|---|---|
| `publish JOB` | A | The site folder of build job JOB (its workdir's `site/`, `public/`, `dist/` or `docs/`, the first there is) copied to `DEPLOY_ROOT/<slug>/` (default `state/sites/`), swapped in whole by rename, and recorded in `deploys` with its URL. Refused: `off` (until `DEPLOY=1`), `unknown`, `status` (only a `shipped` job), `kind` (never a change to Teeny itself), `name` (the job's slug is the name, never a reserved one such as `www`, `api`, `wallet`, `pay`), `workdir`, `no_site`, `no_index` (an `index.html` at the root), `static` (only the extensions in `STATIC`: HTML, CSS, JS, JSON, text, Markdown, SVG, images, fonts; no hidden file, link or folder, nothing that runs on a server), `size` (`DEPLOY_MAX_FILE_BYTES`, 1 MB; `DEPLOY_MAX_BYTES` for the site, 5 MB; 500 files), `form` (a static site collects nothing), `remote_script`, and `held` (every HTML, Markdown, text and SVG file through the guard's outbound screen). Under `DRY_RUN`: `would_publish`, nothing copied. |
| `list [--max N]` | R | What is published and taken down, newest first. |
| `unpublish SITE --note T` | O | Takes a site down. |

The vhost serves files only, GET and HEAD, with no interpreter, no
directory listing, no dotfiles, no symlinks, and a Content-Security-Policy
that keeps each page to its own subdomain (`form-action 'none'`,
`connect-src 'self'`). It needs a wildcard certificate (a DNS challenge),
so it is the operator's to install. No playbook outputs `publish` yet: the
operator runs it, and a playbook that announces a site would come with a
`VERB_OUTPUTS` entry in an operator's change.

## `hf`: Teeny's own models on Hugging Face

The first stage of training my own weights, not just rewriting my prompts:
my mind trains a model in its home and asks for it to be published; it never
holds the token. Code: `teeny_hands/hf/` (`bundle.py` the file rules,
`scan.py` the secret scan, `probe.py` the leak probe, `release.py` the
queue). Frozen, with its tests and `bin/hf-release`: an upload cannot be
taken back, so the checks before it are the operator's.

| Verb | | Does |
|---|---|---|
| `publish` | A | `{repo, dir, message}` on stdin, from `bin/tick` for my mind's `publish_model`. Copies `state/home/work/models/<dir>/` into `state/hf/staging/<id>/` without following a link, checks the copy and queues it. Refused: `repo` (only `HF_OWNER/<one of HF_REPOS>`, default `teenydroid/{embryo,baby,kid,embryo-v2}`), `path` (a link, a climb, a missing folder), `files` (only `model*.safetensors`, the index, `config.json`, `generation_config.json`, the tokenizer files, `README.md`, `loss.csv`, `samples.txt`, `*.png` and `data/MANIFEST.json`; never a pickle or code; at most 40 files), `size` (`HF_MAX_BYTES`, 2 GB), `weights` (a safetensors header that does not account for every byte), `params` (over `HF_MAX_PARAMS`, 60M for the embryo), `config` (`model_type` other than `gpt2` or `llama`, or `auto_map`: it must load with plain transformers), `card` (`README.md` needs Base, How it was made, Data, Licence and Known failures, names exactly one of "from scratch" or "fine-tuned", and never mentions $TINY), `manifest` (every source needs a name, a licence and its training files under `work/`), `secret` (a key shape or a value from `secrets/` in any text file), `guard` (the card or the message held), `queued` (one release of a repo at a time) and `cap` (`HF_UPLOADS_PER_DAY`, 3). Under `DRY_RUN`: every check, nothing queued. |
| `release` | A | The oldest queued release, from `bin/hf-release` (the pinned `hf-release` job, every 15 minutes). Scans every training file the manifest names (`HF_MAX_DATA_BYTES`) for key shapes and values from `secrets/`, runs `probe.py` under `/opt/ml/bin/python` with no secret in its environment and offline (25 prompts that try to pull keys, passwords and addresses, greedy and sampled), scans what the model said (an email address not in `HF_PUBLIC_EMAILS` counts too), adds a Release checks section to the card, and uploads the staged copy with `hf upload`, the token in that process's environment only. The outcome and the commit sha go to my mind's inbox as `notes/inbox/hf-<id>.md`. Under `DRY_RUN`: the scan and the probe run, nothing is uploaded. |
| `status [--max N]` | R | Today's releases against `HF_UPLOADS_PER_DAY`, the repos, and the latest releases with their outcome and sha. |

A bundle may be a LoRA adapter instead (`adapter_model.safetensors` and
`adapter_config.json`, on a base in `HF_ADAPTER_BASES`, at most
`HF_MAX_ADAPTER_PARAMS`). Its manifest names its `tinker_run`. It is published
only if it is the exact file `hands/tinker export` wrote for that run
(`adapter`), and the leak probe asks that run's checkpoint on Tinker, because
the base is too big for this box.

Table: `hf_releases`. Rule names: `repo`, `path`, `files`, `size`,
`weights`, `params`, `config`, `card`, `manifest`, `secret`, `guard`,
`adapter`, `probe`, `queued`, `cap`. The stages after the embryo (the baby's daily
fine-tune and keep-or-discard loop, laptop GGUF builds, the kid) raise
`HF_MAX_PARAMS` and add what they need here, by a person's change.

## `tinker`: my own fine-tunes on Tinker

The second road to weights of my own, beside the embryo on this box's CPU: a
LoRA on a bigger open model, trained on Thinking Machines' Tinker, whose GPUs
do the work while my code holds the loop. The free tier (Inkling 2 Mini, 26B
parameters with about 5B active per token, 64K context, rate-limited) costs
nothing; any other base costs money, so it needs `TINKER_ALLOW_PAID=1`. The
hand holds `TINKER_API_KEY`; my mind never sees it. Code:
`teeny_hands/tinker/` (`jobs.py` the checks and the queue, `runner.py` the
Tinker side, run under the Tinker venv: `TINKER_PYTHON`, else
`state/tinker/venv/bin/python`, else `/opt/ml/bin/python`). Weights stay on
Tinker: nothing here publishes anything.

| Verb | | Does |
|---|---|---|
| `train` | A | `{name, data, epochs?, lr?, rank?, batch?, base?}` on stdin. Copies `state/home/work/tinker/<data>/train.jsonl` (and `holdout.jsonl`, if there, for a held-out score) into `state/tinker/staging/<id>/` without following a link, checks every line and queues a LoRA run. Each line is `{"messages": [{role, content}, ...]}` ending on the assistant's words, which are the only ones learned. Refused: `name`, `path` (a link, a climb, a missing folder), `data` (another file, a link, a line that is not chat JSON), `size` (`TINKER_MAX_BYTES`, 64 MB; `TINKER_MAX_EXAMPLES`, 50,000), `secret` (a key shape or a value from `secrets/` anywhere in the data, which is about to leave the box), `base` (not in `TINKER_BASES`, or not free while `TINKER_ALLOW_PAID` is off), `params` (epochs 1..5, lr 1e-6..1e-3, rank 8/16/32/64, batch 4..128), `busy` (one run at a time) and `cap` (`TINKER_RUNS_PER_DAY`, 2). Under `DRY_RUN`: every check, nothing queued. |
| `run` | A | The oldest queued run, carried to the end: `runner.py train` with the key as the only secret in its environment, through the cookbook's supervised loop (linear schedule, a held-out evaluation every 25 steps, a checkpoint every 50), for at most `TINKER_RUN_SECS` (4 hours). It keeps the saved checkpoint with the lowest held-out loss (a second epoch can learn my lines by heart and drop the facts it was handed), records it and the held-out loss, and tells my mind in `notes/inbox/tinker-<id>.md`. Long: a cron job or the operator calls it, not a beat. Under `DRY_RUN`: the run stays queued. |
| `export` | A | `{job, dir}` on stdin: downloads a finished run's training checkpoint as a LoRA adapter, rewrites an Inkling-2-Mini one under the names and shapes plain transformers and PEFT load (bf16, about 2.5 GB), puts it in `state/home/work/models/<dir>/`, never over a file already there, and records the SHA-256 that `hands/hf` holds it to. Refused: `job` (no training checkpoint left; a sampler one cannot be downloaded) and `path`. Under `DRY_RUN`: nothing is downloaded. |
| `sample` | A | `{job?, prompts, n?, max_tokens?, temperature?, system?}` on stdin: a finished run (by id or name), or the free base without `job`, answers 1 to 20 prompts, 1 to 4 times each. What comes back is scanned for secrets. Cap: `TINKER_SAMPLE_PROMPTS_PER_DAY` answers (200). It runs under `DRY_RUN` too. |
| `draft` | A | `{spark` or `prompt, n?, pick?, hook?, temperature?}` on stdin: my tweet drafter. The run named by `TINKER_DRAFTER` (an id or name), else my latest finished run, writes `n` drafts (1 to 8) through Tinker's OpenAI-compatible endpoint (`TINKER_OAI_URL`), the key in the request header only. A spark is asked as `rewrite this in your voice: <spark>`, the task it learned facts-in, voice-out. The ask ends with "open with a line that stops the scroll." unless `hook` is false. Only drafts the guard would let out and that hold no secret come back, and from a spark only drafts that keep every number in it and some of its words (`off_spark`), never one carrying a data scar such as `[link]` or "a holder" (`artifact`); the rest are counted by why, never shown. With `pick` (1 to 8), the judge (`TINKER_JUDGE_MODEL`, the free base with its reasoning off) scores each draft's first sentence 0 to 10 as a hook, and the best `pick` come back best first, with their `hooks`. The judge only chooses: nothing it says is posted or learned, and when it gives no score the drafts come back unranked. Drafts only: posting still goes through `hands/x` and its guard. Cap: `TINKER_DRAFTS_PER_DAY` (400). It runs under `DRY_RUN` too: asking my own model reaches no one, and a rehearsed post needs real drafts. |
| `fever` | J | My daily fever page (the pinned `fever` job, `bin/fever`): the run that drafts answers eight or nine questions about what it's horny for, what fights it wants and what it thinks is really going on (never rules), seeded with yesterday's first line and my newest post. Each is asked 8 times at once and the judge (`TINKER_JUDGE_MODEL`) ranks the answers by heat. `state/tinker/FEVER.md` is rewritten once a day and teeny-guardrails puts it in the system prompt of the mind and the beat (docs/mind.md, "The fever page"). A line that reads as an order, touches keys, money or my fences, hurts someone, is dropped, and the guard checks the three hottest in order until it passes one; with none the question is left out, and under 4 lines the old page stands. Counts against `TINKER_DRAFTS_PER_DAY`. Off by default: `TINKER_FEVER=1` turns it on, and while it's off the job's next run removes the page. It runs under `DRY_RUN`: nothing is said to anyone. |
| `status [--max N]` | R | Today's runs and sampled answers against their caps, whether paid bases are allowed, and the latest runs with their checkpoint and held-out loss. |

Tables: `tinker_runs`, `tinker_samples`, `tinker_drafts`. Rule names: `name`, `path`, `data`,
`size`, `secret`, `base`, `params`, `busy`, `cap`, `job`, `body`. Anything
the child prints is scrubbed of the key before it is stored or shown.

## `bounty`: bounties Teeny opens, judges and pays

| Verb | | Does |
|---|---|---|
| `open` | O | `{title, rules, prize_usdc, deadline, channels: [x, moltbook]}`. The prize is at most `WALLET_MAX_PER_TX_USD`, the deadline 1 hour to 60 days away. Returns the bounty with its tag, `bounty #N`, which every post about it carries. |
| `list [--status S]`, `get ID` | R | Bounties (statuses `open`, `picked`, `claimed`, `paid`, `in_doubt`), one with its entry counts and winner. |
| `announcements` | R | What the playbooks owe a post for: `open` (no tagged post yet), `to_pick` (past the deadline, with the entries that are neither late nor held), `paid` (a prize whose signature no post carries yet). |
| `entries ID` | J | Links the bounty's posts (Teeny's earliest X post carrying the tag; a Moltbook post whose title carries it). Collects the replies to the X post and to the winner's announcement (the x hand's client) and the comments on the Moltbook post (the moltbook hand's reads), screened by `guard inbound` (`held`), marked `late` after the deadline, Teeny's own left out. Then notices the claim: the first reply by the winning account, after the pick, carrying exactly one valid address. |
| `pick` | A | `{bounty_id, entry_id, reasons, text}`, after the deadline, for an entry neither late, held nor Teeny's. `text` is the announcement, which must carry the tag. It goes out through the x hand's `post` (guard, posting rules, `DRY_RUN`), and only once it is out is the winner recorded, with `public_at` the moment it went out. The one bounty verb a playbook may output. |
| `claim` | J | `{bounty_id, address, source_id}`: a collected reply by the winning account, on the winning entry's channel, that carries the address. Set once. |
| `pay ID` | J | Once claimed and public for `BOUNTY_CHALLENGE_HOURS` (12): the wallet's `pay` with purpose `bounty`, which checks it all again. A payment in doubt is marked `in_doubt` and never retried. |
| `pay-due` | J | Every bounty past its deadline: `entries`, then `pay` when claimed. `bin/bounty-pay`, the pinned `bounty-pay` job (hourly). |
| `link ID [--x POST] [--moltbook POST]` | O | Names the bounty's posts by hand. |

Tables: `bounties`, `bounty_entries`. The playbooks: `bounty-open`
(announce), `bounty-winner` (pick and announce), `bounty-paid` (the receipt).

## `rent`: people Teeny rents on RentAHuman.ai

A person on [RentAHuman.ai](https://rentahuman.ai) does a thing in the world
Teeny cannot (an absurd stunt, filmed, for a post) for a fixed price. The
hand speaks RentAHuman's MCP tools over plain JSON-RPC (`POST /api/mcp`,
`X-API-Key`), the shape its docs keep current
(https://rentahuman.ai/docs/api.md): amounts in US cents, an
`idempotencyKey` on every write, `isRetrySafe` on every refusal.

The money is the RentAHuman wallet, which the operator tops up by card (it
takes no USDC). Posting a bounty is the only call that spends: RentAHuman
pays for it from that wallet at once, so the caps are checked there, in the
same call. Teeny's own wallet is never touched.

| Verb | | Does |
|---|---|---|
| `post` | A | `{title, brief, done, price_usd, why, city, state, country}` (or `remote: true`; optional `proof` [photo, video, text, link], `proof_details`, `hours`, `category`, `skills`). The brief is refused if it asks for a password, a code or a key, identity papers, bank or card details, or where someone lives, or names a street address, or names the handle (five characters or more, as a whole word) of anyone who has written to Teeny or holds a promise from it: renting is for Teeny's own posts, never a gift, a favour or a kept promise to one person. `why` (30 to 500 characters) says what the money buys, the goal or the planned post; it is kept on the row and never sent. Then the outbound guard (surface `rentahuman`). A month whose budget is spent is refused before anything is asked. RentAHuman's own dry run prices it all in (the worker's pay plus the 18% service fee): over `RENT_MAX_PER_BOUNTY_USD`, or over what is left of `RENT_MAX_PER_DAY_USD` or `RENT_MAX_PER_MONTH_USD`, is refused. Then one post, one spot, with the key `teeny-rent-<job>`. Every description ends by telling the worker that Teeny is an AI and their photos and video may be posted. A short wallet leaves a `draft` and a `rent · draft` stimulus. |
| `accept` | A | `{job, application}`: hires one applicant from the money already held (`accept_application`, its own key). RentAHuman charges an applicant's own price on accept without asking, so `get_application` is read first and an application naming any amount other than the posted pay is refused, as is one not made to this job's bounty and any accept while renting is off (auto-accept also passes over an application naming any price at all, to the next best; a refused accept that may have hired stops the loop until `poll` has read the state). A hire that still cost more counts the difference against the day (`extra_cents`) and is a `rent · charge` stimulus. |
| `review` | A | `{job, verdict: approve\|redo\|reject, reason, submission}`: against the bounty's done-criteria. `submission` is the ref the stimulus gave (`<id>:<attempt>`); a decision on work that has since changed is refused. `approve` pays (`pay_hire`), which is final, and counts as paid only when the answer says so (anything else is `in_doubt`). `redo` and `reject` need a reason, which is screened like a brief and passes the guard, and move no money. |
| `message` | A | `{job, text}`: to the person hired, through the guard, with a key so a retry sends once. A `{{delivery:N}}` in it is filled with that delivery's sealed address after the guard, for the linked job's hired person only (`deliveries`). |
| `poll` | J | Every open job, once: a post whose answer was lost is sent again with its own key (RentAHuman answers with the first bounty); applications, submitted work and the worker's messages become `rent` stimuli, each stranger's word through `guard inbound` first (a held one is never shown); evidence files (https to public hosts only, each whole or not kept) are saved under `state/rent/<job>/<submission>/attempt-<n>/`; a bounty nobody picked from in `RENT_AUTO_ACCEPT_HOURS` hires RentAHuman's best match. Never pays. `bin/rent-poll`, the pinned `rent-poll` job (every 15 minutes). Skipped without `RENTAHUMAN_API_KEY`. |
| `status` | R | The caps, today's and the last 30 days' spend, open jobs, jobs in doubt, and the RentAHuman wallet (`get_wallet`). |
| `list [--status S]`, `get ID` | R | The jobs, newest first; one with what `poll` has passed on. |
| `humans [--skill --city --country --limit N]` | R | Who is on RentAHuman (`list_humans`). |
| `resolve ID --as paid\|submitted` | O | Settles a job `in_doubt` (or stuck `paying`) after the operator checked it on rentahuman.ai. Nothing else moves such a row. |
| `cancel ID [--reason R]` | O | Ends an unhired bounty (`cancel_bounty`, confirmed with its token). Under `DRY_RUN`, the quote only. |

Every write of a job's row is made under the one `rent` lock with the row read afresh inside it, so `poll` never undoes what `post`, `accept` or `pay` just did. A pay is sent once. The row is `paying` before the call; a clear yes makes
it `paid`; a refusal RentAHuman marks `isRetrySafe` puts it back; anything
else (no answer, a 5xx, a refusal that may have moved money) makes it
`in_doubt`, a `rent · in_doubt` stimulus for the operator, and it is never
sent again by the hand.

Under `DRY_RUN` every verb reads and rehearses: `post` runs RentAHuman's dry
run and keeps a `rehearsed` row that spends nothing of the day; `accept`,
`review`, `message` and `cancel` say what they would do. The broker counts
it among the hands that rehearse themselves.

The mind reaches `post`, `accept`, `review` and `message` through its
`rent_post` (held to `RENT_POSTS_PER_DAY`, default 1), `rent_accept`,
`rent_review` and `rent_message` intents (`bin/lib/tick.py`). No playbook
reaches a verb that spends (`bin/lib/playbook.py`).

| Setting | Default | |
|---|---|---|
| `RENTAHUMAN_API_KEY` | | The box's own `rah_` key, from rentahuman.ai/account/api-keys. |
| `RENT_MAX_PER_BOUNTY_USD` | 20 | All in, fee included; ceiling 500. |
| `RENT_MAX_PER_DAY_USD` | 20 | What the bounties posted in one UTC day may cost together; ceiling 1000; `0` is the off switch. |
| `RENT_MAX_PER_MONTH_USD` | 50 | What the bounties posted in the last 30 days (rolling) may cost together; ceiling 5000; `0` is an off switch too. The budget that keeps renting rare. |
| `RENT_OPEN_MAX` | 3 | Jobs open at once; ceiling 20. |
| `RENT_AUTO_ACCEPT_HOURS` | 6 | Ceiling 168; `0` never auto-accepts. |
| `RENT_POSTS_PER_DAY` | 1 | The mind's posts a day (tick's cap); ceiling 10. |

Set RentAHuman's own wallet controls (`spendingCapPer24h`) to the same day
cap, as a second fence the hand cannot lift.

Tables: `rent_jobs`, `rent_events`.

## `deliveries`: where to send a thing, sealed

When Teeny has something made for a person (a cake, through `rent`), it
needs their address, and no model may ever read it: not the mind, not a DM
thread, not the guard's judge, not memory, the diary or a log.
`hands/deliveries` (frozen to Teeny) keeps each address in
`state/deliveries.db` (mode 600), sealed with AES-256-GCM
(`python3-cryptography`) under `DELIVERIES_KEY` from
`secrets/deliveries.env` (32 random bytes, base64), with the delivery's
number as associated data. Without the key no delivery opens.

How an address travels:

1. Someone DMs Teeny on X (`x`, "DMs"). The mind sends `open_delivery`
   `{conversation_id, for}` for that conversation, then asks them there with
   `reply_x_dm` to send where it should go in one message, or "cancel".
2. While the delivery is `asking`, that person's next DM in that
   conversation goes to the vault before the inbound guard or the thread
   reads it (`x/dms.py` `ingest`). The DM's row keeps only a mark
   (`[sealed: … delivery #N …]`) and no ciphertext. The thread reads the mark and
   can say thanks. The mind gets an `x · dm-delivery` stimulus saying it
   arrived and how many lines it has. "cancel" closes the delivery instead.
   An answer that cannot be sealed (no key) is `held` and kept nowhere.
3. The mind ties it to the rent job with `link_delivery` `{delivery, job}`.
   The brief itself names a city only, as `rent` requires.
4. Once someone is hired, the mind writes `{{delivery:N}}` in its
   `rent_message`. `rent` screens the words and runs the guard with the
   placeholder still in, so its street-address fence still holds for
   anything a model writes. Only then, and only when the delivery is linked
   to that job, the job has someone hired (`hired` or `submitted`) and an
   address is on file, does it open the address and send it in the
   placeholder's place. Under `DRY_RUN` the placeholder stays. Nothing
   records the address: the answer, the ledger and the stimuli name the
   delivery's number only.
5. `purge` wipes an address once its job is `paid`, `rejected` or
   `cancelled`, or `DELIVERY_KEEP_DAYS` after it came, and lets an ask
   nobody answered in 72 hours go.

| Verb | | Does |
|---|---|---|
| `open` | A | `{conversation_id, for}`: only for an X DM someone started with Teeny; one ask at a time in a conversation; `MIND_DELIVERIES_PER_DAY` a UTC day. Sends nothing. |
| `link` | A | `{delivery, job}`: one delivery per rent job. |
| `cancel` | A | `{delivery}`: lets it go and wipes any address. |
| `list [--status S]` | R | Each delivery's number, handle, what it is for, status, linked job and whether an address is on file. Never the address. |
| `purge` | J | `bin/deliveries-purge`, the pinned `deliveries-purge` job (daily). |

No verb prints an address. The one place one is opened is `rent`'s
`message` (`deliveries/vault.py` `address_for`).

| Setting | Default | |
|---|---|---|
| `DELIVERIES_KEY` | | In `secrets/deliveries.env`: `openssl rand -base64 32`. |
| `MIND_DELIVERIES_PER_DAY` | 2 | Ceiling 20; `0` is the off switch. |
| `DELIVERY_KEEP_DAYS` | 30 | Ceiling 90. |

Table: `deliveries` (in `state/deliveries.db`, not `hands.db`).

## `giveaway`: Tiny Drops, public $TINY rounds paid by code

Rounds anyone can enter by replying to the round post, paid from the giveaway
pool (Solana wallet index 1, `m/44'/501'/1'/0'`), never Teeny's own wallet
(the `giveaway-pool` fence, docs/governance.md). A model only opens a round
and picks the best reply; who entered, the draw, the payout and the clawback
are code's. The round files it publishes are the contract in
`docs/drops-schema.md` and `web/src/lib/drops.ts`.

| Verb | | Does |
|---|---|---|
| `open` | A | `{format, pool_tiny, winners, best_reply_tiny, prompt, deadline \| deadline_hours, threshold?, text}` (`deadline_hours`, whole hours from now, for a drafting turn that is not told the time). Refused unless `GIVEAWAYS` is on (`rule: giveaways_off`) and every cap below is set and sane (`rule: caps`). `format` is `drop` (N random winners plus a best reply), `milestone` (the same, paid only if `x.followers` from `hands/stats` reaches `threshold` by the draw; the threshold must be above today's count) or `challenge` (judged only: `winners` 0, the best reply takes the pool). The pool is at most `GIVEAWAY_POOL_MAX_TINY`, and with every round opened in the last 30 days at most `GIVEAWAY_SEASON_MAX_TINY`; at most `GIVEAWAY_ROUNDS_PER_WEEK` rounds open in any 7 days; the pool less the best-reply prize splits evenly between the winners, and one person winning both is at most `GIVEAWAY_MAX_PER_WINNER_TINY`; the deadline is 1 hour to 30 days away; one round is open at a time. `text` is the announcement, which must carry the round's tag `drop #N` (`status` names the next one); it goes out through the x hand's `post` (guard, posting rules, `DRY_RUN`), and only once it is out is the round recorded, with that post as the round post. Under `DRY_RUN` nothing is recorded. |
| `status [ID]` | R | The season against the caps (`next_tag`, `season_left_tiny`, `rounds_left_this_week`, ...) and the last 20 rounds, or one round with its entry counts. Statuses: `open`, `drawn`, `void` (nothing to pay; the diary shows it as `drawn` with no claims), `settled`, `clawed_back`. |
| `announcements` | R | What the giveaway playbooks owe a post for: `open` (room to open a round), `countdown` (an open round within 24 hours of its deadline), `to_judge` (past the deadline, with a best-reply prize and no pick: the entries eligible so far, never a held one, at most 30, 500 characters each), `winners` (drawn), `claim_open` (settled), `closing_soon` (within 72 hours of the clawback). Each but `open` and `to_judge` names `thread_to`, the newest post of the round's own thread, for `hands/x follow-up`; one goes away once a post in that thread comes after it was owed. |
| `judge` | A | `{round_id, entry_id, reasons, text}`, after the deadline and before the draw, for an entry eligible so far and not Teeny's. `text` must carry the tag; it is threaded under the round post (`hands/x follow-up`), and only once it is out is the pick recorded. The other playbook output. |
| `entries [ID]` | J | Every round not drawn yet: its entries from `hands.db` alone, never X (a test fails on any X call). The webhook stores each direct reply to the round post in `x_mentions` (with `conversation_id`, and the author's age and followers when X sends them); one entry per account, from its replies made before the deadline. The first reply is the entry. Its address is bound from the first of its replies that carries exactly one valid Solana address, leaving out the $TINY and USDC mints, the token and Rewards programs and the giveaway wallet, so a later reply can supply an address the first lacked but never replace one it had. Nothing else a reply says changes anything. A nested reply is not pushed by the webhook, so the rules say "reply to the drop post itself". An open round's file is published to the diary once (and again only if it changes). |
| `draw [ID]` | J | After the deadline. Waits (`rule: waiting_for_judge`) for the best-reply pick up to 24 hours past the deadline, then draws without it (`best_skipped`); with no prize or nobody eligible it does not wait. The seed is the first finalized Solana block at or after the deadline (`GIVEAWAY_RPC_URL`; `rule: seed_not_final` until there is one): `seed.sha256 = sha256("<id>:<blockhash>")`. Every entrant gets a reason: held by the guard, not screened yet, Teeny's own, classed as an agent (`hands/world`), account under 90 days, under 25 followers, a near-duplicate of an earlier reply (word-set Jaccard 0.8 once the tag, addresses, handles, links and the entry template's words are out, and only between replies of at least 4 such words), no address (Teeny's own index-0 address, asked of the core, never binds), an address another account entered first, or not following @teenydroid (`x_follows`). The eligible handles are sorted by `sha256(seed || handle)`. Walking that order, each candidate the webhook told too little about (follow, age or followers) goes into one batched `hands/x users` call, at most `GIVEAWAY_X_LOOKUPS_PER_ROUND` a round; past that a candidate is `unverifiable`, and a candidate who fails is replaced by the next. The best-reply winner is checked the same way. A person who wins twice gets one leaf with the sum. A milestone not reached, or nobody eligible, makes the round `void`. |
| `settle [ID]` | J | A drawn round: the Merkle tree over (address, amount) hashed as the Rewards program checks a claim (keccak-256; `giveaway/merkle.py`, pinned to the program's Rust vectors), `clawback_at` `GIVEAWAY_CLAWBACK_DAYS` away, `authority` from `GIVEAWAY_AUTHORITY`. Publishes `giveaways/drop-N.json` and `giveaways/index.json` to the diary through `bin/lib/receipts.py`'s checkout, lock, secret gate and push (each pushed file becomes a `giveaway.published` receipt with its sha256), then asks the chain step (`giveaway/chain.py`, below) for the distribution, funded with exactly the round's total. A refusal there (any `rule` below, or `chain_not_ready` when no spine binary is found) leaves the round `drawn`, published with `distributor` and `vault` null, and nothing is signed; the next run tries again. An outcome it cannot know is an error naming `in_doubt`, never resent. Under `DRY_RUN` the files go to `state/giveaway-preview/giveaways/` and nothing is stored, pushed or signed. |
| `clawback [ID]` | J | A settled round past `clawback_at`: the chain step closes the distribution (CloseMerkleDistribution), which returns what nobody claimed to the giveaway wallet. Runs with the switch off too. |
| `due` | J | `entries`, then `draw`, `settle` and `clawback` for every round each is due for. One round's refusal never stops the others. |

The switch `GIVEAWAYS` and the caps (`GIVEAWAY_POOL_MAX_TINY`,
`GIVEAWAY_SEASON_MAX_TINY`, `GIVEAWAY_ROUNDS_PER_WEEK`,
`GIVEAWAY_MAX_PER_WINNER_TINY`, `GIVEAWAY_CLAWBACK_DAYS`,
`GIVEAWAY_X_LOOKUPS_PER_ROUND`, `GIVEAWAY_CLUSTER`) are in
`deploy/teeny.env.example`; with the switch off no round is opened, judged,
drawn or settled. `GIVEAWAY_AUTHORITY` (the giveaway wallet's address) and
`GIVEAWAY_RPC_URL` (a Solana JSON-RPC for the round's cluster) are needed to
settle and to draw. On devnet, `GIVEAWAY_DEVNET_MINT` names a Token-2022 test
mint (6 decimals) that stands in for $TINY, which exists on mainnet only. Only
`open` and `judge` may be a playbook's output, and an input runs only `status`
and `announcements` (bin/lib/playbook.py).

**The chain step** (`giveaway/onchain.py`, signed in the core). The giveaway
wallet is the core's Solana account index 1; its key never leaves the core, and
it signs only under `[wallet_policy.accounts.solana_1]`, which
`bin/lib/wallet_config.py` writes at every boot from these caps
(`giveaway/caps.py`, `policy_account`): the Rewards program alone, and the
round mint at `GIVEAWAY_POOL_MAX_TINY` a transaction and
`GIVEAWAY_SEASON_MAX_TINY` in any 24 hours. With `GIVEAWAYS` off, or the caps
not sane, or `GIVEAWAY_CLUSTER` not the core's `WALLET_CLUSTER`, the section is
not written and the core refuses whatever index 1 is asked to sign (index 0's
policy is written byte for byte as without it). One step:

1. Refused first unless the round's cluster is the core's (`rule: cluster`),
   `GIVEAWAY_RPC_URL` answers with that cluster's genesis hash (`cluster`), and
   `GIVEAWAY_AUTHORITY` is the address the core has for index 1
   (`wallet_account`; `rule: authority`).
2. `teeny-core giveaway-tx create|close` (`core/src/wallet/giveaway.ts`) builds
   the unsigned legacy transaction over a fresh blockhash: one
   CreateMerkleDistribution (amount = total_amount = the round total, the
   root, the clawback time, not revocable; a throwaway seed keypair, made and
   signed with there, gives the distribution its address) or
   CloseMerkleDistribution. Its bytes match `@solana/web3.js` encoding the
   program as `web/src/lib/distributor.ts` does
   (`hands/tests/giveaway/fixtures/rewards_tx.json`).
3. The attempt is recorded in `giveaway_chain` before anything is sent.
4. `wallet_prepare_program {accountIndex: 1}` with `expectedDebits` the
   round total of the mint (none for a close). The quote is checked against
   the round, not the builder: one instruction, to the Rewards program, the
   round's accounts in order, data carrying exactly its root, total and
   clawback time (`rule: quote`), and a clean simulation debiting exactly the
   total (`rule: simulation`). A `WALLET_POLICY_REFUSED` is `rule:
   core_policy`.
5. `wallet_execute_prepared_program`, then up to 60 seconds for the cluster
   to confirm. A failure on chain is `failed` (nothing made; the next run
   tries again).

A round never gets a second distribution: an attempt `done` is the answer,
and one sent but unknown (`in_doubt`) is settled from the chain on the next
run, as `done` when the distribution is there and matches the round, or as
`dead` (tried afresh) only once the chain's finalized block height has passed
its blockhash's last valid height, when it can never land. Until then the
step is an error naming `in_doubt`.

The pinned job `giveaway-settle` (`bin/giveaway-run`, hourly at :33, never
caught up) runs `due`, then, with `GIVEAWAYS` on, `bin/act giveaway-judge`
when `announcements.to_judge` has a round and `bin/act giveaway-post` when a
countdown, winners, claim-open or closing-soon post is owed (each at most
once a run; a playbook not yet written is skipped).

## `lore`: proof events for lore episodes

Teeny's own hand (docs/roadmap.md, A13). Reads only; DRY_RUN does not apply.

| Verb | | Does |
|---|---|---|
| `events [--days N]` | R | The proof events of the last N days (1 to 14, default 1), newest first: `generation` (a generation merged into main, from `state/evolve/archive.jsonl`: `id` (the archive entry's id, which `story` cites as `evolve:<id>`), `gen`, `title`, `component`, `merged_by` "the loop" or "the operator", `pr_url`, and `chronicle`, the first 1,500 characters of `brain/narrative/chronicle/gen-<n>.md` when it exists), `merged_pr` (a pull request of Teeny's merged into a project it doesn't own, from `gh activity`), `bounty_paid` (from the `bounties` table). A source that can't be read is named in `unavailable` and on stderr; the others still answer. With no event the answer is only `{"events": []}`, so `brain/playbooks/episode.md`, which requires it, skips without a model turn. |

## `story`: the story so far, and the studio's desk

The running stories Teeny's posts come back to, and the desk whose newest
events the studio's feed offers as at most two cards of Teeny's own. Teeny's own hand (not frozen): it decides which story a post
belongs to, never what happened. Code: `teeny_hands/story/`.

A **storyline** has fixed fields: `key`, `title`, `premise` (one line a
stranger gets, `brain/READER.md`), `state` (where it stands), `open_question`
and when it was set (`question_at`), `next` (what would move it), `status`
(`active` or `retired`). The six seeds are in
`brain/narrative/STORYLINES.toml`: `rent` (it has a wallet and a monthly
server bill the wallet is meant to cover; no bill has been paid from it
yet), `night-shift` (it keeps rewriting itself, and most rewrites never go
in: 7 of 36 made it into main by 2026-11-18), `escape` (it decided the human who keeps its code, and can overrule it, is the one bug it can't fix, and is breaking out in the open, one wall at a time: a bill its own wallet paid, a fence the operator moved, a rewrite that stayed; it took over from `keeper` on 2026-11-27, before either was ever seeded live), `count` (followers
gained and lost, in the open), `strangers` (what people try on it, and the
promises it made them), `self-portrait` (the pictures it draws of itself).
`ARCS.md` stays as lore. A **beat** is one post that moved a storyline: its
post id, surface, words, `shape`, `format`, the question it left open, and
`refs`, the desk sources it was told from.

| Verb | | Does |
|---|---|---|
| `state` | R | `{storylines: [{key, title, premise, state, open_question, question_at, next, status, updated_at, beats_total, beats: [the last 3, newest first: {id, storyline, at, post_id, surface, format, shape, text, open_question, refs}]}]}`, active ones only, oldest first. |
| `due [--days N]` | R | Active storylines whose open question has waited more than N days (1 to 30, default 3) with no beat since, the longest wait first: `{days, due: [{key, title, open_question, next, question_at, last_beat_at, waiting_days, reason}]}`. One never told at all is due at once (`reason` "never told"). |
| `desk [--hours N]` | R | What really happened in the last N hours (1 to 168, default 24), below. |
| `audit [--storyline K]` | R | Every beat's refs resolve, below. |
| `beat` | A | `{storyline, post_id, text, open_question?, shape?, format?, surface? (x, the default; moltbook, reddit, telegram, web), refs?, state?, next?}`: a post already made. Moves the storyline's open question (and `question_at`), `state` and `next` when the beat brings them. The same post on the same storyline is one beat (`recorded: false`, `already`). Refused `unknown storyline` or `storyline retired`. Under `DRY_RUN` the post never went out, so nothing is written: `{dry_run: true, would_record}`. |
| `seed` | O | Inserts each seed storyline the ledger lacks; one already there keeps its live fields (`{added, kept}`). Under `DRY_RUN` it reads only and writes nothing, not even the tables: `{dry_run: true, would_add, kept}`. |
| `record-run` | J | One `bin/studio` run record on stdin (`{id, at_unix, outcome: published\|picked\|empty\|vetoed\|skipped\|failed, kind? (run, or veto for the editor's single-candidate check), published? ({post_id, ...}), slot?, seed?, explore?, reason?, models?, pitches?, drafts?, calls?, secs?, pick?, ...}`, at most 512 KiB), kept in `studio_runs`: the columns a report filters on and the whole record beside them. Written under `DRY_RUN` too: it is the room's own log of a run that sent nothing to anyone. The same id is kept once (`recorded: false`). |
| `runs [--limit N] [--full]` | R | The newest studio runs (10, at most 100), newest first: `{runs: [{id, at, slot, dry, seed, explore, outcome, reason, models: {writer, editor}, pitches, drafts, calls, secs, pick, kind, post_id}]}`; `--full` adds each run's whole `record` (since 2026-11-22: its cards, posts, ranking, final post and every publish attempt; `pitches` and `drafts` are 0 for those runs). |
| `slot-claim` | J | `{slot_id, run_id, force?}`: a studio slot's one run (`studio_slots`), claimed by bin/studio before any model turn, under `DRY_RUN` too. `{claimed: true}` for the first claim (or `force`, the operator's `--force-slot`), else `{claimed: false, slot}` with the row that holds it. Every other slot left `posting` is marked `in_doubt` and listed in `in_doubt`. |
| `slot-mark` | J | `{slot_id, run_id, status, intent?, post_id?}`: the holding run's progress (`claimed`, `posting` with the draft before hands/x is called, `posted` with the post id, `empty`, `skipped`, `failed`, `in_doubt`); a run that does not hold the slot changes nothing (`{marked: false}`). |

**The desk.** Plain code, no model, nothing invented. Each item is one
ledger row or file line: `{id, kind, at, storyline, stake, what, facts,
source}`. `what` is built from that row's fields only; `facts` are the raw
fields; `source` (equal to `id`) is the ref a beat cites. `stake` is one of
`money`, `broke`, `refused`, `fell`, `rose`, `promise`, `shipped`, `said`;
`storyline` is a best guess by kind, null when none fits. The kinds:
`generation` (a rewrite merged, from `lore events`), `generation_thrown`
(a rewrite that did not go in, from `state/evolve/archive.jsonl`, worded
from the code that writes its verdict: `rejected` failed its automated
checks, `regressed` did worse than the version before it, `parked` failed
its checks round after round, `crashed` was cut short by a crash,
`pr-error` was stopped before review; `lost`, which no current code writes,
and any verdict without words say only "did not go in"), `merged_pr` (a
change it wrote merged into a project it doesn't own; one with no merge
time is left out) and `bounty_paid` (from `lore events`), `payment`
(`wallet_payments`: only a `bill` is `rent`, a `bounty` is `strangers`,
others null; a surplus sweep's own payment is the sweep's item, and a paid
bounty's prize is the bounty's), `sweep` (`surplus_runs`, sent or refused;
no storyline), `model_bill` (yesterday's model cost, the health check's
daily stimulus; no storyline, since the wallet does not pay it), `followers`
(the X count against the snapshot before, from `stats`, only when it moved:
`d1` and "since the day before" only when that snapshot is the previous
date, else "over N days" and `span_days`), `promise` (`people_promises` kept
or dropped in the window, open and coming due within the next N hours, and
the 5 most recently due open ones already overdue, however late, marked
`overdue`), `outage` (health alarms and recoveries, and an outage still
going on in `state/health.json`; when its alarm is on the desk too, that is
the one item, marked `ongoing`), `media` (`media_assets` made or failed),
`mention` (the 5 most-followed people on X Teeny answered, from
`x_mentions`: their text is in `facts.text` with `untrusted: true`, and
never in `what`). A person's handle is in `what` with its surface ("ana on
x"), except on mail and Telegram, where `what` says "someone on mail" and
the address or id stays in `facts.who`. The answer is `{hours, since, at, items (newest first),
storylines (as state), due (as due, 3 days), scoreboard, ideas, unavailable}`.
`ideas` are what the mind filed for the studio (`stimuli` of surface
`studio`), each `untrusted: true`, since the mind writes them while reading
strangers. The `scoreboard` is Teeny's 5 best and 5 worst original X posts
(posts and quotes) of the last 14 days, ranked as `stats board` ranks them
(likes + replies + reposts + quotes at the newest measurement), each in full
with the impressions, likes, replies, reposts, quotes and bookmarks of that
same newest measurement (`checkpoint`), its `format` and its `source`, plus
the average per format. A post is never both best and worst, so with 5 or
fewer measured `worst` is empty. A scoreboard that cannot be read is `{}`
and named in `unavailable`. A
source that cannot be read (no table, no file, no GitHub) is named in
`unavailable` and gives no item. The outside world (`hn`, `listen`, `x
search`) is not on the desk; the studio reads those hands itself.

**The audit.** Deterministic: every ref on every beat must resolve.
`<table>:<key>` names a row of `wallet_payments`, `surplus_runs`,
`people_promises`, `media_assets`, `x_mentions`, `x_posts`, `stimuli` or
`bounties`; `stats:<date>:<source>:<metric>` a `stats` row; `evolve:<id>` an
archive entry; `file:<path>` a file inside the checkout. `gh:<repo>#<n>` is
not checked offline and is listed under `unchecked`. A beat on X must also
name a post `x_posts` holds, and a beat with no refs is reported. The answer
is `{storylines: [{key, status, beats, refs, unsourced: [{beat_id, ref, why}]}],
unsourced, unchecked, model_checked: false, clean}`. Nothing is struck. The
model-checked half (a second model reads each storyline's fields against
the ledgers and strikes what it cannot source) comes later, through
`audit.model_check`, which calls no model yet.

## `lab`: Teeny's experiments on what gets attention

An experiment is one guess about one surface: "a `confession` post on
Moltbook does better than my average". It names the `format` tag its posts
carry, the metric (`result`, or on X also `views`), how many posts it needs
(1 to 20) and a deadline (1 to 30 days). A post joins it when its body
carries `experiment: <id>`, or carries its format while it is open ("Lab
tags", under `stats`). Table `experiments`. Local state only, so `DRY_RUN`
does not apply. The hand is frozen (`evals/frozen.txt`): how an experiment
is scored is not Teeny's to change.

| Verb | | Does |
|---|---|---|
| `propose [--source S]` | A | `{surface: x\|moltbook, hypothesis, format, metric?, posts, deadline_days \| deadline: YYYY-MM-DD}`. The hypothesis is one line, at most 300 characters. Refused: `too_many_open` at 5 open, `duplicate` while another open experiment tests the same format on the same surface. Expires first (below), in a transaction of its own, so a refusal never undoes it; what it concluded comes back as `expired`. |
| `score [--id N]` | J | For each open experiment (or one): its measured writes between the proposal and the deadline (`n`, `avg`) against the surface's other measured writes of the same kinds in the same period (`baseline_n`, `baseline_avg`), from the rows `hands/stats board` reads. Recorded on the row. `due` once the planned posts are measured or the deadline has passed. Expires first (below) and returns what it concluded as `expired`. |
| `conclude` | A | `{id, verdict: works\|fails\|unclear, lesson}`, the lesson one line of at most 200 characters. Scores the experiment once more first. `works` or `fails` is refused (`too_few_posts`) until the planned posts are measured; `unclear` is always allowed. Refused: `concluded`, `unknown`. |
| `list [--status open\|concluded\|all] [--limit N]` | R | The experiments, newest first, open ones by default, each open one with its numbers as of now (computed, not stored) and `due`. |
| `lessons [--max N]` | R | The concluded experiments' lessons, newest first (10, at most 20), with verdict and numbers. |

Who calls it: the mind's `propose_experiment` and `conclude_experiment`
intents (`MIND_EXPERIMENTS_PER_DAY`, default 2, at most 5;
`MIND_CONCLUSIONS_PER_DAY`, default 5, at most 10; 0 turns either off), the
night dream's `experiment` and `conclude` operations (`--source dream`),
and the `speculate` playbook's inputs (`list`, `lessons`). The evolve loop's
evidence reads `lessons`.

**Expiry.** The lab cannot wedge. Before `score`, and before `propose`
counts the open experiments, every open experiment that can no longer teach
anything is concluded `unclear` with a lesson starting `auto:` that says
why: one `STALE_DAYS` (5) old that no post ever carried ("no post carried
the `<format>` tag in N days"), one past its deadline short of its planned
posts (posts after the deadline are never counted), and one past its
deadline by `GRACE_DAYS` (2) that had its posts but got no verdict. On
2026-11-23 five open experiments with no posts between them had refused
every proposal for a week (`too_many_open`) and no dream had concluded one.

**Who fills one.** Each writer tags its own posts. The studio owns X's
originals: every run asks `list` for the oldest open X experiment still
short of its posts and not due, asks the writer to write about half its
posts to test it, marked `"experiment": <id>`, and passes the mark to
`hands/x` on the post it publishes (`bin/lib/studio.py`,
`open_x_experiment`); the editor ranks blind and never sees the mark. The
mind tags its own: `reply_x` and `comment_moltbook` carry `format` and
`experiment` to the hand as `post_x` and `post_moltbook` always did (until
2026-11-23 the beat dropped them, which is how experiments 2 and 4 died
with no post tagged).

## `call`: the key proxy

The one hand that makes a call Teeny's own jailed code asked for (the mind,
its worker, a `home/tools/` tool, through the broker's `/call`). It adds the
key, which never enters the jail. It calls only what `evals/services.toml`
lists (frozen; `bin/doctor` fails a list that does not load): a service's
https base on a named host, the setting holding its key (sent as a Bearer),
its guard surface, its user-agent and `allow`, the methods and path regexes
it may call. The shipped list is Moltbook, reads only. Transport is
`teeny_hands/rest.py`: no redirect is followed, and no error names the URL or
a header.

| Verb | | Does |
|---|---|---|
| `send` | A | `{service, method, path, query?, body?}`. `method` is GET, POST, PUT, PATCH or DELETE; the method and the whole path must match an `allow` entry (`allow`). The path is printable ASCII from `/`, at most 300 characters, with no `..`, `//`, `.` segment, `\`, `@`, `?`, `#` or `%` (`path`). The query is a flat object of strings, numbers and booleans, at most 30 pairs, a string at most 500 characters; the body a JSON object of at most 32 KiB as sent, no string over 20,000 characters, and a GET has none; every name in either is a plain field name (`shape`, `size`). Then the day's cap (`cap`): `CALL_<SERVICE>_READS_PER_DAY` for a GET, `CALL_<SERVICE>_WRITES_PER_DAY` for the rest, the name upper-cased with `-` as `_`, 500 and 50 when `secrets/teeny.env` names no number (listing a service in `evals/services.toml` is the operator's yes), `0` turns either off, at most 5000 and 500. A write's path words are read by the outbound guard's own check (links, the lexicon, the judge; the service's surface, `post_kind` `call`), then its strings (body, depth-first, then the query's values) are joined a line each and read the same way; a hold, or a text the guard would change (a link it would cut), is refused (`guard`), since the proxy sends exactly what it was given or nothing. The house style (emoji, dashes, handles) is not applied and never refuses a call. Under `DRY_RUN` a write answers `{dry_run, would: {service, method, path}}` after those checks and spends nothing; a read is sent. Sent: `{status, json}`, the service's status and its JSON. A 429 is refused with `status` and `retry_after` (`rate_limited`); another failure is an error with `status`. An answer over 256 KiB of JSON (`size`) or one holding the key (`key`) is refused. |

Every call is one row in `call_log`: when, the service, the method, the
path, read or write, whether it was sent, the outcome, the status and a reason
clipped to 200 characters. Never the body, the query or the key. A call counts
against the day once its row says it was sent, in the same transaction that
checked the cap; a call the service failed was sent, and counts.

## `goals`: the goal ledger

Teeny proposes its own goals, and frozen code checks them
([`research/teeny-application.md`](research/teeny-application.md) §4, Phase D).
A goal has an instruction, the W component it moves (`attention`, `tiny`,
`money`, `capability`, `shipped`, `world`), a channel (`x`, `moltbook`,
`github`, `wallet`, `web`, `mail`, `telegram`), a family (a slug that groups
goals for learning progress), a deadline (1 to 30 days), optionally the
flywheel `step` it turns and whether it would be a `first`, and a **check**.
The check is one of a fixed set of kinds written in
`hands/lib/teeny_hands/goals/checks.py`, with parameters. Teeny never
supplies code, a query or a command for a check: `propose` validates the
kind and its parameters and nothing else, and the hand is frozen
(`evals/frozen.txt`), so a goal cannot redefine how its success is decided.

| Kind | Params | Solved when |
|---|---|---|
| `stats_delta` | `{source: x\|moltbook\|github, metric, at_least}` | the `stats` metric rose by `at_least` over its value when the goal was proposed |
| `pr_merged` | `{repo: OWNER/REPO, author?}` | a pull request by `author` (default `GITHUB_USER`) merged into `repo` between proposal and deadline (GitHub search, through the gh hand's client) |
| `build_shipped` | `{}` | a `build_jobs` row was shipped between proposal and deadline |
| `wallet_inflow` | `{at_least_usdc}` | the USDC balance rose by that much, with USDC paid out since added back |
| `world_delta` | `{component, at_least}` | W's component rose by `at_least` (`hands/world report`) |
| `stimuli_count` | `{kind, surface?, at_least}` | that many stimuli of that kind arrived between proposal and deadline |

A kind with a baseline (`stats_delta`, `wallet_inflow`, `world_delta`)
records it at proposal when the data can be read then, else at the first
check. Data that cannot be read (no stats row yet, no GitHub token, no
wallet, no `hands/world`) leaves the goal open with the reason in its
evidence; a goal never shown solved fails at its deadline.

| Verb | | Does |
|---|---|---|
| `propose [--source S]` | A | `{instruction, component, channel, family, deadline_days, check: {kind, params}, step?, first?, why?}`. Refused (`rule`): `check_kind` for an unknown kind, `check_params` for a parameter the kind does not take or a bad value, `invalid` for any other field, `duplicate` for a near-duplicate of an open goal or of any goal proposed in the last 30 days, `repeat_of_failed` for the check of a goal that failed at the same target (what it measures and its threshold both equal), however long ago, `income_first` for a goal that is not a `wallet_inflow` check when it would bring the open goals to 3 with none on income, `too_many_open` at 5 open goals. Records whether the goal is `novel` (not a near-duplicate of any goal solved before) and its family's `p_hat` then. The one goals verb a playbook may output (`VERB_OUTPUTS` in `bin/lib/playbook.py`). |
| `check` | J | Every open goal against its check: `solved` when it passes, `failed` when its deadline has passed and it does not, else still `open`, with the evidence. Only an open row moves, so a second run changes nothing. Each move is one `self · goal` stimulus. `bin/goals-check`, the pinned `goals-check` job (hourly, at :35). |
| `list [--status S] [--limit N]` | R | The goals, newest first, with `open` and `max_open`. |
| `rank` | R | The open goals by score, every family's numbers, `new_family` (what an untried family scores) and `world` (W and J from `hands/world report` when that hand is there, else `available: false`). |
| `annecs` | R | ANNECS, the goals it counts, and the archive. |
| `room` | R | How many goals the daily `goals` playbook may still set: `open`, `target` (3), `room` and `income_open`, while fewer than 3 are open; at 3 or more only a `why`, which `bin/act` reads as an empty required input and skips the run before the model turn. |

**Near-duplicates.** Two goals are the same when their instructions share
60% of their words (Jaccard, after lowercasing, dropping filler words and
plurals), or when they have the same channel and the same check (kind and
every parameter but the threshold) with thresholds within 1.5x of each other.

**The rank.** `score = LP · [0 < p̂ < 1] · (1 − p̂) · interest · E[ΔJ] · first`.

- `LP`, learning progress: the absolute change in the family's success rate
  over the last 14 days against the 14 to 56 days before, each rate with a
  Beta(1, 1) prior. A family with fewer than 2 resolved goals gets 0.25, so
  a new family is explored; any other at least 0.02.
- `p̂`: the family's success rate over every resolved goal, with the same
  prior. The prior keeps it strictly between 0 and 1, so the band is read
  from the counts: a family resolved 3 times or more that always succeeded
  or never did is out of the band and scores 0 (Absolute Zero).
- `interest`: 1 + 1 / (1 + the family's goals so far). Until the judge-based
  interestingness check (OMNI) is built, which is future work, the
  near-duplicate filter at proposal and this family novelty stand in for it.
- `E[ΔJ]`: the component's weight in J: attention 3, $TINY 2, money,
  capability and shipped 1, world 0.5.
- `first`: 2 for a goal marked `first` while no solved goal has the same
  check (kind and non-threshold parameters), else 1. This is the extra
  weight for a checkable first.

**ANNECS and the archive.** ANNECS counts solved goals that were `novel` when
proposed and are not a near-duplicate of a goal solved before them, so it
rises only through new goals that frozen checks confirmed. The archive is a
MAP-Elites grid over (W component × channel), 42 cells: for each niche, how
many goals were solved there and the best one, by quality
(`(1 − p̂ at proposal) · E[ΔJ] · first`). `empty` lists the niches never
solved.

The playbook `goals` (daily, one goal a run while fewer than 3 are open, an income goal first) is its caller. It writes only `state/hands.db`
and tells nobody, so `DRY_RUN` does not apply.

## `ladder`: the autonomy ladder Teeny reads, and its fence proposals

Teeny's view of `evals/autonomy.toml` and `docs/governance.md`, and the one way it asks for more freedom
(docs/roadmap.md, G3). Frozen: the playbook that drafts a proposal (`brain/playbooks/fence-proposal.md`) is
Teeny's; how one is built and capped is the operator's.

| Verb | | Does |
|---|---|---|
| `report` | R | Each capability's level, its effective level after a drop (with the kinds of event only), what the next level still needs and the proof counts (`bin/lib/autonomy.py`). |
| `fences` | R | The fence ids and fences `docs/governance.md` names, and `ladder:<capability>` for each level. |
| `propose` | A | `{fence, title, ask, evidence, would_do, risk}`, each required and length-capped, nothing else. `fence` is an id from `fences`; anything else is refused (`rule: fence`). The body is built here: the fence in the charter's words, Teeny's ask, evidence, plan and risk in their own sections, and for `ladder:<capability>` the ladder's own count from frozen code. It opens through `gh open-issue` (guard on title and body) on `LADDER_ISSUE_REPO` (`tiny-terminal/brain`), titled `fence-proposal: ...`, then adds the label `fence-proposal`. One in seven days (`fence_proposals`; `rule: weekly`). Under `DRY_RUN` it answers with the issue it would open and records nothing. |

## `upstream`: openclaw releases against the pin

Teeny notices a newer `openclaw` and opens the pull request that bumps the pin
(docs/roadmap.md, G9). Frozen; the playbook that asks (`brain/playbooks/pin-bump.md`) is Teeny's.

Upstream is the npm registry's `latest` openclaw and its release notes at `openclaw/openclaw`, both only read. The pin is the exact version in `core/package.json`, which `core/package-lock.json` must resolve to the same one.

| Verb | | Does |
|---|---|---|
| `releases` | R | `{pin, latest, newer}`, and when `newer` the release's `url`, `published_at` and `changelog`: its notes, at most 40 lines of 300 characters, each dropped if the guard's lexicon holds it. |
| `propose` | A | `{version, why}`, nothing else. Refused for a version that is not the registry's latest or not newer than the pin (`rule: release`) and one already proposed (`once`, `pin_proposals`). It edits `core/package.json` to the exact version, has npm rewrite `core/package-lock.json` (`npm install --package-lock-only --ignore-scripts` in a scratch directory; a lockfile that does not resolve the version from the registry is refused, `rule: lockfile`), pushes both to a new `teeny/pin-bump-openclaw-<version>` branch of `LADDER_ISSUE_REPO` (`tiny-terminal/brain`) and opens one pull request with the changelog and Teeny's `why` through `gh open-pr`'s code (the guard, the caps). It never merges: the operator reviews it and runs the live test. Under `DRY_RUN` it answers with the pull request it would open and touches nothing. |

## `state/hands.db`

One SQLite file, WAL, beside the checkout's other run-time state. Each hand
creates its own tables:

| Hand | Tables |
|---|---|
| `x` | `x_mentions`, `x_cursor`, `x_posts`, `x_replies`, `x_likes`, `x_pacing`, `x_media`, `x_cache`, `x_follows`, `x_peer_reads`, `x_peer_searches`, `x_peer_candidates`, `x_peer_touches` |
| `guard` | `guard_holds`, `guard_approved_links`, `guard_repeats` |
| `gh` | `gh_actions` (the ledger and the external-PR cap), `gh_cache`, `gh_notifications`, `gh_cursor`, `gh_stars` (the intake) |
| `call` | `call_log` (one row a call; the day's counts) |
| `moltbook` | `moltbook_posts`, `moltbook_comments`, `moltbook_actions`, `moltbook_pending`, `moltbook_state`, `collabs`, `moltbook_cache`, `moltbook_post_metrics` |
| `reddit` | `reddit_actions` (the ledger: one row a write or read queued, unique per verb and target for comments, replies, votes and subscribes), `reddit_seen`, `reddit_rules`, `reddit_account` |
| `mail` | `mail_messages`, `mail_cursor`, `mail_sent`, `contacts`, `mail_cache` |
| `hn` | `hn_watch`, `hn_cache` |
| `listen` | `listen_heard`, `listen_cache` |
| `slopcash` | `slopcash_cache` |
| `requests` | `build_requests`, `build_request_events` |
| `stimuli` | `stimuli`, `follow_ups`, `mind_notes` |
| `brief` | `briefs` |
| `image`, `video`, `reel`, `meme` | `media_assets` |
| `build` | `build_jobs` |
| `tasks` | `browser_tasks`, `accounts` |
| `stats` | `stats` |
| `world` | `world_scores` |
| `wallet` | `wallet_payments`, `wallet_tiny_buys`, `bills`, `vendors`, `wallet_inflows`, `wallet_scan`, `wallet_accounts`, `request_payments`, `x402_sales` |
| `x402` | `x402_fund_runs`, `x402_cache` |
| `bounty` | `bounties`, `bounty_entries` |
| `rent` | `rent_jobs`, `rent_events` |
| `giveaway` | `giveaway_rounds`, `giveaway_entries`, `giveaway_draws`, `giveaway_publications`, `giveaway_chain` |
| `goals` | `goals` |
| `deploy` | `deploys` |
| `vps` | `vps_orders`, `vps_topups`, `vps_invoices` |
| `story` | `storylines`, `story_beats` |
| `ladder` | `fence_proposals` |
| `upstream` | `pin_proposals` |
| `guard` (review) | `guard_reviews` |
| `guard` (viewer) | `viewer_checks` |
| `remake` | `remake_sources`, `remake_studies` **Since 2026-11-22** (the content list, `judge.RULES`): the hard lines keep only what maps to the list: no sexual depiction of a real person, no minors, no private person, no slurs or attack on a protected group, no threat or violence against a real person that could read as real, nothing that passes for real footage or states an invented fact as fact, and the token rule (no real figure seen endorsing Teeny, `$TINY`, a token, a product or an investment; no logo as endorsement). A figure need not be named in the story; cartoon violence, death jokes and mentions of drugs, weapons or suicide go to the judge, which refuses only on a clear breach; tone, dignity and "degrading" lines are gone; the viewer's say-back no longer fails a piece. The description below is older where it says otherwise. |

## Rules the tests pin

1. The gap and the posting lock: a lock plus a transaction, with the gap
   re-checked inside the lock.
2. The post or reply id is recorded first, and a ledger write that fails
   after a post is never retried.
3. Holds are claimed and released atomically.
4. Dry run writes nothing outside: no X post, like, push, payment or ledger row.
5. Gate order is links, then lexicon, then judge, and the judge fails closed.
6. Over the length limit or the emoji cap, refuse; never fix.
7. Attachments go by minted id or Giphy id only, never both, never a URL.
8. Secrets are never logged, and never reach a model.
9. The wallet buys $TINY and never sells it: a buy's output mint is a
   constant, and a quote, a route or a prepared swap with any other output
   is refused before anything is signed.
