#!/usr/bin/env bash
# Tests for bin/seed-cron against a stand-in for the core's cron RPC that keeps
# its jobs in a JSON file. No OpenHuman needed; bin/test/spine_live_test.sh
# runs the same reconciliation against a real core.
#
#   bin/test/seed_cron_test.sh
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
seed="$here/../seed-cron"
scratch="$(mktemp -d "${TMPDIR:-/tmp}/teeny-seed-cron.XXXXXX")"
trap 'rm -rf "$scratch"' EXIT

failures=0
pass() { printf 'ok   %s\n' "$1"; }
fail() { printf 'FAIL %s\n' "$1" >&2; failures=$((failures + 1)); }
check() { local name="$1"; shift; if "$@"; then pass "$name"; else fail "$name"; fi; }

# The stand-in: cron_list / cron_add / cron_update / cron_remove / cron_run over
# $FAKE_JOBS, every call appended to $FAKE_CALLS.
fake="$scratch/fake-oh"
cat >"$fake" <<'FAKE'
#!/usr/bin/env bash
set -euo pipefail
method="$1"; params="${2:-}"; [ -n "$params" ] || params='{}'
printf '%s %s\n' "$method" "$params" >>"$FAKE_CALLS"
jobs="$(cat "$FAKE_JOBS")"
case "$method" in
  cron_list) printf '%s\n' "$jobs" ;;
  # FAKE_AGENT_SECS: the core's agent_timeout_secs. Unset, the core cannot be asked (the seed then leaves deadlines alone).
  config_get_agent_settings)
    [ -n "${FAKE_AGENT_SECS:-}" ] || exit 1
    jq -cn --argjson s "$FAKE_AGENT_SECS" '{agent_timeout_secs: $s}' ;;
  cron_add)
    id="job-$(( $(jq length <<<"$jobs") + $(wc -l <"$FAKE_CALLS") ))"
    job="$(jq -c --arg id "$id" '{id: $id, name, job_type, command, prompt, agent_id, session_target, schedule, enabled: true,
      next_run: (now + 3600 | todate)}' <<<"$params")"
    jq -c --argjson j "$job" '. + [$j]' <<<"$jobs" >"$FAKE_JOBS"
    printf '%s\n' "$job" ;;
  cron_update)
    # FAKE_CLAIM_ON_UPDATE=<id>: the core claims that job's slot just before
    # the update lands, and the update fences the claim (expires_ms 0).
    if [ -n "${FAKE_CLAIM_ON_UPDATE:-}" ] && [ "$(jq -r .job_id <<<"$params")" = "$FAKE_CLAIM_ON_UPDATE" ]; then
      python3 - "$TEENY_STORAGE" "$FAKE_CLAIM_ON_UPDATE" <<'PY'
import json, sqlite3, sys, time
db = sqlite3.connect(sys.argv[1])
(body,) = db.execute("select body from docs where coll = 'cron.jobs' and id = ?", (sys.argv[2],)).fetchone()
lease = f"cron/{sys.argv[2]}%2F{json.loads(body)['next_run_ms']}"
db.execute("insert into docs (coll, id, updated_ms, body) values ('tsd.leases', ?, ?, ?)",
           (lease, int(time.time() * 1000), json.dumps({"holder": "core-now", "epoch": 1, "expires_ms": 0})))
db.commit()
PY
    fi
    # A patched schedule moves the job's next run to its next slot, as the
    # core's does; here that is simply an hour from now.
    # An update of an agent job restates its run deadline, as the core's does.
    jq -c --argjson p "$params" --arg secs "${FAKE_AGENT_SECS:-}" 'map(if .id == $p.job_id then . + $p.patch +
        (if $p.patch | has("schedule") then {next_run: (now + 3600 | todate)} else {} end) +
        (if .job_type == "agent" and $secs != "" then {timeout_secs: ($secs | tonumber)} else {} end) else . end)' \
      <<<"$jobs" >"$FAKE_JOBS"
    echo '{}' ;;
  cron_remove)
    jq -c --argjson p "$params" 'map(select(.id != $p.job_id))' <<<"$jobs" >"$FAKE_JOBS"
    echo '{}' ;;
  cron_run) jq -c '{job_id, status: "queued"}' <<<"$params" ;;
  *) echo "unexpected method $method" >&2; exit 1 ;;
esac
FAKE
chmod +x "$fake"

export TEENY_CRON_BACKEND=sqlite
export TEENY_OH="$fake" FAKE_JOBS="$scratch/jobs.json" FAKE_CALLS="$scratch/calls.log"
# Never this checkout's own state or storage.
export TEENY_STATE="$scratch/state" TEENY_STORAGE="$scratch/storage.db"
unset CALENDAR_TZ
toml="$scratch/cron.toml"
pinned="$scratch/pinned.toml"
: >"$pinned"
mkdir -p "$scratch/playbooks" "$scratch/agents"
printf '+++\ndescription = "x"\noutput = "post"\n+++\ndraft it\n' >"$scratch/playbooks/morning.md"
# Agents a cron job may run: the operator as written for it, and a mind
# that is not (no scheduled_actions), to be refused.
printf 'id = "operator"\nwhen_to_use = "x"\nscheduled_actions = true\n[tools]\nnamed = ["browser"]\n' >"$scratch/agents/operator.toml"
printf 'id = "mind"\nwhen_to_use = "x"\n[tools]\nnamed = ["browser"]\n' >"$scratch/agents/mind.toml"

reset() {
  # The core's own system job is always present and never ours to touch.
  echo '[{"id":"sys-1","name":"memory_background","job_type":"flow","command":"system:memory_background","schedule":{"kind":"every"},"enabled":true}]' >"$FAKE_JOBS"
  : >"$FAKE_CALLS"
}
seed() { "$seed" --file "$toml" --pinned "$pinned" "$@" 2>"$scratch/stderr"; }
jobs() { cat "$FAKE_JOBS"; }
calls() { grep -c "^$1 " "$FAKE_CALLS" || true; }
job_field() { jq -r --arg n "$1" ".[] | select(.name == \$n) | $2" "$FAKE_JOBS"; }

# --- a first seed adds every job, shell-typed and prefixed --------------------
reset
cat >"$toml" <<'TOML'
[jobs.heartbeat]
schedule = "*/5 * * * *"
command = "bin/heartbeat"

