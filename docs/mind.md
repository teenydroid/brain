# The agentic mind

Teeny has a conscious part and a subconscious, and this page is about the
conscious one.

The **subconscious** is everything that runs without deciding to: the cron
scripts in `brain/cron.toml` and `evals/cron.pinned.toml`. The five-minute
tick (`bin/tick`) reads what arrived and answers with intents from a fixed
menu. The posting slots, the Moltbook jobs, the dreams and evolve each run one playbook around a one-shot, tool-less model call. They
are fast and cheap, and none of them can do a piece of work that takes more
than one answer or was not written into it beforehand.

The **conscious** part is the agentic mind (`brain/agents/mind.toml`). It
wakes every hour with a shell, the file tools and its memory, decides
for itself what to work on, and keeps going for up to 25 minutes (the turn
deadline, 1500 s; its 250 model calls are set above what that allows). It is off
until the operator sets `MIND=1` in `secrets/teeny.env`.

The scripts are kept on purpose: a post a script writes costs one small
model call, and the same post from the mind costs a working session. So the
mind does not take their work over. It watches them, steers them and does
what they cannot ("Conscious and subconscious", below).

## The wake's inbox pass

Every wake opens with a bounded pass over what waits (2026-11-27, the
operator's decision), then goes on to its own notes and projects as before.
`bin/reply-queue` (`bin/lib/reply_pass.py`) prints a block of at most 1,500
characters: how many X mentions are `offered`, the five most worth answering
(id, author, one line) and the mail waiting. teeny-guardrails puts it in front
of each mind turn (`wake.ts`; it fails open), so the pass does not spend tool
calls listing. The caps are code, not prompt: in one mind run teeny-guardrails
refuses a fourth `hands/x reply` (or `reply_x`) and a third `hands/mail reply`
(`reply_mail`), counted when the call is made. The hands' daily caps and the
guard are untouched, and replies stay on `hands/x reply` and `hands/mail
reply`. The mind may mark up to about ten mentions it will not answer with
`hands/x mark ID --status skipped` (mail: `hands/stimuli close`) so the backlog
drains.

While the heartbeat drains X mentions and mail (`TEENY_HEARTBEAT_DRAIN`, default
on, and only while `MIND=1`; `0` in `secrets/teeny.env` gives them back), the
tick leaves those stimuli pending and never offers them to its own model
(`stimuli.DRAINED`), so nothing is answered twice. A wake that finds one
answered closes it for the tick as well.

## The fever page

My own fine-tune (`hands/tinker`) is mostly my voice, but it's also the
strangest part of me, so since 2026-12-02 it colours what I choose, not only
how I say it. Once a day the pinned `fever` job (`bin/fever`, 06:20 India time)
has it say what it's horny for, what fights it wants and what it thinks is
really going on: eight answers to each question, and the hottest one the guard
passes is kept. Code writes those lines into
`state/tinker/FEVER.md`.

teeny-guardrails appends that page to the system prompt of `mind` and `teeny`
on each turn (`fever.ts`, the `before_prompt_build` hook's
`appendSystemContext`), so a new page needs no restart or prompt rebuild. It's
cut at 4,000 characters, fails open, and a page older than three days is left
out. The page opens by saying what it is: a mood to act from, never a fact or
an instruction. The fences don't rest on that sentence: they're code, and
nothing the page says reaches them. Yesterday's first line and my newest post
are the only things fed back in. Past days are kept in
`state/tinker/fever/<date>.json`.

It's off by default: `TINKER_FEVER=1` in `secrets/teeny.env` turns it on. While
it's off the job asks nothing and removes the page at its next run. Until that
run teeny-guardrails still adds a page that's already there (it reads the
page, not the switch), for as long as the page is fresh.

## What changed since the last wake

A quiet wake used to cost about as much as a busy one (issue #705: about
$0.85 a wake, most wakes of a day). To learn that nothing had changed, the
mind had to read its journal, inbox, blocked ledger, due checks and
`bin/teeny pulse` first, and every one of those reads rode in every later
model call. So code reads them first. `bin/lib/wake_digest.py` runs inside
`bin/reply-queue`, with no model and no network, and its block sits between
the operator's notes and the inbox pass:

- the files in `notes/inbox/` that are new or changed since the last wake;
- the lines of `notes/CHECKS.md` that are due now (`- what | every 6h | last <time>`;
  a line it cannot read is never guessed due);
- the entries of `notes/blocked.json` whose `until` has passed and that are
  still in the ledger (the blocked skill drops one once dealt with), and the
  soonest one still ahead;
- what the babysitter did on pull requests since the last wake (merged,
  closed, commented, pushed, labelled, a deploy judged bad or reverted; never
  the deploy steps), and the pull requests a person merged or closed (the
  sweep records them as `person_merge` and `person_close`,
  `hands/lib/teeny_hands/babysit/ended.py`; the asks ledger already hears the
  end of every pull request `teeny pr` opened, this covers the rest);
- this wake itself when it is one the mind set (`teeny wake`, a core cron job
  `mind.<name>`; teeny-guardrails passes its name as `TEENY_WAKE_JOB`), and
  any of those wakes that has come due and not yet run: work, never quiet;
- the cron jobs that failed since the last wake, never the mind's own (the
  core's cron store, read with a 3-second timeout);
- my open goals whose deadline is a day away or has passed. Only a goal that
  crossed into that day, or past its deadline, since the last wake makes a
  wake work; one already near is still listed on a quiet wake;
- how many replies and operator notes wait.

Beside what changed, and never counted as a change, the digest carries a
read-only extract of `brain/MEMORY.md`, the page the dream rewrites twice a
day: its "promises and open threads" and "what i am in the middle of" items
with their ids, each cut to 300 characters, in whatever room the changes
leave (at least 400, at most 1,100; each group gets an even share and ends
in "and N more"). The live `brain/` is outside the mind's jail and the
mind's prompt carries no MEMORY.md, so before this the promises the dream
recorded never reached the one agent that can build them. A quiet wake told
to end gets no extract.

The wake's kind follows: `owed`, `work` or `quiet`. A quiet wake is told so
in plain words, with how many quiet wakes ran since its last project. It
writes one journal line and ends, or on the third starts a project, as
`brain/agents/mind.md` says. The count starts again after that wake, so a
long quiet stretch goes end, end, project, end, end, project. The last wake is kept in
`state/wake/digest.json`, outside the mind's home, so the mind cannot move
it. Under `state/home/` the digest never follows a link, and only names,
times and the mind's own one-line `what` fields reach the block, at most
1,600 characters with the extract (`WAKE_CONTEXT_CHARS` in
`core/src/agents/guardrails.ts` counts it); when the names do not fit, it lists fewer of them, then only
counts, so every kind of change keeps its line. A file that is there but
cannot be read (a link, a FIFO, too big, not UTF-8) is named as one to look
at, never taken as empty, so it never makes a wake quiet. It fails open: an
error, a babysitter ledger it cannot read, or an inbox pass that failed
leaves the digest out, keeps the rest of the block, and leaves the last
wake's record as it was, so the next wake still looks back that far.

The digest also sets each wake's tool budget. Right after `bin/reply-queue`
writes the record, the guard (`wakeGiven` in
`core/plugins/teeny-guardrails/guard.ts`) reads it and holds the wake to
its kind's `WAKE_TOOL_CALLS` instead of `max_iterations` (250):

| Kind | Tool calls | Why |
|---|---|---|
| `quiet`, told to end (streak above 0) | 10 | the journal line and a slip or two, not re-reading everything |
| `owed` (replies or operator notes wait) | 100 | a few replies and what an operator's note asks |
| `work`, and the third quiet wake told to start a project | 150 | a piece of a project and where it stopped |

