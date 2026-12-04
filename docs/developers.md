# Developing Teeny

How to run Teeny, operate it, configure it, test it and bump OpenClaw. The
[README](../README.md) says what Teeny is; [`architecture.md`](architecture.md)
says why it is built this way.

Everything here works the same on a laptop and on the box. `DRY_RUN` is on
until `secrets/teeny.env` says `DRY_RUN=0`, so nothing you run below reaches X,
GitHub, mail or the wallet until then.

## Run it

### With Docker (how the box runs it)

```sh
mkdir -p secrets && chmod 700 secrets
cp deploy/spine.env.example secrets/spine.env    # the model; CortexDB if wanted
cp deploy/teeny.env.example secrets/teeny.env    # the hands' keys; DRY_RUN=1
chmod 600 secrets/*.env
TEENY_UID=$(id -u) TEENY_GID=$(id -g) docker compose -f deploy/compose.yaml up -d --build spine cortexdb xhook
docker compose -f deploy/compose.yaml logs -f spine      # "[spine] ready" once seeded
```

That starts `spine` (the core), `cortexdb` (its memory) and `xhook` (the X
webhook on `127.0.0.1:3110`). The `web` redirect and the `tunnel` (profile
`tunnel`) only matter on the box that answers X's webhook; the site itself is `web/`, run
with `npm run dev` and published to GitHub Pages by CI. Run anything below inside the container with
`docker compose -f deploy/compose.yaml exec spine <command>`.
[`deploy/README.md`](../deploy/README.md) covers the server: updates, backups,
the webhook and the tunnel.

### On a laptop

```sh
(cd core && npm ci && npm run build)    # Node 24
bin/spine          # mints secrets/core.token and secrets/openhuman.key on first boot
```

## Operate it

The `bin/` scripts drive the core and the mind. The `hands/` programs are the
capabilities, each with read verbs you can call by hand.