[jobs.morning]
schedule = "0 7 * * *"
command = "bin/act morning"
tz = "Asia/Kolkata"
TOML
seed
check "adds both jobs" test "$(calls cron_add)" = 2
check "names them teeny.<name>" test "$(jobs | jq '[.[].name] | sort | join(",")')" = '"memory_background,teeny.heartbeat,teeny.morning"'
check "makes them shell jobs" test "$(job_field teeny.heartbeat .job_type)" = shell
check "stores the cron expression" test "$(job_field teeny.morning .schedule.expr)" = "0 7 * * *"
check "keeps a job's own tz" test "$(job_field teeny.morning .schedule.tz)" = Asia/Kolkata
check "defaults the tz to UTC" test "$(job_field teeny.heartbeat .schedule.tz)" = UTC
check "asks for no delivery" grep -q '"delivery":{"mode":"none"}' "$FAKE_CALLS"
check "leaves the core's system job alone" test "$(job_field memory_background .id)" = sys-1

# --- a second seed over an unchanged file does nothing -----------------------
: >"$FAKE_CALLS"
seed
check "is idempotent: no add" test "$(calls cron_add)" = 0
check "is idempotent: no update" test "$(calls cron_update)" = 0
check "is idempotent: no remove" test "$(calls cron_remove)" = 0
check "says so" grep -q '0 change(s) applied' "$scratch/stderr"

# --- a changed job is updated in place, keeping its id -----------------------
id_before="$(job_field teeny.morning .id)"
sed -i.bak 's/0 7 \* \* \*/30 6 * * */' "$toml"
: >"$FAKE_CALLS"
seed
check "updates a changed schedule" test "$(job_field teeny.morning .schedule.expr)" = "30 6 * * *"
check "updates in place (same id)" test "$(job_field teeny.morning .id)" = "$id_before"
check "touches only the changed job" test "$(calls cron_update)" = 1

# --- a job dropped from the file is removed; the system job stays ------------
cat >"$toml" <<'TOML'
[jobs.heartbeat]
schedule = "*/5 * * * *"
command = "bin/heartbeat"
TOML
seed
check "removes a job no longer in the file" test -z "$(job_field teeny.morning .id)"
check "still leaves the system job" test "$(job_field memory_background .id)" = sys-1

# --- enabled = false: added, then switched off; flipping back re-enables -----
reset
cat >"$toml" <<'TOML'
[jobs.paused]
schedule = "0 * * * *"
command = "bin/heartbeat"
enabled = false
TOML
seed
check "adds a disabled job switched off" test "$(job_field teeny.paused .enabled)" = false
sed -i.bak 's/enabled = false/enabled = true/' "$toml"
seed
check "re-enables it when the file does" test "$(job_field teeny.paused .enabled)" = true

# --- duplicates of one name collapse to one -----------------------------------
reset
jq -c '. + [
  {id:"d1",name:"teeny.heartbeat",job_type:"shell",command:"bin/heartbeat",schedule:{kind:"cron",expr:"*/5 * * * *",tz:"UTC"},enabled:true},
  {id:"d2",name:"teeny.heartbeat",job_type:"shell",command:"bin/heartbeat",schedule:{kind:"cron",expr:"*/5 * * * *",tz:"UTC"},enabled:true}]' \
  "$FAKE_JOBS" >"$scratch/j" && mv "$scratch/j" "$FAKE_JOBS"
printf '[jobs.heartbeat]\nschedule = "*/5 * * * *"\ncommand = "bin/heartbeat"\n' >"$toml"
seed
check "keeps one of two same-named jobs" test "$(jobs | jq '[.[] | select(.name == "teeny.heartbeat")] | length')" = 1

# --- CALENDAR_TZ is the default when the file names none ---------------------
reset
CALENDAR_TZ=Europe/Berlin seed
check "falls back to CALENDAR_TZ" test "$(job_field teeny.heartbeat .schedule.tz)" = Europe/Berlin

# --- --dry-run plans without calling anything that writes ---------------------
reset
seed --dry-run
check "dry run adds nothing" test "$(calls cron_add)" = 0
check "dry run reports the plan" grep -q 'add.*teeny.heartbeat' "$scratch/stderr"

# --- the file is validated before the core is asked anything -----------------
refuses() {
  local name="$1" body="$2"
  reset
  printf '%s\n' "$body" >"$toml"
  if seed; then fail "$name"; elif [ "$(calls cron_add)" = 0 ]; then pass "$name"; else fail "$name (still wrote)"; fi
}
refuses "refuses a command outside bin/" $'[jobs.x]\nschedule = "*/5 * * * *"\ncommand = "curl https://example.com"'
refuses "refuses a bin/ path that climbs out" $'[jobs.x]\nschedule = "*/5 * * * *"\ncommand = "bin/../secrets/run"'
refuses "refuses a four-field schedule" $'[jobs.x]\nschedule = "* * * *"\ncommand = "bin/heartbeat"'
refuses "refuses an unknown job key" $'[jobs.x]\nschedule = "*/5 * * * *"\ncommand = "bin/heartbeat"\nprompt = "post something"'
refuses "refuses an uppercase name" $'[jobs.X]\nschedule = "*/5 * * * *"\ncommand = "bin/heartbeat"'
refuses "refuses a non-boolean enabled" $'[jobs.x]\nschedule = "*/5 * * * *"\ncommand = "bin/heartbeat"\nenabled = "no"'

# --- the rules Teeny cannot edit: what a brain job runs, how often, how many ---
refuses "refuses a job every minute" $'[jobs.x]\nschedule = "* * * * *"\ncommand = "bin/heartbeat"'
refuses "refuses a job every 3 minutes" $'[jobs.x]\nschedule = "*/3 * * * *"\ncommand = "bin/heartbeat"'
refuses "refuses two firings 2 minutes apart" $'[jobs.x]\nschedule = "0,2 9 * * *"\ncommand = "bin/heartbeat"'
refuses "refuses a brain job running any other bin/ script" $'[jobs.x]\nschedule = "*/5 * * * *"\ncommand = "bin/spine"'
refuses "refuses bin/act with a playbook that does not exist" $'[jobs.x]\nschedule = "*/5 * * * *"\ncommand = "bin/act nope"'
refuses "refuses bin/act with a path for a playbook" $'[jobs.x]\nschedule = "*/5 * * * *"\ncommand = "bin/act ../secrets"'
refuses "refuses more bin/act runs a day than the budget" \
  $'[jobs.a]\nschedule = "*/5 * * * *"\ncommand = "bin/act morning"\n[jobs.b]\nschedule = "*/5 * * * *"\ncommand = "bin/act morning"'