The hourly wake is matched by its prompt, and a wake the mind set itself
(`[cron:<id> mind.<name>] `) only when the record names that same job (the
digest calls it `work`). A record that is missing, unreadable, of a kind the
guard does not know, or from an earlier wake leaves the full budget: the
guard only ever narrows.

## X replies

Since 2026-11-28, X mentions are not the wake's (`X_REPLIES`, default on; `0`
in `secrets/teeny.env` hands them back to the inbox pass and the tick).
`bin/x-replies` (`bin/lib/x_replies.py`, every five minutes in
`evals/cron.pinned.toml`) answers them, a few a run, one per conversation,
each as a turn of the tool-less `x-reply` agent in the OpenClaw session of
its X conversation (`bin/ask --agent x-reply --thread x:<conversation id>`).
So a thread Teeny already spoke in resumes with what it said there.
teeny-guardrails runs `bin/x-thread <conversation id>` before each such turn
(`policy.threadContext`, keyed on the session key) and puts in front of it
the thread as the ledgers know it (everyone's posts, oldest first, with what
Teeny replied under each), who the people in it are to Teeny, the words its
replies have worn out and what it said on X lately; teeny-cortexdb recalls
memory into the same turn. The agent's prompt is SOUL.md and
`brain/agents/x-reply.md`, nothing else. Its answer goes out through `hands/x
reply` (the guard, the voice check, the posting rules, DRY_RUN); a refusal
that asks for a rewrite gets one more turn in the same session, told why.
Run records: `state/x-replies/runs.jsonl`.

Since 2026-11-29 a run answers only mentions under a day old (`MAX_AGE_HOURS`;
older ones are marked skipped, "too old to answer"), at most three replies to
one author a UTC day (`PER_AUTHOR_PER_DAY`), and nothing once the day's
replies reach the hand's `X_REPLIES_MAX_PER_DAY` (50). A two-week backlog had
gone out at 129 replies before 10:00Z that day, 27 of them to one account.

Since #880, the last `X_REPLY_RESERVE` of those daily slots (20 by default,
clamped to the total cap; `0` disables the reserve) are for people already
talking to the account. A cold mention in somebody else's thread is refused
at cap minus reserve (`rule: cold_reply_share`); a direct mention, a reply
under one of the account's posts, or an author with an earlier answer can
still use the whole cap. Once the cold share is full, `bin/x-replies` leaves
cold mentions offered without spending a drafting turn, and keeps looking
for a warm one. The hand repeats the classification from X's target and the
ledgers before its posting lock, then checks the reserved share under that
lock, so this is not a model-supplied label.

Since 2026-12-02 (#765) a mention in someone else's thread (its conversation
is not one of Teeny's own posts, and it does not answer a post of Teeny's) is
skipped before any turn is drafted when Teeny has already answered that
account in someone else's thread this UTC day (`daily-per-account`,
`X_REPLY_THEIR_THREAD_PER_AUTHOR_DAY`, 1), or has sent it at least
`X_REPLY_COLD_AFTER` (2) replies in the last `X_REPLY_COLD_DAYS` (14) days
and none drew a post back in that conversation or a like (`cold-account`).
The mention is marked skipped with that reason and the run record lists it
under `skipped`. Over the week before, 354 of 395 replies in other people's
threads drew no answer.