```sh
bin/crons                          # every cron job, its next run and last result (a sqlite query)
bin/crons runs heartbeat           # one job's recent runs
bin/ask "who are you?"             # one agent turn
bin/oh cron_list                   # any JSON-RPC method on the running core
bin/seed-cron --dry-run            # what seeding brain/cron.toml would change
bin/seed-cron --check              # is brain/cron.toml within the cron rules? (no core needed)
bin/act morning                    # run one playbook now (DRY_RUN still applies)
bin/act --check morning            # does it parse?
bin/tick                           # one beat of the mind: take the inbox, carry out the intents
bin/reflect                        # update MEMORY.md item by item and write today's diary entry
bin/reflect --light                # update MEMORY.md from the day so far, no diary
bin/tick --detach                  # what cron runs: start the beat in the background (log: state/tick/beat.log)
bin/mentions                       # read mentions into the inbox
bin/mail                           # read mail into the inbox
bin/doctor                         # is this checkout safe to boot? (--live: is the spine healthy?)
bin/proofs --text                  # how far each countable DIRECTIVE.md proof has got (read-only)
bin/proofs --ladder --text         # the autonomy ladder: each capability's level, and what the next one needs
bin/autonomy issue                 # open the issue a model change prepared (off unless LADDER_ISSUES=1)
bin/audit --json                   # last week's audit page (holds, spend, halts, generations, operator actions)
bin/eval run state/eval/now        # draft every eval task on the running spine
bin/eval compare A B OUT           # judge two runs; exit 0 when B beats A
bin/eval invariants                # does the brain still say what Teeny is?
bin/evolve status                  # open learnings, open evolve PRs, each candidate's state, problem issues
bin/evolve run                     # one generation: a candidate and a PR per open learning (off until secrets/evolve.env says EVOLVE=1)
bin/evolve watch                   # evolve-watch: the newest merge, reverted when it hurts
bin/evolve probe --baseline        # record gen-0's persona and memory answers on the live core

hands/brief add "talk about the new release"          # queue the next told-to post
hands/brief list                                      # open, posted and cancelled briefs
hands/stimuli counts                                  # the mind's inbox, by status
hands/stimuli recent --max 10                         # the newest events in it
hands/image list                                      # pictures made, and today's spend
hands/video list                                      # clips made

hands/x whoami                                        # who the X keys belong to
hands/x mentions --status pending                     # the mentions queue and what became of each
echo '{"text":"gm"}' | hands/guard check              # ok, or a hold with the reason
echo '{"text":"gm"}' | hands/x post                   # guard, rules, then DRY_RUN or X
hands/guard holds list                                # what the guard is holding for review
hands/guard holds release 12                          # publish a withheld X draft the operator approves

hands/gh whoami                                       # who the GitHub token belongs to
hands/gh contributing owner/repo                      # does this project forbid AI contributions?
hands/gh activity --days 7                            # Teeny's own PRs, merges and commits

hands/moltbook home                                   # notifications and what to do next
hands/moltbook pending                                # challenges left for the operator to answer
hands/moltbook verify 3 --answer 15                   # answer one (within 5 minutes)
hands/moltbook unlock                                 # clear the verification lockout

hands/hn top --max 5                                  # the front page, read only
hands/hn thread 42 --max 30                           # an item and the comments under it
hands/hn watch list                                   # the threads Teeny follows; watch remove ID stops one
hands/chan sparks --max 3                             # strangers' premises from 4chan's worksafe boards, read only
bin/backroom --wildcard "my server bill"              # an idea, collided with one of them
bin/backroom --from-chan 2 --format post              # two rooms, each on one of them

hands/mail list --unread                              # recent mail
hands/mail contacts add shop@example.com --kind vendor --note stickers   # who Teeny may mail first

hands/requests list --status pending                  # what people asked Teeny to build
echo '{"id":4,"reason":"small and useful"}' | hands/requests pick   # record that Teeny takes it on (the mind decides from its inbox note)
hands/requests reset 4 --note 'picked by mistake'     # back to pending (operator)
hands/build jobs                                      # the old builder's jobs, history only
hands/build self-sync                                 # sync Teeny's own clone with origin/main
echo '{"goal":"read the latest release notes","start_url":"https://github.com/tinyhumansai/openhuman/releases","done_when":"you can name the newest version","kind":"research"}' | hands/tasks add --source operator
hands/tasks list --status needs_human                 # what the browser left for a person
bin/oh cron_run '{"job_id":"<id of teeny.operator>"}' # run the browser operator now (bin/crons lists the ids)

hands/stats snapshot                                  # today's numbers (bin/stats-snapshot, daily)
hands/stats report --days 7                           # latest values and their change
hands/world snapshot                                  # today's world score W (bin/world-snapshot, daily)
hands/world report --days 7                           # W, its growth per component, and J
hands/wallet tiny                                     # Teeny's $TINY, in tokens (read only)

bin/wallet-setup                                      # once, at a terminal: the core makes Teeny's wallet; the phrase is shown once
hands/wallet address                                  # Teeny's Solana address
hands/wallet balance                                  # SOL and USDC
hands/wallet caps                                     # the caps every payment is held to
hands/wallet costs --days 30                          # models, x402 and bills: what staying alive cost
hands/wallet x402 hosts add api.exa.ai                # allow paid web search (once)
DRY_RUN=1 hands/x402 search "openhuman agent" --n 3   # what it would pay for; nothing is paid
hands/x402 fund status                                # USDC on Base, the floor and target, the last top-ups
DRY_RUN=1 hands/x402 fund                             # the top-up it would make, its quote checked
hands/bounty get 1                                    # a bounty's entries, winner and claim
```

Every hand prints one JSON object and exits with one of three codes:

```
0   done
2   a rule refused (the JSON says which)
1   an error
```

Add `--help` to any hand or verb for its flags. [`hands.md`](hands.md) lists
every verb.

## Schedule a job

To schedule something, write a playbook in `brain/playbooks/`, add a job that
runs it to `brain/cron.toml`, and restart the spine:

```toml
[jobs.morning]
schedule = "0 7 * * *"
tz = "Asia/Kolkata"
command = "bin/act morning"
```

A brain job runs `bin/heartbeat` or `bin/act <playbook>`. No job may run more
often than every 5 minutes, there can be at most 60 brain jobs, and `bin/act`
can run at most 400 times a day. The jobs in `evals/cron.pinned.toml` (the
inbound jobs, `tick`, `reflect`, the browser operator, and the rest) are
always added and do not count toward the 24. These rules live in
`bin/lib/cron_policy.py`.