many=""
for i in $(seq 1 61); do many+=$'[jobs.j'"$i"$']\nschedule = "0 * * * *"\ncommand = "bin/heartbeat"\n'; done
refuses "refuses more than 60 jobs" "$many"

reset
printf '[jobs.a]\nschedule = "*/5 * * * *"\ncommand = "bin/act morning"\nenabled = false\n[jobs.b]\nschedule = "*/5 * * * *"\ncommand = "bin/act morning"\n' >"$toml"
seed
check "a disabled job does not count against the bin/act budget" test "$(calls cron_add)" = 2

# --- pinned jobs: always merged in, never redefined -----------------------------
printf '[jobs.watch]\nschedule = "0 * * * *"\ncommand = "bin/doctor --live"\n' >"$pinned"
reset
printf '[jobs.heartbeat]\nschedule = "*/5 * * * *"\ncommand = "bin/heartbeat"\n' >"$toml"
seed
check "seeds the pinned jobs beside the brain's" test "$(job_field teeny.watch .command)" = "bin/doctor --live"
printf '' >"$toml"
seed
check "keeps the pinned jobs when the brain drops every job of its own" test -n "$(job_field teeny.watch .id)"
check "and removes the brain's heartbeat when the brain drops it" test -z "$(job_field teeny.heartbeat .id)"
refuses "refuses a brain job that takes a pinned job's name" $'[jobs.watch]\nschedule = "0 * * * *"\ncommand = "bin/heartbeat"'
# The cap is on the brain's own jobs: the operator's pinned ones (the mind's
# tick, the inbound jobs) never crowd Teeny out of its 24.
full=""
for i in $(seq 1 24); do full+=$'[jobs.j'"$i"$']\nschedule = "0 * * * *"\ncommand = "bin/heartbeat"\n'; done
reset
printf '%s' "$full" >"$toml"
if seed >/dev/null; then pass "the pinned jobs do not count against the brain's 24"; else fail "the pinned jobs do not count against the brain's 24: $(cat "$scratch/stderr")"; fi

# A job that moves from the pinned file to the brain's, as written (evolve,
# 2026-11-23), is the same core job: both files name it teeny.<name>, so the
# box keeps it, its id and its next run; nothing is added, removed or orphaned.
reset
printf '[jobs.evolve]\nschedule = "40 2,14 * * *"\ntz = "Asia/Kolkata"\ncommand = "bin/evolve run --scheduled --detach"\n' >"$pinned"
: >"$toml"
seed
id_before="$(job_field teeny.evolve .id)"
: >"$pinned"
printf '[jobs.evolve]\nschedule = "40 2,14 * * *"\ntz = "Asia/Kolkata"\ncommand = "bin/evolve run --scheduled --detach"\n' >"$toml"
: >"$FAKE_CALLS"
seed
check "a job moved from the pinned file to the brain's is kept as it is" \
  test "$(calls cron_add)/$(calls cron_update)/$(calls cron_remove)" = 0/0/0
check "under its one name and id" test "$(jobs | jq -c '[.[] | select(.name == "teeny.evolve") | .id]')" = "[\"$id_before\"]"
: >"$pinned"

# --- agent jobs: an agent written to act on a schedule, with a prompt ------------
reset
printf '[jobs.operator]\nschedule = "0 */2 * * *"\nagent = "operator"\nprompt = "build the next job"\n' >"$toml"
seed
check "adds an agent job" test "$(job_field teeny.operator .job_type)" = agent
check "names its agent" test "$(job_field teeny.operator .agent_id)" = operator
check "stores its prompt" test "$(job_field teeny.operator .prompt)" = "build the next job"
check "runs it in its own session" test "$(job_field teeny.operator .session_target)" = isolated
check "gives an agent job no command" test "$(job_field teeny.operator .command)" = null
: >"$FAKE_CALLS"
seed
check "an unchanged agent job is kept" test "$(calls cron_add)$(calls cron_update)$(calls cron_remove)" = 000
# A kept agent job whose run deadline is not the core's (one added before the setting existed) is patched
# once, with nothing else changed; then it is kept like any other.
export FAKE_AGENT_SECS=1500
: >"$FAKE_CALLS"
seed
check "a kept agent job with a stale run deadline is patched" test "$(calls cron_add)$(calls cron_update)$(calls cron_remove)" = 010
check "and holds the core's deadline now" test "$(job_field teeny.operator .timeout_secs)" = 1500
: >"$FAKE_CALLS"
seed
check "and is then left alone" test "$(calls cron_add)$(calls cron_update)$(calls cron_remove)" = 000
unset FAKE_AGENT_SECS
id_before="$(job_field teeny.operator .id)"
printf '[jobs.operator]\nschedule = "0 */2 * * *"\nagent = "operator"\nprompt = "build something else"\n' >"$toml"
seed
check "updates a changed prompt in place" test "$(job_field teeny.operator .prompt)" = "build something else"
check "keeps the agent job's id" test "$(job_field teeny.operator .id)" = "$id_before"
printf '[jobs.operator]\nschedule = "0 */2 * * *"\ncommand = "bin/heartbeat"\n' >"$toml"
: >"$FAKE_CALLS"
seed
check "a job that changes kind is replaced (removed)" test "$(calls cron_remove)" = 1
check "a job that changes kind is replaced (added)" test "$(job_field teeny.operator .job_type)" = shell
check "and is now a shell job with its command" test "$(job_field teeny.operator .command)" = bin/heartbeat

refuses "refuses an agent no cron job may run" $'[jobs.x]\nschedule = "0 * * * *"\nagent = "act"\nprompt = "p"'
mv "$scratch/agents/mind.toml" "$scratch/mind.toml.away"
refuses "refuses an allowed agent the brain does not define" $'[jobs.x]\nschedule = "0 * * * *"\nagent = "mind"\nprompt = "p"'
mv "$scratch/mind.toml.away" "$scratch/agents/mind.toml"
refuses "refuses an agent without scheduled_actions" $'[jobs.x]\nschedule = "0 * * * *"\nagent = "mind"\nprompt = "p"'
refuses "refuses an agent job without a prompt" $'[jobs.x]\nschedule = "0 * * * *"\nagent = "operator"'
refuses "refuses an agent job with an empty prompt" $'[jobs.x]\nschedule = "0 * * * *"\nagent = "operator"\nprompt = "  "'
refuses "refuses a job with both a command and an agent" $'[jobs.x]\nschedule = "0 * * * *"\nagent = "operator"\nprompt = "p"\ncommand = "bin/heartbeat"'
refuses "refuses more agent runs a day than the budget" \
  $'[jobs.a]\nschedule = "*/5 * * * *"\nagent = "operator"\nprompt = "p"\n[jobs.b]\nschedule = "*/10 * * * *"\nagent = "operator"\nprompt = "p"'