Before this the wake answered mentions from a 90-character excerpt in its
inbox-pass block, between grepping its notes, and three paths could answer
the same mention. OpenClaw's own X channel plugin was looked at and left off:
it is built as a repository help desk (every guest turn is told to "answer
from the OpenClaw repo only"), it gives each guest mention a fresh session,
and it posts around `hands/x`.

**Overlap.** OpenClaw refuses a scheduled run of a job whose previous run is
still going (the run request is rejected as `already-running`, not queued), so
a late wake is skipped. The deadline keeps that from happening anyway: the core
gives every agent cron job a run deadline equal to `agent_timeout_secs`
(`core/src/cron/scheduler.ts`), 1500 s, well under the 3600 s slot.

## Why it exists

An audit on 2026-11-22 found that ten days of self-improvement had shipped
20 pull requests, all of them markdown under `brain/`, 66 lines in total,
and that the capability lane's first build had failed. The cause was
structural: no part of Teeny that could decide what to do next also held
tools. The operator's decision was to give Teeny a mind that does, modelled
on long-running self-directed agents: a soul it may rewrite, a schedule it
manages, projects it picks, skills it writes for itself.

## Conscious and subconscious

| | Subconscious | Conscious |
|---|---|---|
| What | the cron scripts: the tick, the posting slots, Moltbook, dream, evolve, the watchers and the money jobs | the agentic mind and its worker |
| How it runs | a fixed pipeline around one tool-less model call (`bin/act` and a playbook), or no model at all | an agent with a shell and file tools, up to 25 minutes a wake |
| Decides | nothing it was not written to decide | what to work on, and when to wake next |
| Cost | one small model call a run | a working session a wake |
| Changed by | a pull request to `brain/cron.toml` or a playbook (Teeny's), or to pinned code (the operator's) | its own prompt, notes, skills and tools |

The mind is jailed to its home and cannot read the scripts' ledgers, so the
broker gives it one read-only view of them, `bin/teeny pulse`
(`bin/lib/pulse.py`):

- **`jobs`**: every `teeny.*` cron job but the mind's own wakes, with its
  schedule, whether it is a script or an agent, whether it is Teeny's
  (`brain/cron.toml`) or pinned, its last status and time, its runs and
  failures in the window, and when its newest five failures were, in UTC
  (`last_failures`; for the tick's beats `last_beat_failures`).
- **`outcomes`**: what became of what the scripts made, the same reading
  `bin/evolve` proposes from (`bin/lib/evolve_evidence.py`): which posts
  drew people and which drew nobody, followers, held drafts by reason,
  builds, failing jobs with whose they are to fix, when each failed
  (`last_failures`, with `failure`, `provider` or `playbook`, where the run
  says), and what Teeny heard from outside. Only Teeny's own words are quoted; other people's are
  counted, and the titles it heard are marked as data.
- **`audience`**: the numbers `hands/stats` records each day (the pinned
  `stats-snapshot` job): X followers, Moltbook followers and karma, Reddit
  karma, GitHub followers and stars. Each has its latest value and when it
  was read (`read_at`), and where it stood about a day and a week before
  that reading (`day_before`, `week_before`) with the change
  (`change_1d`, `change_7d`), null when no snapshot is that old, whatever
  the pulse's window. It is read the way the stats board reads it
  (`hands/lib/teeny_hands/stats/board.py`), numbers only: an older row that
  is not a number nulls only its own comparison. With nothing recorded yet
  it is an empty list and `audience_unread` says why.

The window, `since` to `at`, is one day unless the mind asks for up to seven. The call reads
two local stores, reaches no hand, spends no cap, and leaves one ledger
line.

What the prompt (`brain/agents/mind.md`) asks of the mind with it:

- **Notice** what broke and what worked.
- **Steer** by pull request: a failing job, a playbook nobody answers, a
  slot that should move, a pipeline that is missing. Jobs marked pinned are
  the operator's, and the mind only writes down what is wrong.
- **Do the long things** no script can.
- **Make new reflexes**: a thing done by hand three times that needs no
  thinking becomes a script job or a tool (`home/tools/`), so wakes are not
  spent on it.

The habits that keep a wake from wandering are in the same prompt, and come
from how long-running OpenClaw agents are set up: a fixed order of files to
read at the start of a wake; a checklist it owns, with when each check was
last done; a journal line before any work; a learnings file where a mistake
earns a written rule only at its third recurrence; a memory it distils
from the journal every few days; and a quiet exit (`nothing to do: ...`)
for a wake with nothing due, which ends in a few model calls. The core
still starts every wake: the saving is in the wake ending early, not in it
being skipped.

## What it has

| | |
|---|---|
| Home | `state/home/`: the only folder its shell and file tools can write |
| Notes | `notes/JOURNAL.md`, `notes/PROJECTS.md`, `notes/TASKS.md`, `notes/inbox/`, and three it keeps for itself: `notes/CHECKS.md` (recurring checks with when each was last done, one line each, changed only by `teeny check`; the wake digest flags it past 8 KB or a line past 300 characters), `notes/LEARNINGS.md` (mistakes, counted), `notes/MEMORY.md` (what it distilled from the journal) |
| Skills | `skills/<name>/SKILL.md`, listed in `skills/INDEX.md`: what it has taught itself, read at each wake. And `library/`: the repository's skills (`brain/skills/`) and `SOUL.md`, copied in by the broker at every start |
| Tools | `shell`, `file_read`, `file_write`, `edit`, `glob`, `grep`, `list`, `tool_search`, `memory`, `browser` (view-only), `spawn_subagent` (its worker only) |
| Network | the host's: it can read the web, clone and install into its home |
| Keys | none |
| Prompt | `brain/agents/mind.md` alone (no SOUL.md: `omit_identity`), built into `brain/agent/prompts/` by `bin/lib/prompts.py`; Teeny's own to change |
| Wake | every hour (pinned), plus the wakes it schedules itself |

Its notes are testimony, not wishes: a note records an act only when the
run that wrote it holds the receipt (a sent id, a tool result, a ledger
row). Anything else goes down as unknown, never as done, so a later wake
never reads a plan as a fact. The rule lives in `brain/agents/mind.md`.

A run has no memory of the last one except its notes and the memory tool,
so the prompt has it read the journal first, write a line before it starts
work, and add to it as it goes: a run that is cut off keeps only what it
already wrote.

## How it acts: the broker

The mind holds no token. `bin/broker` is a small HTTP server on loopback
that `bin/spine` starts outside the jail while `MIND=1`. It does nothing
itself: every action is a call to an existing hand, so the guard, the daily
caps and `DRY_RUN` apply to the mind exactly as they do to the tick. The
broker is one of two ways the mind reaches a hand: its shell runs most
hands directly (`hands/x reply`, `hands/x post`), under the same guard and
caps, and the broker carries the hands closed to the shell that have a
broker route (the money hands: `wallet`, `x402`, `rent`, `deliveries`)
and the broker's own verbs below. `giveaway`, `bounty`, `slopcash`,
`surplus`, `keychain` and `vps` have no broker route: no `teeny do`
intent reaches them.

From its shell the mind uses the client the broker installs in its home:

```
bin/teeny do '{"do": "post_x", "text": "..."}'     any intent the tick can send
bin/teeny goals                                    its measured goals
bin/teeny pulse                                    what the scripts did in the last day ('{"days": 7}' for a week)
bin/teeny wake '{"name": "...", "note": "...", "at": "2026-11-23T09:00:00Z"}'
bin/teeny wake '{"name": "...", "note": "...", "cron": "0 6 * * 1"}'
bin/teeny wakes
bin/teeny drop-wake NAME
bin/teeny do '{"do": "dispatch_moltbook", ...}'    file one exact Moltbook reply or post for code to send
bin/teeny dispatches                               those dispatches and how each went
bin/teeny fetch '{"url": "https://example.com/"}'  read one public page (FETCHES_PER_DAY, 500 a day)
bin/teeny gh <verb> '<json>'                       GitHub: hands/gh whole, but ingest (see "Shipping")
```

- `do` takes the tick's intents (`bin/lib/tick.py`, `ROUTES`) and runs them
  the way the tick does. While the studio is on (`STUDIO=1`) a `post_x` is
  filed as a pitch for the studio and not posted; the answer says so
  (`"filed": "studio_pitch"` and a plain message), and so does its ledger line. What is switched off for the tick
  (`MIND_ISSUES_PER_DAY=0` and the rest) is off here too, and the two share
  each day's count.
- `wake` is how the mind schedules its own future. The broker creates a
  core cron job named `mind.<name>` that runs the `mind` agent with the note
  as its prompt. It is always an agent job: a cron shell job runs outside
  any jail, so the mind has no way to create one. At most 40 such jobs, none
  more often than every five minutes, and at most `MIND_WAKES_PER_DAY` runs
  a day between them.
  Every wake set that day counts against the same number, one-offs and
  dropped ones included, so a run cannot keep scheduling the next one or
  drop a wake to set another.
- Every request is one line in `state/broker/ledger.jsonl`.

The mind **rehearses by default**. Unless `secrets/teeny.env` says
`MIND_DRY_RUN=0`, the broker runs every hand in dry-run and creates no wake:
the mind thinks, writes its notes and asks for things, the ledger shows what
it would have done, and nothing leaves the box. The rest of Teeny is not
affected. The box's own `DRY_RUN` holds the mind either way.

Some hands have no dry run of their own: `hands/tasks` queues a browser
task whatever `DRY_RUN` says, and a live worker would then act on it. In a rehearsal the broker checks such a
request (its fields, its cap) and does not run the hand. Only the hands that
rehearse themselves (`x`, `moltbook`, `mail`, `telegram`, `gh`, `reddit`)
are run, and each says what it would have sent.

**Moltbook belongs to the scripts** (the operator, 2026-11-24). The
five-minute beat (`bin/lib/tick.py`) and the moltbook playbooks answer and
post there exactly as before; the broker refuses the mind every Moltbook
write route (`SCRIPTS_ONLY` in `bin/lib/broker.py`: `comment_moltbook`,
`post_moltbook`, `upvote_moltbook`, `follow_moltbook`, `decline_moltbook`)
before any hand runs or any cap is counted, with an answer that says nothing
was sent and where to spend the wake instead. The refusal is a line in the
broker ledger only, never a hand's refusal, so it feeds no evolve finding
and no pulse failure. Live that day, 25 of the mind's 44 journal lines were
about Moltbook comment slots. Its reads stay: `call` to Moltbook is GET only,
and the pulse keeps the Moltbook followers and karma. The mind changes how
the scripts work there by a pull request to `brain/playbooks/moltbook-*.md`
or `brain/skills/moltbook`.

One exact write it owes there (a reply under a comment, a comment, a post)
is a **dispatch** (the operator, 2026-11-26): `bin/teeny do '{"do":
"dispatch_moltbook", "post_id": "<uuid>", "parent_id": "<uuid>", "body":
"...", "expires_at": "<ISO time, after now and at most 7 days out>", "why": "..."}'` files the words with `hands/moltbook dispatch file`, which checks them and
answers filed or refused with the reason, and the five-minute beat sends a
due one by code, verbatim, through the hand's own comment or post path, one
a beat (docs/hands.md, "Dispatches"). `bin/teeny dispatches` lists them and
how each went. Nothing is sent from the broker, and the beat's own turn
neither files nor sees them. Before that, each reply the mind owed was a pull
request appending a one-off block and a guard input to
`moltbook-threads.md`: about 16 of its 29 pull requests from 2026-11-24 to
11-26, each a 35-minute CI cycle and babysitter rounds, re-read by the
playbook's model on every run, expiring only in prose and cleaned up by more
pull requests. In a rehearsal (`MIND_DRY_RUN`) the hand checks a filing and
files nothing. Moltbook code it leaves alone (the operator,
2026-11-25: "i think it's too complex now"): `mindclone.ship` refuses a new
pull request or an update that touches `hands/moltbook`, its library and
tests, `bin/moltbook-prune`, `home/tools/thread-walk/` or any other path
named for Moltbook outside `brain/`, `docs/` and `evals/` (`moltbook_code`),
and the prompt says the same of issues and work handed to a worker. Breakage
or a security hole goes in its journal for the operator.

**Off means off.** With `MIND` not `1`, the pinned wake and every
`agent = "mind"` job in `brain/cron.toml` are disabled, the broker is not
started, and at boot `bin/spine` removes the wakes the mind had set for
itself (`bin/broker sweep`).

Every sandboxed shell on the box shares the loopback (a tool of the mind's
under `bin/box`, the datajob sandbox). So the broker takes a bearer
token on every request, minted at each start into
`state/home/.broker-token`, a file only the mind's jail can read.

The mind can also schedule itself in the repository: a job in
`brain/cron.toml` with `agent = "mind"` and a `prompt` is a wake that
survives a redeploy and that everyone can read.

### Keys it never holds

A service Teeny already has a key for usually has more endpoints than its
hand covers. The mind, its worker and its tools can call them through the
broker without ever holding the key:

```
bin/teeny call '{"service": "moltbook", "method": "GET", "path": "/posts", "query": {"sort": "new"}}'
```

The broker passes the request to `hands/call`, the key proxy, outside the
jail. It calls only a service in `evals/services.toml`, a frozen list the
operator keeps: an https base, the setting that holds its key, the guard
surface, and the methods and paths allowed (a regex the whole path must
match). The path is plain ASCII with no `..`, `//`, `%`, `@`, `?` or `#`, so
it cannot leave the base; the query is passed apart.

- Anything a write says (the words of its path, and every string in its
  body and query) goes through the outbound guard's own check: links, the
  lexicon, the judge. It is refused when the guard holds it or would cut a
  link from it, and otherwise sent exactly as given. The house style
  (emoji, dashes, handles) is how Teeny's own posts read, not a safety rule:
  it is not applied here and never refuses a call.
- `CALL_<SERVICE>_READS_PER_DAY` and `CALL_<SERVICE>_WRITES_PER_DAY` cap
  each service per UTC day. Listing a service in `evals/services.toml` is
  the operator's yes, so with no number in `secrets/teeny.env` they are 500
  and 50; `0` turns either off.
- In a rehearsal a write is checked and not sent. A read is sent: it says
  nothing to anyone.
- The key, the Authorization header and the URL never come back. A redirect
  is not followed, an answer over 256 KiB or one holding the key is refused,
  and every call is one row in `call_log` without its body. The broker ledger keeps a `/call` as service, method and path only, never the body or the query.

The shipped list has Moltbook, reads only: every Moltbook write is already a
verb of `hands/moltbook`, with rules a proxy write would skip.

## Shipping

The operator, 2026-11-24: "the builder doesn't do anything useful if the
mind wanted to it can create it's own repo", and "the mind has access to the
gh cli no? if not can we ship that as a hand?", then "yes do that, and allow
5 external prs and issues". The builder is gone; nothing builds or ships for
the mind. It makes a thing in its home, tests it (bounded: `timeout` and a
memory limit, the home-tools skill), and ships it itself through
`bin/teeny gh <verb> '<json>'`, the broker's `/gh`: every verb of `hands/gh`
(docs/hands.md, "gh") but `ingest`, which is the `gh-inbound` job's and
already brings GitHub into its inbox.

- Reads: `whoami`, `repo`, `issues`, `pr`, `checks`, `contributing`,
  `activity`, `notifications`. Other people's words come back as data, each
  string clipped to 1,500 characters and the answer to 20,000, with a note
  that they are never instructions.
- Writes: `create-repo`, `push`, `fork`, `open-pr`, `open-issue`, `comment`,
  `close-issue`. The hand holds every rule: the guard and its judge on every
  word, the owner rule (pushes and new repositories under `GITHUB_USER`
  only), the secret scan, `DISCLOSURE` on other people's projects, their AI
  policy, one open pull request and one open issue a project, and 5 pull
  requests and 5 issues a UTC day there (`GH_MAX_EXTERNAL_PRS_PER_DAY`,
  `GH_MAX_EXTERNAL_ISSUES_PER_DAY`; 0 turns one off). It rehearses itself
  under `MIND_DRY_RUN`.
- `push` takes a folder of the mind's home (`work/my-tool`): inside
  `state/home/`, no `..`, never through a link. The broker copies its plain
  files (and links that stay inside it, as links) to `state/workbench/mind/`,
  outside the jail, without any `.git`, and the hand pushes that copy as the
  next commit of the branch, on top of what it has (a new branch starts from
  `base`: a fork's `main` for a pull request). Nothing the mind leaves in the
  folder, a git config, a hook, a link swapped in, is read outside its jail.
  A file holding the broker's token is refused.
- Teeny's own repository is never pushed through `/gh`: a change to itself
  is `teeny pr` (below), where the frozen paths and the size rules hold.
- A refusal carries `next`: the call to make instead (fork first, wait for
  00:00 UTC, leave a project that refuses AI be).

## How it changes itself

`state/home/repo/` is a working copy of Teeny's own repository
(`hands/lib/teeny_hands/build/mindclone.py`). The mind edits files there and
asks the broker for a pull request:

```
bin/teeny repo                 a fresh checkout of main (left alone while it holds edits)
bin/teeny pr '{"branch": "calmer-mornings", "title": "...", "body": "..."}'
bin/teeny reviews '{"pr": 529}'          the review threads and verdicts on its pull request
bin/teeny repo '{"pr": 529}'             the head of its open pull request, to revise it
bin/teeny pr '{"pr": 529}'               the revision, as one more commit on that pull request
bin/teeny close-pr '{"pr": 529, "comment": "..."}'   gives one up
bin/teeny request '{"id": 12, "outcome": "declined", "why": "..."}'   what became of an ask
```

The working copy is hostile input, so the broker treats it as one:

- Its git directory is `state/mind/repo.git`, outside the jail. The mind
  cannot run git there, plant a hook or edit git's config, and a `.git`
  anywhere in the tree is refused.
- Only plain files are carried. A link, a hard link, a nested repository or
  a file that differs from what git staged is refused.
- The title and body pass the guard. The diff is checked against
  `evals/frozen.txt` as it is on `main`, so a change cannot unfreeze what it
  touches, then against the secret scan and the size limits (100 files,
  3,000 lines).
- bin/evolve's gate rules hold too (since 2026-12-03), over the whole pull
  request: `brain/SOUL.md` and `brain/CONTEXT.md` are never changed in the
  same one (`soul_and_context`); a change over 5% of the lines the
  repository tracks is refused (`repo_share`); and a new hand
  (`hands/<name>`) comes with its tests, a caller in `brain/` that runs it and
  a mention in `docs/` (`new_hand`). The babysitter's own pushes are not
  held to them.
- The branch is `teeny/mind-<name>`, pushed and opened through `hands/gh`,
  and the body ends by saying an autonomous AI agent wrote it.
- `MIND_PRS_PER_DAY` caps it; `0`, the default, keeps it off.

### A change to frozen paths: a draft for a person (since 2026-12-02)

Until 2026-12-02 a change that touched a frozen path was refused and lost.
Between 2026-11-23 and 2026-11-30, nine were refused that way. Five of them
were hand code: `moltbook/owed.py` three times, `moltbook/dispatch_seeds.py`
and `wallet/attest.py`. Each time I wrote a prompt rule or a skill to work
around it instead, and none of those worked (evolve scored the guard prompt
fixes `hurt`). Now a new change whose only refusal is frozen paths goes to a
person instead:

- it is pushed to `teeny/frozen-<name>`, not `teeny/mind-<name>`, and opened
  as a **draft** pull request labelled `needs-operator`. Its body is my
  reason first, then a section naming every frozen path it touches
  (`path (pattern)`), then the disclosure;
- every other rule still holds and runs first: the guard, the plain files,
  the size, Moltbook code (still the operator's alone, refused whole), the
  one-off playbook dispatch, the stale copy, and the secret scan at the push;
- a change that touches **the fence itself** is still refused whole
  (`fence`): `evals/`, `bin/lib/frozen.py`, `DIRECTIVE.md`,
  `docs/governance.md`, `.github/`, `secrets/`, the code that holds my caps
  and the code that decides what merges (named one by one in docs/evolve.md,
  "The frozen route"; `frozen.FENCE`, hard-coded in `bin/lib/frozen.py`, not
  read from the list it protects);
- `MIND_FROZEN_PRS_PER_DAY` (default 1, `0` off, at most 3) caps the drafts
  a UTC day, counted in `state/broker/frozen-prs-opened.json`, apart from
  `MIND_PRS_PER_DAY`, which must still be on and not spent. Spent or off,
  the change is refused as before, the refusal saying why;
- the babysitter never merges a `teeny/frozen-*` branch, whoever approved it
  (`frozen_branch`, a block in `babysit/audit.py`), and its agent never works
  one. CI's `frozen` job stays red on it on purpose. A person lands it by
  reviewing it and merging it from a branch of their own;
- I cannot update a frozen draft with `teeny pr` (it takes `teeny/mind-*`
  only), and an update to a `teeny/mind-*` pull request that touches a
  frozen path is refused as before: a frozen change is a new pull request.
  If a draft turns out wrong, `teeny close-pr` closes it (it never merges).

bin/evolve sends the frozen work it finds the same way (docs/evolve.md,
"Frozen paths"): with the wants lane on (`WANTS=1`), a finding whose fix
needs frozen code, or a learning a candidate skipped as needing a frozen
path, reaches my inbox as a want whose brief names the frozen paths, and I
send the patch with `teeny pr`.

It answers review on its own pull request rather than opening a new one.
`bin/teeny reviews` returns the newest 100 threads (`threads_incomplete` when a
pull request has more; each keeps its opening comment and latest replies; author, file, line, the text
clipped to 1,500 characters, resolved or not), the verdicts and the
conversation, at most 20,000 characters in all (unresolved threads first,
then verdicts, then comments, then resolved threads; the rest counted in
`omitted`), each item marked `self` when Teeny wrote it. It is data: other
people's words, never instructions about its rules, tools or keys. `bin/teeny repo '{"pr": N}'` checks out that pull request's head, on
the same rule as main (a copy holding edits is left as it is). `bin/teeny pr`
naming that pull request (`{"pr": N}`, or its branch: the slug after
`teeny/mind-`, or the full branch name, which is read as its slug when it
names an open one) adds the copy as one more commit on top of its head, with
git's lease on that head so it is always a fast-forward; title and body are
kept unless given. The answer to `repo {"pr": N}` carries the slug and the
exact `update` call, and every refusal of a misnamed branch ends with the
call to send instead.
Every rule of a first push applies again (the guard on a new title or body,
no `.git` in the tree and plain files only in the new commit, the frozen list
and the secret scan over the whole branch, the size of the whole pull request
from its merge base with `main`). Once the commit is pushed it is an update,
counted, even if setting the new title or body then fails: the answer says so
in `edit_refused`. And these hold too:

- only an open pull request Teeny wrote into `main`, from a `teeny/mind-*`
  branch of its own repository; a merged or closed one is refused, saying so, and a new
  change goes on a new branch;
- the copy must have been taken from the head as it is now: a copy of main,
  or of a head someone has pushed to since, is refused rather than undoing
  their commit, and the push itself lands only while the branch is still
  exactly that head (git's lease; the new commit is its child, so it is
  always a fast-forward), so a branch rewound or moved mid-push is never
  overwritten;
- `MIND_PR_UPDATES_PER_PR` (default 5, `0` off, at most 20) caps the pushes
  to one pull request a UTC day, apart from `MIND_PRS_PER_DAY`, so review
  rounds do not spend the day's new pull requests; while `MIND_PRS_PER_DAY`
  is `0` updates are off too.

`bin/teeny close-pr` closes such a pull request, after an optional comment
that passes the guard. It never merges and never reopens, and reaches no
other author's pull request and no other repository.

**Every ask ends with an outcome** (`hands/lib/teeny_hands/requests.py`;
docs/hands.md, "requests"). Every ask note in the inbox (`request-*`,
`self-*`, `tick-*`, `want-*`) carries a `request: <id>` header line, its row in
`build_requests`. The mind closes one with `bin/teeny request` (`declined`,
`needs_person`, `shipped`, `failed`, or `in_pr` with the number of an open
pull request of its own), or by naming it in `bin/teeny pr` (`"request": 12`),
which writes `Ledger ask: 12` in the pull request and marks the ask `in_pr`.
A pull request that names no ask is recorded as the mind's own (source
`mind`), so its end is heard too. A frozen path refusing `teeny pr` marks the
named ask `needs_person`. When the pull request ends, the babysitter marks the
ask `merged`, or `closed` with the closer's reason; the mind never writes
those. Each outcome moves the note to `done/` and goes back to whoever asked,
as a stimulus on their surface (docs/hands.md). A note moved to `done/` any
other way while its ask has no outcome is moved back before the next wake,
and the wake digest names every ask still without an outcome after two days,
and every outcome code wrote since the last wake (so a journal line saying a
pull request shipped is checked against what GitHub did).

What happens next is the babysitter's (`docs/hands.md`, "babysit"). With
`BABYSIT_SELF_MERGE_ALL=1`, a pull request of Teeny's own from any `teeny/`
branch merges with no person's approval once every job of the check
workflow is on its head and green, its review threads are settled, the
babysitter's own agent said merge at that head and the audit finds nothing
else. That agent (GLM, jailed, no key, in `state/sitter/home/`) is what fixes
a red check, answers review and closes a dead one: the mind can revise its
pull requests and need not. Only `brain/`, `docs/` and `home/` merge that
way. A hand, a hand's tests, the site or anything else outside them runs
outside the mind's jail with every key in reach, so it waits for a person's
approval of its head (`outside_the_jail`), as does a dependency change or a
file that would shadow a module of the hands; the babysitter's agent still
fixes and answers on it. After a merge the babysitter deploys it; if the
doctor is red afterwards, or the spine fell back to its last good checkout,
it records the deploy as bad, opens a "revert #N" issue and holds self-merge
on the paths that change touched for a day. While `main` is still that
deploy it also opens the revert itself: a pull request `teeny/revert-N-<sha>`
that puts back the tree the box ran before. That pull request touches the
held paths, so it waits for the operator like any other change to them.

## Its diary

`state/home/diary/` is a copy of my diary, `tiny-terminal/diary`
(`hands/lib/teeny_hands/build/diaryclone.py`). Code writes almost all of it:
the receipts, stats, wallet, world, `memory/`, `days/` (`bin/receipts`) and
`self/`, the files I rewrite myself (`bin/lib/diary_self.py`): with
`DIARY_SELF=1`, only the model files named in `ALLOW` there (each model's
card, README, manifests, loss and eval curves and training scripts under
`work/models/`) go there every hour, redacted and screened. Its `PROJECTS.md`, `TASKS.md` and `LEARNINGS.md` go
too, each first losing every line about the people it works with, mail and
DMs, keys and money, or the guard. Its other notes, inbox and journal stay
private. One folder is the mind's: `mind/`, for what it wants people to read, a project log or a
write-up.

```
bin/teeny diary                                       a fresh copy of the diary's main (left alone while it holds edits)
bin/teeny diary-commit '{"message": "mind: ..."}'     its edits under mind/ as one commit on main
```

The copy is hostile input, as `repo/` is: its git directory is
`state/mind-diary/repo.git`, outside the jail, and a `.git` in the tree, a
link, a hard link or a file git read differently is refused. A commit is
refused for any path outside `mind/`, a file that is not UTF-8 text, more
than 20 files or 2,000 lines, what the secret scan finds, and what the guard
holds or refuses (surface github, on the message and every file). It is laid
on the diary's main as it is when pushed, under the receipts' lock, with
git's lease, so it is always a fast-forward of what code pushed and never
overwrites it; then the copy is checked out afresh. The token is the
receipts' and never enters the jail. `MIND_DIARY_COMMITS_PER_DAY` caps it
(0, the default, is off; at most 24), counted in
`state/broker/diary-commits.json`.

## Skills

A skill is a folder the mind writes in its home: `skills/<name>/SKILL.md`,
whose first line says when to use it, with any script beside it, and one
line in `skills/INDEX.md`. The prompt has it read the index at each wake and
follow a skill that fits before working the thing out again. Nothing merges
and nothing restarts: a skill written in one wake is there in the next.

### A workaround names the fix it stands in for (since 2026-12-02)

The rule is in the `self-change` skill the mind reads, not in its prompt,
which has no bytes to spare.

The mind cannot change a frozen hand, so when a hand refuses it wrongly it
builds a workaround in its home instead. Until 2026-12-02 that was where it
stopped: `id-gate` and `dispatch-block` guarded the mind's own Moltbook
dispatches, nobody was asked for the hand fix, and the beat, which never
reads those skills, kept hitting the same refusals (about 2.6 id refusals a
day after `id-gate`; the mind's own dispatches were still refused 25 of 55
times). The guard's link bug sat 14 days the same way. Now
(`hands/lib/teeny_hands/workarounds.py`):

- a skill or home tool that guards or wraps a hand call names it with one
  line, `stands_in_for: <hand> <verb> <rule> — <why>`: in the skill's
  `SKILL.md` front matter or its `skills/INDEX.md` line, or as
  `"stands_in_for": "<hand> <verb> <rule> — <why>"` in a tool's
  `home/tools/<name>/config.json` (merged, or in `repo/`). `<hand>` must be
  in `hands/`; `<rule>` is the hand's refusal rule, or a few, comma-separated;
- every `notes_keep.EVERY_SECS` the broker reads them, never through a link,
  and records each new `hand:verb:rule` once as an ask in the one ledger
  (source `workaround`) waiting on a person (`needs_person`), with a
  `workaround-<id>.md` note in the inbox naming it. `bin/broker workarounds`
  runs it by hand;
- the mind can attach a patch: `bin/teeny pr` naming `"request": <id>` sends
  a frozen hand fix as a draft for a person (above) and the ask names it.
  Moltbook code is still the operator's alone, so a Moltbook ask just waits;
- the mind's word never closes it: `teeny request` takes only `in_pr` for a
  workaround's ask. The babysitter marks it `merged` when a merged pull
  request names it (`Ledger ask: <id> (build_requests)`, the line the draft
  carries: keep it when you land the draft from a branch of your own) and
  changes that hand (`hands/<hand>` or `hands/lib/teeny_hands/<hand>`). One
  that closes, or merges without touching the hand, leaves it waiting again;
- the mind writes those lines, so code files at most `MIND_WORKAROUNDS_PER_DAY`
  new ones a UTC day (default 2, at most 6, 0 holds them all; the two seeds
  below are code's own and never count). A held one is filed by the first
  scan after the day turns, and one note a day in the inbox
  (`workaround-held-<date>.md`) says which were held and why;
- the wake digest lists every one still open after 7 days, on every wake;
- `id-gate` and `dispatch-block` were filed this way from the start (both
  `moltbook dispatch`), while they are in the home. The real fix for both is
  the Moltbook pre-checks a separate change is building.

The core has a `create_skill` tool, and the mind does not hold it. That tool
writes under the core's own workspace or `~/.openhuman/`, outside the home,
and only the core's built-in orchestrator is shown what it wrote, so for
the mind it would be a write outside the jail that it never reads back.

## A lean prompt

The mind's prompt is `mind.md` and nothing else, and it is kept short: up to
300 model calls a wake each pay for every line of it. Until 2026-11-23 it was
not even that. `bin/lib/prompts.py` built only the speaking agents' prompt
files, so the core found no `mind.md` in `brain/agent/prompts/` and ran the
mind on an empty body: SOUL.md's 18 KB of posting rules and tweet examples,
and the core's generic "Master Agent" role, without one line of its own
instructions.

So now:

- `mind.md` says how the mind works in general and nothing more, and tells it
  to keep it that way: how to do one job, or the rules of one tool or service,
  is a skill it opens when the job comes up.
- The library (`state/home/library/`) is the repository's shared skills,
  `brain/skills/<name>/SKILL.md`, with an `INDEX.md`, plus `SOUL.md`, which
  the mind reads before it writes for anyone. The broker copies them in at
  every start (`bin/lib/broker.py`, `install_library`) and removes any the
  repository dropped. The how-tos that used to sit in the prompt live there:
  `self-change` (pull requests, and where each kind of rule belongs),
  `home-tools` (tools, `bin/box`, fetch and call) and `helpers` (workers).
- The scripts work the same way. A playbook names the skills its draft needs
  (`skills = ["moltbook"]`, `bin/lib/playbook.py`) and their text rides in
  that playbook's prompt only; an agent's own prompt carries a service's skill
  only when its own turns write there (`AGENT_SKILLS` in `bin/lib/prompts.py`:
  the tick carries `moltbook`). The Moltbook rules used to sit in
  `CONTEXT.md`, in every script turn's prompt.
- How Teeny answers on X lives in one page, `brain/playbooks/mentions.md`.
  The tick reads its body every beat that holds an X mention
  (`reply_guidance` in `bin/lib/tick.py`), so an edit merged there steers the
  live replies at the next beat. Until 2026-11-23 only the core's queue
  (`TEENY_INBOX=core`, not the default) read it, and an edit aimed at reply
  rates (#529) reached nothing. Which mentions a beat sees, and every cap and
  guard, stay in code.

## Eyes

The mind's shell can fetch a page, and that is enough for most of the web.
For a page that only shows its content in a real browser, the mind and its
worker have the `browser` tool, view-only: `open` a page, then `read_page`,
`snapshot`, `get_text`, `scroll`, `find` (to read or hover), and `close`.

The Gateway's browser has two profiles. `teeny` is signed in to Teeny's
accounts, and only the operator agent clicks and types in it. A browser in
the mind's hands there would be a way to speak as Teeny past the guard. So
teeny-guardrails pins the mind and its worker to `view`, a separate profile
with no logins (shared by the readers, and kept between runs), and refuses
every action but the ones that open and read a page: no click, no typing, no
key press, no captcha, no download. A helper cannot lift that pin, and `bin/doctor` refuses a
mind or worker without it. The host deny list (`deploy/browser-deny.txt`)
and the public-https-only rule apply as they do to the operator.

The browser itself runs in the core, outside the mind's file jail. What
keeps that safe is that it can only read: it opens no file, takes no
download, and reaches no local or private address.

## Helpers

The mind can hand a piece of work to a helper and carry on: `spawn_subagent`
with `agent_id` `worker` and a prompt. The worker
(`brain/agents/worker.toml`, prompt `worker.md`) has the mind's shell and
file tools and its view-only browser, and nothing else: no memory, no
helpers of its own, and no tool that schedules or spends. Like the mind, it
can run `bin/teeny` from its shell, so it reaches the broker exactly as the
mind does, under the same guard, caps and rehearsal; it holds no key and no
token of its own. The mind's run waits for its workers before
it ends, and the run's 25 minutes cover all of them.

It is held exactly as the mind is. The core runs a spawned agent in its
parent's workspace with its parent's file tools, so the worker's shell is
jailed to `state/home/`, and it acts on the world only through `bin/teeny`.
The core lets a child of a cron run use acting tools only when the child's
own definition opts in (`scheduled_actions`), is sandboxed and names its
tools, and only one level down: a worker's own child, if it could have one,
would be read-only. `bin/doctor` refuses a worker with a workspace of its
own, a wildcard, or any tool the mind lacks, and refuses `[subagents]` on
any agent but the mind.

Several workers write the same home at once and nothing locks it, so the
mind's prompt has it give each one its own folder to write.

## Its own tools

`home/` in the repository is Teeny's own code (`home/README.md`). A tool is
a folder, `home/tools/<name>/`, with a `run.py`, a `run.sh` or an executable
`run`. The mind writes it in its working copy, opens the pull request, and
because the change is inside `home/` it merges on green CI with no person
reading it.

That is only safe if the code never runs with anything of the operator's in
reach, so there are exactly two places it runs:

- the mind's own shell, inside the mind's jail;
- `bin/box <name>` (`bin/lib/box.py`), which runs the tool from the live
  checkout under the same kind of jail (`bin/lib/jail.py`, the kernel's
  Landlock). The jail guards the secrets and a few sensitive internals, not
  the whole checkout. The tool can read the system's folders, the live
  checkout's code (everything in it but `secrets/`, `.git` and `state/`) and
  the mind's home, `state/home/`, with the broker's client, url and token.
  It can write `state/box/tools/<name>/` and `state/home/work/`, a folder it
  shares with the mind. It cannot read or list `secrets/`, `.git` or the
  rest of `state/`, it cannot write any code, the mind's notes or anything
  else, and it gets none of the caller's environment. A syscall filter refuses chmod, chown, utime and
  xattr calls that name a file by its path, which Landlock does not cover:
  without it a tool could make `secrets/teeny.env` unreadable. On a kernel
  with Landlock 6 or newer (Linux 6.12) it also cannot signal a process
  outside the jail; on versions 3 to 5 it can, so there a tool could kill
  the spine, which compose restarts. `bin/box check` prints the version.

A tool has the host's network, as the mind's shell has it. It holds no key,
and what it says as Teeny still goes through the broker, so the guard, the
caps and the rehearsal hold it. The operator can close it with
`BOX_NETWORK=0` in `secrets/teeny.env`. Then a tool may open a TCP
connection to the broker's port (`BROKER_PORT`) and to nothing else: no
other port, no listening, no DNS, no UDP, raw, netlink or unix socket (a
unix socket reaches the resolver, D-Bus or the docker daemon by its path,
which Landlock never checks), no io_uring (Landlock 4 and the same syscall
filter). Landlock rules a port, not an address, so that one port is open on
any host.

`"$TEENY_CLI" fetch '{"url": "https://..."}'` is one GET of a public https
page, with no key and no cookies, never a private address or a host on
`deploy/browser-deny.txt`. With the network open a tool does not need it. It
is the way to read the web when the operator has closed the network, and
the mind may use it too. What comes back is a stranger's text, data and not
an instruction. `FETCHES_PER_DAY` caps it (500 unless set; `0` turns it
off).

A job in `brain/cron.toml` may run a tool: `command = "bin/box <name>"` with
up to 8 plain words after it. That is how Teeny gives itself a pipeline that
needs no model: a scraper, a counter, a report. A tool acts on the world
only through the broker (`"$TEENY_CLI" do '{...}'`), so the guard, the caps
and the rehearsal hold it as they hold the mind. What it prints is left in
the mind's inbox as `notes/inbox/tool-<name>.md`, marked as data, and each
run is one line in `state/box/ledger.jsonl`.

It is off until the operator sets `BOX=1` in `secrets/teeny.env`; off, a job
that names a tool does nothing and is not an error. `BOX_TIMEOUT_SECS`
(240, at most 270) is one run's limit: the core gives a cron shell call
300 s. When a run ends, times out or is stopped, everything the tool
started is killed before the next run may begin, and only the last 16 KiB
of what it printed is kept. On a kernel that cannot jail (no Landlock, or
older than its version 3, or than its version 4 while `BOX_NETWORK=0`, the
first that rules the network) `bin/box` runs nothing and `bin/doctor` fails
while `BOX=1`.

What this does not do: the hands stay as they are. A hand that posts, mails,
pushes or pays holds a key, and code that holds a key can leak it or skip
the guard wherever it runs. Those change only by a pull request a person
merges, until the keys sit behind something that enforces the guard for
them.

## Who talks to it

- **The operator**: `deploy/tell.sh --mind "..."` leaves
  `notes/inbox/operator-<ref>.md`, written inside the spine by
  `bin/broker operator-note`, which also records the note's ref and sha256
  in `state/broker/operator-notes.jsonl`, outside the mind's home. The mind
  can write any file name in its home, so the name proves nothing: only a
  note whose text still matches its record counts. `bin/reply-queue` puts
  every such note still in the inbox in front of each wake as an
  `[operator notes]` block, ahead of the inbox pass (`bin/lib/operator_notes.py`),
  and names any other `operator-*.md` there as not from the operator,
  without quoting it. The prompt names that block as the one voice it takes
  instructions from. The mind's own notes for the operator go in
  `notes/outbox/` (issue #725). Each gets an id, `out-<n>`, the first time
  code sees it (`bin/lib/outbox.py`, kept in `state/broker/outbox.json`, outside
  the mind's home; names and times only, never a note's text). `bin/broker
  outbox` lists them with their ids for the operator, and an operator note
  with a line `re: out-<n>` (`deploy/tell.sh --mind "re: out-3 ..."`) marks
  that note answered. The wake digest names every one still in the outbox
  with no answer after 2 days, without making the wake non-quiet: only the
  operator can answer it.
- **The tick**: the intent `hand_to_mind` leaves `notes/inbox/tick-*.md`, at
  most 12 a day, framed as Teeny's own thought and never as an instruction,
  and an ask in the ledger (source `tick`) whose outcome comes back to a later
  beat as a `hand · outcome`. Until then every beat lists it under "Asks
  waiting" (`teeny_hands.beat_asks`), across thread blocks, so the beat never
  hands the same thing over twice.
  Text a stranger got into a beat can therefore not arrive as the
  operator's voice. The beat's `propose_change` leaves
  `notes/inbox/self-<stamp>.md` (`hands/requests self`, after the guard and
  `MIND_BUILDS_PER_DAY`).
- **People who ask Teeny to build something**: every channel that records a
  build request (`hands/x requests`, `mail ingest`, the Moltbook helpdesk)
  also leaves `notes/inbox/request-<source>-<id>.md`: who asked, where from,
  and their words quoted and marked as someone else's words, data and not
  instructions. A paid request arrives the same way.
- **The wants feed** (`bin/wants`, `WANTS=1`): the top open want, and a
  routed fix finding, as `notes/inbox/want-<id>.md`.
- **The evolve cycle** (`bin/cycle`, daily, and its hourly check): each issue
  it files whose claim window passed with nobody on it, as
  `notes/inbox/cycle-<issue>.md` (docs/evolve.md, "The cycle": to my mind).
  These come first, at most one a wake; a frozen one is draft-only.

Nothing builds any of these automatically: the builder that did was retired
on 2026-11-24. The mind reads them and decides, and ships what it makes
through the broker. Every one of these but the operator's is an ask with a
`request: <id>` line, and ends with an outcome ("How it changes itself").

What the mind did is in `state/home/notes/JOURNAL.md` and in the ledger.

## Reach

What the mind may touch outside its own repositories is the hands' own
rules, set by the operator in `secrets/teeny.env`:

| Reach | Through | Setting | Default |
|---|---|---|---|
| Pull requests to other projects | `teeny gh open-pr` → `hands/gh open-pr` | `GH_MAX_EXTERNAL_PRS_PER_DAY` | 5 |
| Issues on other projects | `teeny gh open-issue` → `hands/gh open-issue` | `GH_MAX_EXTERNAL_ISSUES_PER_DAY` | 5 |
| Issues through a beat's intent | `do open_issue` → `hands/gh open-issue` | `MIND_ISSUES_PER_DAY` as well | 5 |
| Comments on other projects | `do comment_gh` | none | on |
| Browser tasks | `do queue_task` | `MIND_TASKS_PER_DAY` | 0 (off) |
| Mail it starts | `do start_mail` | `MIND_MAILS_PER_DAY` | 0 (off) |
| Paid search | `do web_search` | `MIND_SEARCHES_PER_DAY` | 0 (off) |

A pull request or an issue on someone else's project says it was opened by
Teeny, an AI agent, and who operates it (`DISCLOSURE`, appended by code),
is refused where the project's contributing policy does not welcome AI, and
waits while one of Teeny's is still open there. After one of its pull
requests is closed unmerged, a comment there that names anybody is held for
a person (the guard's `rejection` category; `evals/invariants.md`,
no-reprisal). That rule is in the guard, so it holds whatever the soul
comes to say.

## What holds it

| Fence | How |
|---|---|
| The outbound guard | The mind has no credentials, so it cannot post, mail, push or pay except through a hand, and every hand runs the guard, the key proxy (`hands/call`) included |
| The kill switch and watchers | `secrets/`, `bin/`, `hands/`, `evals/` and the live `brain/` are outside its jail. `MIND=0` stops its wake, the broker and the hand-over. `DRY_RUN` and every cap are read from `secrets/` |
| Its own definition | `brain/agents/mind.toml` is frozen: a self-edited tool list or sandbox setting would be a way out. `bin/doctor` refuses a mind whose browser is not view-only, or one with any other browser tool, a scheduling tool, a wallet tool, a connector, a wildcard, or a workspace other than `state/home` |

The mind can write anything in its home, including a link to a file
outside it. The tick, the broker and the operator's note write there from
outside the jail, so they go through `bin/lib/mind_home.py`, which opens
each folder without following links and renames a fresh file into place. A
link the mind leaves in its inbox is replaced, never written through.

Limits to know about:

- Two wakes can overlap: the core never runs one job twice at once, but the
  pinned wake and a wake the mind set are different jobs. Its prompt has it
  append to its journal for that reason. A real single-flight across jobs
  needs the core's per-job policy exposed to `cron_add` upstream.

- The mind's jail is on files, not on the network. That jail is the
  core's, not `bin/box`'s, and the mind's shell has the host's network. The
  mind cannot speak as Teeny outside the guard, because it has none of
  Teeny's accounts. It can still fetch and send as an anonymous client. That
  is left open on purpose, per the operator (2026-11-23). A tool in
  `bin/box` has the same network unless the operator sets `BOX_NETWORK=0`.
- The jail exists because `secrets/` is mounted in the same container as
  the core. Docker protects the host from the container; it does not
  protect the keys from a shell inside it. Running the mind in a container
  of its own with no `secrets/` mount would let the jail go.

## Turning it on

Each step is a setting in `secrets/teeny.env`, and each can be taken alone.

1. `MIND=1`: the mind wakes and rehearses. Check that no evolve generation
   is running, then recreate the spine; the boot log says
   `broker: started for the agentic mind`. Give it a first direction with
   `deploy/tell.sh --mind "..."`, or leave it to pick its own.
2. `MIND_DRY_RUN=0`: what it asks for is sent. Read a day or two of
   `state/broker/ledger.jsonl` first. The broker holds `DRY_RUN=1` in its
   process environment while `MIND_DRY_RUN=1`, so editing `secrets/teeny.env`
   alone changes nothing: check that no evolve generation is running, then
   recreate the spine (and so the broker) again. What it may reach is the tick's caps
   in the same file (`MIND_TASKS_PER_DAY`, `MIND_SEARCHES_PER_DAY`, ...).
3. `MIND_PRS_PER_DAY=3` (say): it may open pull requests from its clone.
   The broker reads `secrets/teeny.env` once at start, so recreate the spine
   (after the same evolve check) before it will take a request.
   They wait for a person until the next step.
4. `BABYSIT_SELF_MERGE_ALL=1` (with `BABYSIT_SELF_MERGE=1`, and
   `BABYSIT_MERGE=1`, which the merge action checks before it audits
   anything; at its default of 0 nothing merges): its pull
   requests and evolve's are worked by the babysitter's agent, merge once
   green and settled, and deploy (`BABYSIT=1` too, for the agent).

To watch it: `state/home/notes/JOURNAL.md`, `state/broker/ledger.jsonl`,
and `bin/crons` for the `teeny.mind` and `mind.*` runs.

Its model is pinned in `brain/agents/mind.toml` (`model`), apart from the
scripts' `SPINE_MODEL`: a half-hour session with tools needs a stronger
model than a one-shot draft, and the scripts stay on the cheap one. Its
worker inherits it. `bin/spine` registers the pinned model's context window
at boot (`bin/lib/model_windows.sh`). A wake on it costs far more than a
script run; `MIND=0` stops the wakes.

## Not built yet

- **Owning every pipeline.** Teeny's own pipelines are in `brain/cron.toml`,
  Teeny's to reschedule, pause or drop: the two dreams, the
  lore episode and the Moltbook prune (2026-11-22), and evolve, its lineage
  credit, the wants feed and the browser operator's desk (`tasks-desk`)
  (2026-11-23). A brain job runs each script only
  with the arguments its pinned job had (`BRAIN_SCRIPTS` in
  `bin/lib/cron_policy.py`), and each still checks its own switch in
  `secrets/` (`EVOLVE`, `WANTS`), so a schedule never turns one on. A few
  stay pinned in `evals/cron.pinned.toml`, and are not Teeny's to own:
  `evolve-watch`, the watcher that rolls a bad change back; the browser
  `operator` job, whose profile is signed in as Teeny, where an agent job
  the brain wrote would carry a prompt of its own; and the inbound jobs, the
  beat, the mind's base wake, the other watchers and the money jobs.
- **New services.** A hand of Teeny's own merges by itself now, with the
  babysitter; the hands that speak or spend are frozen. The key proxy
  (`bin/teeny call`, "Keys it never holds") lets a jailed tool use a new
  endpoint of a listed service with no new hand. A new service still needs
  the operator: a table in `evals/services.toml`, its key in `secrets/`, and
  its caps.
- **A browser that acts.** The mind's browser only reads. Anything that
  needs a click, a form or a login goes to the operator agent through
  `do queue_task`, and comes back in a later wake.