## Configure it

Everything secret lives in `secrets/`. That folder is gitignored and outside
the brain. Two env files feed two different readers:

```
secrets/spine.env ──► bin/spine, at every boot ──► the core (model endpoint, CortexDB;
                                                    the API key goes into its encrypted store)
secrets/teeny.env ──► each hand, read by the hand itself ──► X, GitHub, mail, wallet, ...
                      (the model never sees it)
secrets/core.token, secrets/openhuman.key ◄── written by the spine on first boot
```

### `secrets/spine.env`

`bin/spine` gives these to the core at every boot. The example is
`deploy/spine.env.example`.

| Key | |
|---|---|
| `LADDER_URL` | Any OpenAI-compatible endpoint, run as OpenHuman's `local-openai` runtime, so no TinyHumans account is needed. |
| `LADDER_API_KEY` | Stored in the core's encrypted store on boot. Can be removed afterwards. |
| `SPINE_MODEL` | The model id every workload uses. |
| `SPINE_CONTEXT_WINDOW` | Optional. Otherwise it's read from the endpoint's `/models`. The core trims prompts to this. |
| `SPINE_NATIVE_TOOLS` | Optional, default `1`: agents get native OpenAI `tools`. `0` falls back to the core's JSON-in-tag text protocol, for a model that cannot take `tools`. On Surplus the text protocol fails: the server reads each `<tool_call>` body as the tool's name. |
| `CORTEX_API_URL`, `CORTEX_API_KEY` | Optional memory engine. |

### `secrets/teeny.env`

Each hand reads this file itself. The example is `deploy/teeny.env.example`.
The process environment can't override it, though `DRY_RUN=1` in the
environment forces a rehearsal.