printf 'id = "operator"\nwhen_to_use = "x"\nscheduled_actions = true\n[tools]\nnamed = ["*"]\n' >"$scratch/agents/operator.toml"
refuses "refuses an agent whose tools are the wildcard" $'[jobs.x]\nschedule = "0 * * * *"\nagent = "operator"\nprompt = "p"'
printf 'id = "operator"\nwhen_to_use = "x"\nscheduled_actions = true\n[tools]\nnamed = ["browser"]\n' >"$scratch/agents/operator.toml"
printf '[jobs.pinned-operator]\nschedule = "0 */2 * * *"\nagent = "operator"\nprompt = "p"\n' >"$pinned"
reset
printf '' >"$toml"
seed
check "a pinned agent job reads its agent from the brain" test "$(job_field teeny.pinned-operator .agent_id)" = operator
: >"$pinned"

# --- a job whose next run passed while the box was down is re-armed --------------
# 2026-11-11: the box rebooted mid-run and three jobs kept a next_run in the
# past for over an hour (the dead run's claim held their slot). Seeding at
# boot patches the same schedule back, which moves next_run to the next slot.
ago() { jq -rn --argjson s "$1" 'now - $s | floor | todate'; }
stale_jobs() { # one job per NAME:NEXT_RUN_SECONDS_AGO:ENABLED, all on */5
  local spec name secs enabled
  reset
  for spec in "$@"; do
    IFS=: read -r name secs enabled <<<"$spec"
    jq -c --arg n "$name" --arg t "$(ago "$secs")" --argjson e "$enabled" '. + [{id: ("id-" + $n), name: $n,
      job_type: "shell", command: "bin/heartbeat", schedule: {kind: "cron", expr: "*/5 * * * *", tz: "UTC"},
      enabled: $e, next_run: $t}]' "$FAKE_JOBS" >"$scratch/j" && mv "$scratch/j" "$FAKE_JOBS"
  done
  : >"$FAKE_CALLS"
}
printf '[jobs.heartbeat]\nschedule = "*/5 * * * *"\ncommand = "bin/heartbeat"\n[jobs.late]\nschedule = "*/5 * * * *"\ncommand = "bin/heartbeat"\n[jobs.soon]\nschedule = "*/5 * * * *"\ncommand = "bin/heartbeat"\n[jobs.off]\nschedule = "*/5 * * * *"\ncommand = "bin/heartbeat"\nenabled = false\n' >"$toml"
stale_jobs teeny.heartbeat:-120:true teeny.late:4500:true teeny.soon:60:true teeny.off:4500:false
jq -c '. + [{id: "sys-2", name: "memory_digest", job_type: "flow", command: "system:digest",
  schedule: {kind: "cron", expr: "0 * * * *"}, enabled: true, next_run: "2026-01-01T00:00:00Z"}]' \
  "$FAKE_JOBS" >"$scratch/j" && mv "$scratch/j" "$FAKE_JOBS"
late_was="$(job_field teeny.late .next_run)"
seed
check "re-arms an enabled job whose next run is long past" \
  grep -qF "[seed-cron] rearm teeny.late (next_run was $late_was)" "$scratch/stderr"
check "by patching the same schedule back" \
  grep -qF 'cron_update {"job_id":"id-teeny.late","patch":{"schedule":{"kind":"cron","expr":"*/5 * * * *","tz":"UTC"}}}' "$FAKE_CALLS"
check "which moves its next run to the future" \
  test "$(jq -r '.[] | select(.name == "teeny.late") | .next_run | fromdateiso8601 > now' "$FAKE_JOBS")" = true
check "re-arms only that job" test "$(calls cron_update)" = 1
check "leaves a job a minute late alone (the grace)" bash -c "! grep -q 'rearm teeny.soon' '$scratch/stderr'"
check "leaves a disabled job alone" bash -c "! grep -q 'rearm teeny.off' '$scratch/stderr'"
check "leaves the core's own jobs alone" bash -c "! grep -q 'rearm memory_digest' '$scratch/stderr'"
check "does not count a re-arm as a change to the schedule" grep -q '0 change(s) applied' "$scratch/stderr"
: >"$FAKE_CALLS"
seed
check "a re-armed job is not re-armed again" test "$(calls cron_update)" = 0

stale_jobs teeny.heartbeat:4500:true teeny.late:0:true teeny.soon:0:true teeny.off:0:false
seed --dry-run
check "--dry-run reports a re-arm" grep -q 'rearm teeny.heartbeat (next_run was' "$scratch/stderr"
check "--dry-run does not re-arm" test "$(calls cron_update)" = 0

# A job seeding changes anyway gets its schedule (and a fresh next run) from the update.
stale_jobs teeny.heartbeat:4500:true teeny.late:0:true teeny.soon:0:true teeny.off:0:false
jq -c 'map(if .name == "teeny.heartbeat" then .command = "bin/old" else . end)' "$FAKE_JOBS" >"$scratch/j" && mv "$scratch/j" "$FAKE_JOBS"
seed
check "an updated job is not re-armed on top" test "$(calls cron_update)" = 1
check "and is updated" grep -q '^\[seed-cron\] update  teeny.heartbeat' "$scratch/stderr"

# --- a daily slot missed across a restart is caught up, once -----------------------
# 2026-11-13 and 11-14: a deploy restarted the spine while teeny.self-improve
# was running; this boot's re-arm moved it to tomorrow and the day's run was
# lost. A job with `catch_up = true` is run once now instead (bin/lib/catch_up.py).
export TEENY_STATE="$scratch/state" TEENY_STORAGE="$scratch/storage.db" TEENY_QUIET_HOURS=off
mkdir -p "$TEENY_STATE"
# The core's storage as it would be: the jobs the fake knows, by id, no runs.
storage_from_fake() {
  rm -f "$TEENY_STORAGE"
  python3 - "$FAKE_JOBS" "$TEENY_STORAGE" "${LIVE_CLAIMS:-}" <<'PY'
import datetime as dt, json, sqlite3, sys, time
jobs = json.load(open(sys.argv[1]))
live = [i for i in sys.argv[3].split(",") if i]
db = sqlite3.connect(sys.argv[2])
db.execute("create table docs (scope text default '', coll text, id text, created_ms integer default 0,"
           " updated_ms integer default 0, deleted integer default 0, body text)")
for job in jobs:
    if not job.get("next_run"):
        continue
    next_ms = int(dt.datetime.fromisoformat(job["next_run"].replace("Z", "+00:00")).timestamp() * 1000)
    body = {"name": job["name"], "enabled": job["enabled"], "next_run_ms": next_ms, "schedule": job["schedule"]}
    db.execute("insert into docs (coll, id, body) values ('cron.jobs', ?, ?)", (job["id"], json.dumps(body)))
    if job["id"] in live:  # a run the core claimed at boot, renewing its claim
        now_ms = int(time.time() * 1000)
        lease = {"holder": "t", "epoch": 1, "expires_ms": now_ms + 7_200_000}
        db.execute("insert into docs (coll, id, updated_ms, body) values ('tsd.leases', ?, ?, ?)",
                   (f"cron/{job['id']}%2F{next_ms}", now_ms, json.dumps(lease)))
db.commit()
PY
}
# A daily job at the minute eight minutes ago (UTC), next run still on it.
slot="$(date -u -d '-8 minutes' '+%M %H')"
printf '[jobs.daily]\nschedule = "%s * * *"\ncommand = "bin/heartbeat"\ncatch_up = true\n[jobs.plain]\nschedule = "%s * * *"\ncommand = "bin/heartbeat"\n' "$slot" "$slot" >"$toml"
reset
for n in daily plain; do
  jq -c --arg n "teeny.$n" --arg t "$(ago 480)" --arg e "$slot * * *" '. + [{id: ("id-" + $n), name: $n,
    job_type: "shell", command: "bin/heartbeat", schedule: {kind: "cron", expr: $e, tz: "UTC"},
    enabled: true, next_run: $t}]' "$FAKE_JOBS" >"$scratch/j" && mv "$scratch/j" "$FAKE_JOBS"
done
: >"$FAKE_CALLS"
storage_from_fake
seed --dry-run
check "--dry-run reports the catch-up" grep -q 'catch up teeny.daily' "$scratch/stderr"
check "--dry-run runs nothing" test "$(calls cron_run)" = 0
seed
check "re-arms both missed jobs" test "$(calls cron_update)" = 2
check "catches up the one with catch_up, at boot" grep -qF 'cron_run {"job_id":"id-teeny.daily"}' "$FAKE_CALLS"
check "with one run" test "$(calls cron_run)" = 1
check "and says so" grep -q 'caught up teeny.daily (its .* slot)' "$scratch/stderr"
check "leaves the other to its next slot" bash -c "! grep -q 'id-teeny.plain\"}' <(grep '^cron_run' '$FAKE_CALLS')"
: >"$FAKE_CALLS"
seed
check "never runs the same slot twice across boots" test "$(calls cron_run)" = 0
# The re-arm moved both to their next run (the fake: an hour on); storage follows.
storage_from_fake
seed
check "nor once the re-arm has moved it on" test "$(calls cron_run)" = 0
# A job seeding adds now has no slot of its own to catch up.
printf '[jobs.fresh]\nschedule = "%s * * *"\ncommand = "bin/heartbeat"\ncatch_up = true\n' "$slot" >"$toml"
reset
storage_from_fake
seed
storage_from_fake
seed
check "a job just added is not caught up" test "$(calls cron_run)" = 0
# The boot race: the core serves before seeding, polls at once and claims a
# slot that passed while the box was down. Re-arming it would fence that
# claim (the run goes on, unrecorded) and catch-up would start a second copy.
printf '[jobs.snap]\nschedule = "%s * * *"\ncommand = "bin/heartbeat"\ncatch_up = true\n' "$slot" >"$toml"
reset
jq -c --arg t "$(ago 480)" --arg e "$slot * * *" '. + [{id: "id-teeny.snap", name: "teeny.snap",
  job_type: "shell", command: "bin/heartbeat", schedule: {kind: "cron", expr: $e, tz: "UTC"},
  enabled: true, next_run: $t}]' "$FAKE_JOBS" >"$scratch/j" && mv "$scratch/j" "$FAKE_JOBS"
LIVE_CLAIMS=id-teeny.snap storage_from_fake
: >"$FAKE_CALLS"
seed
check "a job whose slot a live run holds at boot is not re-armed" test "$(calls cron_update)" = 0
check "nor caught up" test "$(calls cron_run)" = 0
check "and seeding says a recent claim holds it" grep -q 'running teeny.snap (held by a recent claim' "$scratch/stderr"
# The same race inside the window: the core claims after the live read,
# before the re-arm lands. The re-arm fences that claim; no second copy.
reset
jq -c --arg t "$(ago 480)" --arg e "$slot * * *" '. + [{id: "id-teeny.snap", name: "teeny.snap",
  job_type: "shell", command: "bin/heartbeat", schedule: {kind: "cron", expr: $e, tz: "UTC"},
  enabled: true, next_run: $t}]' "$FAKE_JOBS" >"$scratch/j" && mv "$scratch/j" "$FAKE_JOBS"
rm -f "$TEENY_STATE/catch-up.json"
storage_from_fake
: >"$FAKE_CALLS"
FAKE_CLAIM_ON_UPDATE=id-teeny.snap seed
check "a claim taken while the job is re-armed is never caught up" test "$(calls cron_run)" = 0
check "and seeding says the core claimed it meanwhile" grep -q 'claimed teeny.snap' "$scratch/stderr"
storage_from_fake
: >"$FAKE_CALLS"
seed
check "nor at the next boot" test "$(calls cron_run)" = 0
unset TEENY_QUIET_HOURS
rm -f "$TEENY_STORAGE"

refuses "refuses a catch-up window as long as the gap between slots" \
  $'[jobs.x]\nschedule = "0 9,15 * * *"\ncommand = "bin/heartbeat"\ncatch_up = true'
refuses "refuses a catch-up window on a job every hour" \
  $'[jobs.x]\nschedule = "0 * * * *"\ncommand = "bin/heartbeat"\ncatch_up = true\ncatch_up_hours = 1'
refuses "refuses catch_up_hours without catch_up" \
  $'[jobs.x]\nschedule = "0 9 * * *"\ncommand = "bin/heartbeat"\ncatch_up_hours = 3'
refuses "refuses a catch-up window over 12 hours" \
  $'[jobs.x]\nschedule = "0 9 * * *"\ncommand = "bin/heartbeat"\ncatch_up = true\ncatch_up_hours = 13'