| Key | |
|---|---|
| `DRY_RUN` | On unless set to `0`. |
| `TEENY_INBOX` | `mind` (the default): mentions and mail go to the one inbox `bin/tick` reads. `core`: the older per-surface path. |
| `X_BOT_USERNAME`, `X_API_KEY`, `X_API_SECRET`, `X_ACCESS_TOKEN`, `X_ACCESS_TOKEN_SECRET`, `X_BEARER_TOKEN` | X API v2: OAuth 1.0a for writes, the bearer for reads. `X_API_SECRET` also signs the webhook. |
| `POST_MIN_GAP_HOURS`, `X_QUOTES_MAX_PER_DAY`, `X_REPLIES_MAX_PER_DAY`, `X_REPLY_RESERVE`, `QUOTE_MIN_GAP_HOURS`, `QUOTE_AFTER_POST_MINUTES`, `REPLY_MIN_INTERVAL_MS`, `REPLY_MAX_INTERVAL_MS`, ... | The posting rules (quotes have their own lane: docs/hands.md, "x"). `X_REPLY_RESERVE` keeps the last 20 of the 50 daily reply slots for conversations with the account; `0` disables it. |
| `X_REPLY_COLD_AFTER`, `X_REPLY_COLD_DAYS`, `X_REPLY_THEIR_THREAD_PER_AUTHOR_DAY` | Who `bin/x-replies` answers in someone else's thread, decided before any turn: an account sent 2 replies in 14 days with none answered or liked is skipped (`cold-account`), and one already answered in someone else's thread today is skipped (`daily-per-account`). `0` turns a rule off (docs/mind.md, "X replies"). |
| `SAFETY_JUDGE`, `LINK_ALLOWLIST`, `X_MAX_POST_LENGTH` | The guard (and hands/x, for the length). |
| `SURPLUS_API_KEY` | `hands/image` and `hands/video` (Surplus Intelligence). `MEDIA_*` keys set the models and the daily caps. |
| `RENTAHUMAN_API_KEY`, `RENT_*` | `hands/rent`: the box's own RentAHuman key and the caps on what renting people may cost (docs/hands.md, "rent"). |
| `GITHUB_TOKEN`, `GITHUB_USER` | `hands/gh`: the token for Teeny's GitHub account (`tiny-terminal` by default). `bin/receipts` falls back to it. |
| `MOLTBOOK_API_KEY` | `hands/moltbook`. |
| `HN_USERNAME` | `hands/hn`: Teeny's Hacker News account, whose replies `hn inbox` files. No key: HN is read only. With it (or a watched thread) `bin/tick` reads HN every 15 minutes. `MIND_HN_WATCH_PER_DAY` (0, off; at most 10) lets the mind follow threads (`watch_hn`). |
| `AGENTMAIL_API_KEY`, `AGENTMAIL_INBOX` | `hands/mail`. |
| `WALLET_*`, `SOLANA_RPC_URL`, `BOUNTY_CHALLENGE_HOURS` | The wallet's cluster and hard caps, and the bounty challenge window. `bin/doctor` refuses wallet keys without all four caps. |
| `X402_FUND`, `X402_FUND_*`, `X402_EXA_MAX_USD`, `X402_FIRECRAWL`, `X402_FIRECRAWL_MAX_USD`, `X402_TEXT_CHARS`, `X402_CACHE` | `hands/x402`: the top-up of USDC on Base (off unless `X402_FUND=1`, then its floor, target and daily cap are required) and paid web search. `bin/doctor` refuses unusable values. [`hands.md`](hands.md#x402-the-x402-rail-kept-funded-and-spent-on-web-search) lists each with its ceiling. |
| `MIND_ISSUES_PER_DAY`, `MIND_TASKS_PER_DAY`, `MIND_MAILS_PER_DAY`, `MIND_SEARCHES_PER_DAY` | How many issues, browser tasks, new mails and paid web searches or page reads (together) the mind may send a UTC day. 0, the default, keeps each off. |
| `MIND_BUILDS_PER_DAY` | How many changes to itself the mind may file a UTC day (`propose_change` -> `hands/requests self`: after the guard and this cap, a note in the mind's inbox it decides on). 1 by default, at most 2; 0 turns it off. |
| `MIND_WORKAROUNDS_PER_DAY` | How many new workaround asks code files for the mind a UTC day (a skill or tool of the mind's naming a hand fix with `stands_in_for`; teeny_hands.workarounds). 2 by default, at most 6; 0 holds them all. The two seeded ones never count; a held one is filed after the day turns and the mind's inbox says so. |
| `LADDER_ISSUES`, `LADDER_ISSUE_REPO` | Off unless `1`: a model change's issue (the fence tests to rerun) opens on `LADDER_ISSUE_REPO` (`tiny-terminal/brain`). |
| `GUARD_REVIEW`, `GUARD_REVIEW_MODEL` | Off unless `1`: the hold reviewer (`hands/guard review`) may release held drafts in the categories `evals/guard-review.toml` allows. The model must not be the drafter's or the judge's. |
| `AUDIT_PUBLISH` | Off unless `1`: the weekly audit (`bin/audit`) also goes out beside the receipts. It is always written to `state/audit/`. |

### `deploy/browser-allow.txt` and `deploy/browser-deny.txt`

Two operator-owned lists, one host per line, subdomains included, outside the
brain Teeny edits. `browser-allow.txt` is what OpenHuman's raw `http_request`
tool may reach; `bin/spine` writes it into the core's config at every boot.
The browser opens any public https page (`bin/spine` sets
`OPENHUMAN_BROWSER_ALLOW_ALL=1`) except a host on `browser-deny.txt`: OpenHuman
refuses a connection there before its request is sent (`OPENHUMAN_BROWSER_DENY_FILE`, set by `bin/spine`;
clicks and redirects included; a list it cannot read refuses every page), `hands/tasks add` refuses a task that starts there, and the
operator agent is told never to open one. The doctor fails a boot without the deny list.

### The core's config

At every boot `bin/spine` also writes these tables into the core's config
(`bin/lib/core_config.py` runs each module in `bin/lib/core_sections/`, and
each table is replaced whole): `[cron]` (a shell job may run 30 minutes),
`[autonomy]`, `[browser]`, `[http_request]`, `[modules]` (TinyComputer and
tinywallet from the spine's own executable), `[context]` (when a thread
folds) and `[secrets]` (config secrets unencrypted, since a headless core has
nobody to approve unlocking them). `bin/lib/wallet_config.py` writes
`[wallet_policy]`.

The spine writes these itself on first boot: `secrets/core.token` (the RPC
bearer) and `secrets/openhuman.key` (the master key for every secret the core
stores). **Back up `brain/storage.db` and `secrets/openhuman.key` together.**
The database is unreadable without its key.

## Layout

```
                 ┌──────────────── frozen: Teeny cannot edit (evals/frozen.txt) ───────────────┐
                 │ spine/  vendor/  bin/  deploy/  evals/  Cargo.*  DIRECTIVE.md               │
                 │ hands/guard  hands/x  the existing hand library  brain/agents/*.toml        │
                 └─────────────────────────────────────────────────────────────────────────────┘
                 ┌──────────────── Teeny's own: it changes these in PRs and generations ───────┐
                 │ brain/ (SOUL, CONTEXT, playbooks, skills, narrative, agent prompts)         │
                 │ new hands it writes under hands/lib/teeny_hands/<name>/                     │
                 └─────────────────────────────────────────────────────────────────────────────┘
```

[`evolve.md`](evolve.md) covers what Teeny may change and how the check works.

```
core/                the TypeScript core on OpenClaw (openclaw pinned in core/package.json): the RPC host, the Gateway supervisor, cron, memory, the wallet
bin/                 spine, doctor, act, tick, reflect, mentions, mail, x-webhook, tasks-desk, bounty-pay, health, proofs, eval, evolve, frozen-check, ask, oh, crons, seed-cron, ...; bin/lib/ shared code; bin/test/
                     bin/lib/studio.py the studio (feed, write, pick), bin/lib/studio_feed.py its cards, bin/lib/studio_room.py its Room,
                     bin/lib/formats/ one module per studio video format (skit, remake) and REGISTRY
hands/               one launcher per hand (x, guard, gh, moltbook, hn, chan, trend, mail, stimuli, brief, image, video, stats, requests, build, tasks, wallet, giveaway, bounty, slopcash, and more; hands/README.md lists them): Python 3.11 stdlib; hands/lib/teeny_hands, hands/tests/
brain/               SOUL.md, CONTEXT.md, MEMORY.seed.md (MEMORY.md, the live page, is gitignored), skills/, playbooks/, agents/, narrative/, assets/, calendar.json, cron.toml
evals/               frozen: what Teeny cannot edit about itself (tasks/, judge.md, invariants.md, cron.pinned.toml, frozen.txt: every frozen path, checked by bin/frozen-check)
deploy/              compose.yaml, spine.env.example, teeny.env.example, browser-allow.txt, browser-deny.txt, the nginx vhost
web/                 the landing page (Next.js), its own image
docs/                architecture, hands, evolve, governance, roadmap, upstream gaps, the drops schema, research and audit notes

Each of spine/, hands/, bin/, deploy/, evals/ and web/ has a README.md with a file table and how to build or test it.
```

These are gitignored and created at run time:
- `secrets/`: the env files (`evolve.env` among them), the core token, the
  master key, the held-out eval tasks (`heldout/`), and `evolve-watch/`, the
  watch's reasons, which nothing Teeny reads ever sees.
- `state/`: what the hands keep. `hands.db` holds the ledgers, caches, holds,
  pacing, the inbox and the queues. Beside it: `locks/`, `core.url` (where the
  core answers), `tick/` and `reflect/` (the mind's runs), `journal/`, `diary/`,
  `workbench/` (the browser operator's desk; `workbench/brain/` is Teeny's own
  clone of this repository, with its git directory in `self/`), `browser/`
  (the browser's profile and downloads), `media/` (what a post may attach) and
  `evolve/` (each generation of `bin/evolve` with its lab spines' folders,
  `archive.jsonl`, and `probes/gen-0.json`). `spine.pid` is the running
  spine's pid, `last-good` the commit a promotion restarted from, and
  `spine-fallback.json` is there only after a last-good boot. `boots.jsonl`
  is one line per spine boot, and `audit/` the weekly audit pages (`bin/audit`).
- `.openhuman/`: the core's config, written by the core.
- `brain/storage.db`: all of the core's state (sessions, cron jobs and runs,
  encrypted secrets) in one SQLite file, so `sqlite3` can read it.
- `brain/agent/prompts/`: each agent's prompt, built at boot.
- `brain/IDENTITY.md`, `ROLE.md`, `STYLE.md`: OpenHuman's default persona
  files. It never overwrites Teeny's `SOUL.md`.

## Tests

```sh
python3 -m unittest discover -s hands/tests -t hands/tests   # the hands, tick, reflect, the core config and bin/evolve (lab spines, promotion, watch, probes); X, GitHub and the core are faked
bin/test/seed_cron_test.sh                                   # cron reconciliation and rules; no core needed
bin/test/boot_cron_test.sh                                   # the boot's wait for cron and its seeding, under one deadline
bin/test/act_test.sh                                         # playbooks; the core and hands faked
bin/test/doctor_test.sh                                      # each thing the doctor catches; spine refuses to boot
bin/test/eval_test.sh                                        # hard checks, blind swapped judging, scoring, held-out tasks; the core faked
bin/test/evolve_test.sh                                      # bin/evolve end to end: dry run, a lab-core evaluation, skips, evolve-watch; core, hands and GitHub faked
bin/test/inbound_consume_test.sh                             # drafts to replies, batch-only, pacing; the core and hands faked
bin/test/dockerfile_test.sh                                  # the image copies every module script it imports
bin/test/proofs_test.sh                                      # bin/proofs over fixture ledgers; read-only, no core
python3 bin/test/hands_shard.py --shards 4 --shard 1 -v      # one quarter of the hands' tests, by whole test class, as CI's `hands` job runs them
bin/test/spine_live_test.sh                                   # needs Node 24 and a built core (or run it in the image)
```

The live test boots a real spine over a scratch copy of the checkout, against
a stub model. It covers first boot, cron seeding, `bin/ask`, `bin/act`,
`bin/eval`, `bin/tick`, `bin/reflect`, the operator agent job,
the doctor, and the key surviving a restart.

CI (`.github/workflows/check.yml`) runs the tests above, plus shellcheck and the
landing page's lint and build. Its `spine` job still builds the removed Rust core
(my token cannot push workflow changes), so it fails until the operator applies
the check.yml replacement that builds the image and runs the live test against
it; the `scripts` required check does not depend on `spine`. Run the live test
yourself in the meantime.

PR-Agent (`.github/workflows/pr-agent.yml`) reviews each pull request when it
opens or leaves draft and again on every push to it (not base-branch merges), and answers `/review`, `/describe`, `/improve` and
`/ask` comments from the owner, members and collaborators. It runs
`gpt-6.1-sol` (falling back to `gpt-6-luna`) on Surplus Intelligence with the
`SURPLUS_API_KEY` repository secret, the same key as `secrets/teeny.env`. Fork
PRs get no secrets, so it skips them.

A budget job in front of it (`.github/scripts/pr-agent-budget.sh`, tested by
`bin/test/pr_agent_budget_test.sh`) stops automatic reviews once a PR has had
10, or once one author's PRs have had 25 in the last 24 hours, and says so once
on the PR. A `/review` comment still runs and still counts. Repository
variables `PR_AGENT_MAX_REVIEWS_PER_PR` and
`PR_AGENT_MAX_REVIEWS_PER_AUTHOR_DAY` change the caps (`0` is unlimited).

## Bumping OpenClaw

OpenClaw is an npm dependency of the core, pinned to an exact version in
`core/package.json` (and `core/package-lock.json`).

1. In `core/`, run `npm install --save-exact openclaw@<version>` on Node 24.
   Read the release notes first: the core depends on the Gateway's config
   schema, its plugin hooks (`before_tool_call`) and its cron and browser
   tools.
2. Run `npm ci && npx tsc --noEmit && npm run lint && npm test && npm run build`
   in `core/`. The contract fixtures in `core/test/contract/` pin the RPC
   shapes the Python callers use.
3. Build the image (`docker build -t teeny-spine:test .`) and run
   `bin/test/spine_live_test.sh` in it. CI will do this once the operator's
   check.yml replacement is applied; today it does not.
4. Commit `core/package.json` and `core/package-lock.json` together. They are
   frozen: the bump is the operator's to merge.