refuses "refuses a catch-up window that a cut-off catch-up's claim (2 h) could carry into the next slot" \
  $'[jobs.x]\nschedule = "20 9,15 * * *"\ncommand = "bin/heartbeat"\ncatch_up = true\ncatch_up_hours = 5'
refuses "refuses catch-up on a schedule with named days" \
  $'[jobs.x]\nschedule = "0 9 * * MON"\ncommand = "bin/heartbeat"\ncatch_up = true'
refuses "refuses catch-up when day of month and day of week are both set" \
  $'[jobs.x]\nschedule = "0 9 1 * 1"\ncommand = "bin/heartbeat"\ncatch_up = true'
printf '+++\ndescription = "x"\noutput = "hand:moltbook comment"\nsurface = "moltbook"\n+++\nx\n' >"$scratch/playbooks/chatty.md"
refuses_check() {
  local name="$1" body="$2"
  printf '%s\n' "$body" >"$toml"
  if seed --check; then fail "$name"; else pass "$name"; fi
}
refuses_check "--check refuses catch-up on a playbook that posts" \
  $'[jobs.x]\nschedule = "0 9 * * *"\ncommand = "bin/act morning"\ncatch_up = true'
refuses_check "--check refuses catch-up on a playbook that comments" \
  $'[jobs.x]\nschedule = "0 9 * * *"\ncommand = "bin/act chatty"\ncatch_up = true'
printf '+++\ndescription = "x"\noutput = "hand:x peer-suggest"\n+++\nx\n' >"$scratch/playbooks/outward.md"
refuses_check "--check refuses catch-up on a playbook that quotes on X through a hands/x verb" \
  $'[jobs.x]\nschedule = "0 9 * * *"\ncommand = "bin/act outward"\ncatch_up = true'
printf '+++\ndescription = "x"\n+++\nx\n' >"$scratch/playbooks/vague.md"
refuses_check "--check refuses catch-up on a playbook that names no output" \
  $'[jobs.x]\nschedule = "0 9 * * *"\ncommand = "bin/act vague"\ncatch_up = true'
# A playbook edit must never fail a boot: there catch-up is just switched off.
for book in chatty vague; do
  reset
  printf '[jobs.x]\nschedule = "0 9 * * *"\ncommand = "bin/act %s"\ncatch_up = true\n' "$book" >"$toml"
  if seed; then pass "a boot seeds a $book playbook's job anyway"; else fail "a boot seeds a $book playbook's job anyway"; fi
  check "with catch-up off, and says so ($book)" grep -q "catch-up off for teeny.x" "$scratch/stderr"
  check "and the job is there ($book)" test "$(job_field teeny.x .command)" = "bin/act $book"
done
# The studio's slots: `bin/studio --slot NAME [--legacy PLAYBOOK] --detach`, the
# legacy one a playbook the studio replaced, and never caught up or made up.
reset
printf '[jobs.s]\nschedule = "30 9 * * *"\ncommand = "bin/studio --slot 0930 --legacy morning --detach"\n[jobs.t]\nschedule = "0 23 * * *"\ncommand = "bin/studio --slot 2300 --detach"\n' >"$toml"
if seed --check; then pass "accepts a studio slot, with or without its legacy playbook"; else fail "accepts a studio slot, with or without its legacy playbook"; fi
refuses "refuses a studio slot whose legacy playbook the studio did not replace" \
  $'[jobs.s]\nschedule = "30 9 * * *"\ncommand = "bin/studio --slot 0930 --legacy chatty --detach"'
refuses "refuses a legacy playbook that is not there" \
  $'[jobs.s]\nschedule = "30 9 * * *"\ncommand = "bin/studio --slot 0930 --legacy take --detach"'
refuses "refuses a preview or a forced slot from cron" \
  $'[jobs.s]\nschedule = "30 9 * * *"\ncommand = "bin/studio --dry-run --slot 0930 --detach"'
refuses "refuses a slot name that is not a short lowercase word" \
  $'[jobs.s]\nschedule = "30 9 * * *"\ncommand = "bin/studio --slot Morning_Post --detach"'
refuses "refuses catch-up on a studio slot: it posts" \
  $'[jobs.s]\nschedule = "30 9 * * *"\ncommand = "bin/studio --slot 0930 --detach"\ncatch_up = true'
refuses "refuses make_up_hours on a studio slot" \
  $'[jobs.s]\nschedule = "30 9 * * *"\ncommand = "bin/studio --slot 0930 --detach"\nmake_up_hours = 3'
# A studio run outlasts the 300 s the core gives a cron call, which then kills
# and retries it (review of PR #379): a slot runs detached, or not at all.
refuses "refuses a studio slot that would run in the foreground" \
  $'[jobs.s]\nschedule = "30 9 * * *"\ncommand = "bin/studio --slot 0930 --legacy morning"'
# A slot every run of which failed on the model provider may be made up
# (`make_up_hours`), on a playbook that speaks too: its post was never made.
refuses "refuses make_up_hours on a job that is not a playbook" \
  $'[jobs.x]\nschedule = "0 9 * * *"\ncommand = "bin/heartbeat"\nmake_up_hours = 3'
refuses "refuses a make-up window over 6 hours" \
  $'[jobs.x]\nschedule = "0 9 * * *"\ncommand = "bin/act morning"\nmake_up_hours = 7'
refuses "refuses a make-up window as long as the gap between slots" \
  $'[jobs.x]\nschedule = "0 9,12 * * *"\ncommand = "bin/act morning"\nmake_up_hours = 1'
printf '[jobs.x]\nschedule = "0 9 * * *"\ncommand = "bin/act chatty"\nmake_up_hours = 3\n' >"$toml"
if seed --check; then pass "--check allows make_up_hours on a playbook that comments"; else fail "--check allows make_up_hours on a playbook that comments"; fi
check "and it becomes the job's make_up_secs, with no catch-up" bash -c "
  python3 '$here/../lib/cron_policy.py' '$toml' /dev/null | jq -e '.[0].make_up_secs == 10800 and .[0].catch_up_secs == 0' >/dev/null"
printf '[jobs.bills]\nschedule = "5 1 * * *"\ncommand = "bin/pay-bills"\ncatch_up = true\n' >"$pinned"
refuses "refuses catch-up on a pinned job that moves money" ''
: >"$pinned"
refuses "refuses a non-boolean catch_up" \
  $'[jobs.x]\nschedule = "0 9 * * *"\ncommand = "bin/heartbeat"\ncatch_up = "yes"'

# --- --check validates without asking the core anything --------------------------
reset
printf '[jobs.heartbeat]\nschedule = "*/5 * * * *"\ncommand = "bin/heartbeat"\n' >"$toml"
seed --check
check "--check reads nothing from the core" test ! -s "$FAKE_CALLS"
check "--check says the file is valid" grep -q 'is valid' "$scratch/stderr"

# --- the repository's own schedule file is valid ------------------------------
reset
"$seed" --dry-run --file "$here/../../brain/cron.toml" --pinned "$here/../../evals/cron.pinned.toml" 2>"$scratch/stderr"
check "brain/cron.toml parses and plans" grep -q 'teeny.heartbeat' "$scratch/stderr"
check "and the mind's tick is pinned beside it" grep -q 'teeny.tick' "$scratch/stderr"
check "and its nightly dream" grep -qE 'teeny\.dream +0 2 \* \* \* .*bin/dream --detach' "$scratch/stderr"
check "and its midday one" grep -qE 'teeny\.dream-midday +0 14 \* \* \* .*bin/dream --light --detach' "$scratch/stderr"
check "and the receipts after each" grep -qE 'teeny\.receipts +30 2,14 \* \* \*' "$scratch/stderr"
check "and no reflection of its own any more" bash -c "! grep -q 'teeny.reflect' '$scratch/stderr'"
check "and the health check, every 15 minutes" grep -qE 'teeny\.health +\*/15 \* \* \* \* .* bin/health' "$scratch/stderr"
check "and Teeny listens to the world twice a day, before the take and before the evening" \
  grep -qE 'teeny\.world-scan +5 13,22 \* \* \* Asia/Kolkata bin/act world-scan' "$scratch/stderr"
check "and world-scan catches up a slot a restart cut off" bash -c "
  python3 '$here/../lib/cron_policy.py' '$here/../../brain/cron.toml' '$here/../../evals/cron.pinned.toml' |
    jq -e '.[] | select(.name == \"teeny.world-scan\") | .catch_up_secs > 0' >/dev/null"
# 2026-11-24: the builder is retired; the agentic mind ships things itself.
check "and none of the builder's jobs is planned any more" bash -c "
  python3 '$here/../lib/cron_policy.py' '$here/../../brain/cron.toml' '$here/../../evals/cron.pinned.toml' |
    jq -e '[.[] | select(.name | IN(\"teeny.builder\", \"teeny.build-ship\", \"teeny.build-idea\",
      \"teeny.pick-request\", \"teeny.self-improve\")) ] | length == 0' >/dev/null"
check "and the real schedule passes the check without them" \
  "$seed" --check --file "$here/../../brain/cron.toml" --pinned "$here/../../evals/cron.pinned.toml"

# --- a live core still holding the retired builder's jobs loses them at the next seed ---
reset
jq -c '. + [
  {id: "old-1", name: "teeny.builder", job_type: "agent", agent_id: "builder", prompt: "Build the job on your desk",
   session_target: "isolated", schedule: {kind: "cron", expr: "10 */2 * * *", tz: "UTC"}, enabled: true},
  {id: "old-2", name: "teeny.build-ship", job_type: "shell", command: "bin/build-ship",
   schedule: {kind: "cron", expr: "*/30 * * * *", tz: "UTC"}, enabled: true},
  {id: "old-3", name: "teeny.build-idea", job_type: "shell", command: "bin/act build-idea",
   schedule: {kind: "cron", expr: "50 22 * * *", tz: "Asia/Kolkata"}, enabled: true},
  {id: "old-4", name: "teeny.pick-request", job_type: "shell", command: "bin/act pick-request",
   schedule: {kind: "cron", expr: "20 9,15 * * *", tz: "Asia/Kolkata"}, enabled: true},
  {id: "old-5", name: "teeny.self-improve", job_type: "shell", command: "bin/act self-improve",
   schedule: {kind: "cron", expr: "10 15 * * *", tz: "Asia/Kolkata"}, enabled: true}]' "$FAKE_JOBS" >"$scratch/jobs.tmp"
mv "$scratch/jobs.tmp" "$FAKE_JOBS"
printf '[jobs.heartbeat]\nschedule = "*/5 * * * *"\ncommand = "bin/heartbeat"\n' >"$toml"
seed
check "seeding removes the retired builder jobs from the core" \
  test "$(jobs | jq -c '[.[].name] | sort')" = '["memory_background","teeny.heartbeat"]'
check "one remove each" test "$(calls cron_remove)" = 5
check "and no X post job, nor the bill payer, catches up" bash -c "
  python3 '$here/../lib/cron_policy.py' '$here/../../brain/cron.toml' '$here/../../evals/cron.pinned.toml' |
    jq -e '[.[] | select(.name | IN(\"teeny.studio-0430\", \"teeny.studio-1500\",
      \"teeny.studio-sunday\", \"teeny.studio-2300\", \"teeny.shiplog\",
      \"teeny.pay-bills\")) | .catch_up_secs] | length == 6 and all(. == 0)' >/dev/null"
check "and no job that must follow another, or be followed, catches up out of order" bash -c "
  python3 '$here/../lib/cron_policy.py' '$here/../../brain/cron.toml' '$here/../../evals/cron.pinned.toml' |
    jq -e '[.[] | select(.name | IN(\"teeny.evolve\", \"teeny.evolve-credit\", \"teeny.dream\",
      \"teeny.dream-midday\", \"teeny.receipts\")) | .catch_up_secs] | length == 5 and all(. == 0)' >/dev/null"
check "and the Moltbook evening audit makes up a slot the model provider lost" bash -c "
  python3 '$here/../lib/cron_policy.py' '$here/../../brain/cron.toml' '$here/../../evals/cron.pinned.toml' |
    jq -e '[.[] | select(.name == \"teeny.moltbook-evening\") | .make_up_secs] | length == 1 and all(. > 0)' >/dev/null"
check "and no X post makes one up: a late post would take the next one's eight-hour room" bash -c "
  python3 '$here/../lib/cron_policy.py' '$here/../../brain/cron.toml' '$here/../../evals/cron.pinned.toml' |
    jq -e '[.[] | select(.name | startswith(\"teeny.studio-\")) | .make_up_secs] | length == 4 and all(. == 0)' >/dev/null"
# shipped shared 19:30 with moltbook-evening and never ran once on the box
# (2026-11-11 to 11-13) while moltbook-evening ran every day.
check "and no two of its enabled jobs fire on the same schedule" bash -c "
  python3 '$here/../lib/cron_policy.py' '$here/../../brain/cron.toml' /dev/null |
    jq -e '[.[] | select(.enabled) | [.expr, .tz]] | (length == (unique | length))' >/dev/null"

# --- native playbooks: `run = "native"` seeds an agent job, bin/act ones stay shell jobs ---
# The playbook keeps its job in cron.toml as `bin/act <name>` (schedule, catch-up
# and make-up rules all read it there); the seed turns it into an agent turn of
# the playbook's own agent, with the playbook's message (bin/lib/native_playbook.py).
printf '+++\ndescription = "a native test"\noutput = "post"\nrun = "native"\nmax_per_day = 2\nmax_per_run = 2\n[[inputs]]\nname = "slot"\nrun = "hands/x slot"\nrequired = true\n+++\nwrite one short post\n' >"$scratch/playbooks/native-post.md"
printf '+++\ndescription = "a native note"\noutput = "none"\nrun = "native"\n+++\njot something down\n' >"$scratch/playbooks/native-note.md"
reset
cat >"$toml" <<'TOML'
[jobs.native-post]
schedule = "40 7-18 * * *"
tz = "Asia/Kolkata"
command = "bin/act native-post"

[jobs.plain]
schedule = "0 7 * * *"
command = "bin/act morning"
TOML
seed
check "a native playbook becomes an agent job" test "$(job_field teeny.native-post .job_type)" = agent
check "of the agent named for the playbook" test "$(job_field teeny.native-post .agent_id)" = pb-native-post
check "with no command" test "$(job_field teeny.native-post .command)" = null
check "in a session of its own" test "$(job_field teeny.native-post .session_target)" = isolated
check "on the playbook's own schedule" test "$(job_field teeny.native-post .schedule.expr)/$(job_field teeny.native-post .schedule.tz)" = "40 7-18 * * */Asia/Kolkata"
check "its message names the playbook, its body, its input and its hand" bash -c "
  jq -r '.[] | select(.name == \"teeny.native-post\") | .prompt' '$FAKE_JOBS' > '$scratch/msg'
  grep -q '^# playbook: native-post' '$scratch/msg' && grep -q 'write one short post' '$scratch/msg' &&
  grep -q '\`slot\`: \`hands/x slot\`' '$scratch/msg' && grep -q 'hands/x post' '$scratch/msg' &&
  grep -q 'at most 2 a day and 2 in this run' '$scratch/msg'"
check "a bin/act playbook stays a shell job, unchanged" test "$(job_field teeny.plain .job_type)/$(job_field teeny.plain .command)" = "shell/bin/act morning"
check "and has no agent" test "$(job_field teeny.plain .agent_id)" = null
: >"$FAKE_CALLS"
seed
check "an unchanged native job is kept" test "$(calls cron_add)$(calls cron_update)$(calls cron_remove)" = 000
id_before="$(job_field teeny.native-post .id)"
sed -i.bak 's/write one short post/write one longer post/' "$scratch/playbooks/native-post.md"
seed
check "a playbook edit updates the message in place" test "$(job_field teeny.native-post .prompt | grep -c 'write one longer post')" = 1
check "keeping the job's id" test "$(job_field teeny.native-post .id)" = "$id_before"
# Back to bin/act by deleting the line: the job changes kind and is replaced.
sed -i.bak '/^run = "native"/d' "$scratch/playbooks/native-post.md"
seed
check "dropping run = native puts the playbook back on bin/act" test "$(job_field teeny.native-post .job_type)/$(job_field teeny.native-post .command)" = "shell/bin/act native-post"
sed -i.bak 's/^output = "post"/output = "post"\nrun = "native"/' "$scratch/playbooks/native-post.md"
refuses "refuses make_up_hours on a native playbook" $'[jobs.native-post]\nschedule = "40 7 * * *"\ncommand = "bin/act native-post"\nmake_up_hours = 2'
check "--check refuses a catch-up on a native playbook that posts" bash -c "
  printf '[jobs.native-post]\nschedule = \"40 7 * * *\"\ncommand = \"bin/act native-post\"\ncatch_up = true\n' > '$scratch/c.toml'
  ! '$seed' --check --file '$scratch/c.toml' --pinned '$pinned' 2>'$scratch/stderr' && grep -q 'speaks in public' '$scratch/stderr'"
# A playbook that cannot run natively is an error when seeding, not a job that fails each slot.
printf '+++\ndescription = "x"\noutput = "hand:tasks add"\nrun = "native"\n+++\nqueue it\n' >"$scratch/playbooks/native-tasks.md"
refuses "refuses a native playbook whose acting hand is not a native one" $'[jobs.native-tasks]\nschedule = "40 7 * * *"\ncommand = "bin/act native-tasks"'
printf '+++\ndescription = "x"\noutput = "post"\nrun = "sideways"\n+++\nqueue it\n' >"$scratch/playbooks/native-bad.md"
refuses "refuses an unknown run mode" $'[jobs.native-bad]\nschedule = "40 7 * * *"\ncommand = "bin/act native-bad"'
rm -f "$scratch/playbooks/native-tasks.md" "$scratch/playbooks/native-bad.md"
# The real brain: gm, evening and moltbook-general run natively, everything else on bin/act.
check "the shipped gm, evening and moltbook-general are agent jobs of their own agents" bash -c "
  python3 '$here/../lib/cron_policy.py' '$here/../../brain/cron.toml' '$here/../../evals/cron.pinned.toml' |
    jq -e '[.[] | select(.name == \"teeny.gm\" or .name == \"teeny.evening\" or .name == \"teeny.moltbook-general\") | [.kind, .agent]] | sort == [[\"agent\", \"pb-evening\"], [\"agent\", \"pb-gm\"], [\"agent\", \"pb-moltbook-general\"]]' >/dev/null"
check "and every other bin/act job is still a shell job" bash -c "
  python3 '$here/../lib/cron_policy.py' '$here/../../brain/cron.toml' '$here/../../evals/cron.pinned.toml' |
    jq -e '[.[] | select(.kind == \"shell\" and ((.command // \"\") | startswith(\"bin/act \")))] | length > 5' >/dev/null"
check "no native job carries a catch-up or a make-up window" bash -c "
  python3 '$here/../lib/cron_policy.py' '$here/../../brain/cron.toml' '$here/../../evals/cron.pinned.toml' |
    jq -e '[.[] | select(.agent != null and (.agent | startswith(\"pb-\"))) | .catch_up_secs + .make_up_secs] | length == 3 and all(. == 0)' >/dev/null"

if [ "$failures" -gt 0 ]; then
  printf '%d failure(s)\n' "$failures" >&2
  exit 1
fi
echo "all passed"
