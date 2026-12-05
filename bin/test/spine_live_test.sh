#!/usr/bin/env bash
# Boots the real TypeScript core (and the OpenClaw Gateway it supervises)
# through bin/spine over a scratch root and checks the whole boot surface:
# first-boot minting, the Gateway's generated config and its lockdown,
# cron seeded from brain/cron.toml, a shell job that runs, bin/crons reading
# the job store, bin/oh, and bin/ask, bin/act, bin/tick and bin/eval completing
# turns through the Gateway against a stub OpenAI-compatible model, and the
# Gateway tracing those turns to a stub OTLP collector (TRACES_OTLP_URL).
# LIVE_TRACES_URL=http://otel-collector:4318 sends them to a real collector
# instead (deploy/langfuse/README.md), and skips the stub's checks.
#
# It needs Node 24 and a built core, so CI and the box run it in the image:
#
#   docker build -t teeny-spine:test .
#   docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD":/srv/teeny \
#     --entrypoint bash teeny-spine:test /srv/teeny/bin/test/spine_live_test.sh
#
# On a laptop with Node 24 and `cd core && npm ci && npm run build` done, run it
# directly. It skips (exit 0) when there is no core to run; CI runs
# bin/test/seed_cron_test.sh against a stand-in as well.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
# bin/spine runs from a scratch copy; the core is the image's (OPENHUMAN_CORE_BIN)
# or this checkout's build, found by the wrapper.
if [ -z "${OPENHUMAN_CORE_BIN:-}" ]; then
  OPENHUMAN_CORE_BIN="$repo/bin/teeny-core"
fi
[ -x "$OPENHUMAN_CORE_BIN" ] || { echo "FAIL no executable at $OPENHUMAN_CORE_BIN" >&2; exit 1; }
if [ ! -f "$("$OPENHUMAN_CORE_BIN" --where 2>/dev/null || echo /nonexistent)" ] ||
  ! node -e 'process.exit(Number(process.versions.node.split(".")[0]) >= 24 ? 0 : 1)' 2>/dev/null; then
  echo "skip: needs Node 24 and a built core (cd core && npm ci && npm run build), or run it in the image"
  exit 0
fi
OPENHUMAN_CORE_BIN="$(python3 -c 'import os, sys; print(os.path.abspath(sys.argv[1]))' "$OPENHUMAN_CORE_BIN")"
export OPENHUMAN_CORE_BIN

scratch="$(mktemp -d "${TMPDIR:-/tmp}/teeny-spine.XXXXXX")"
spine_pid=""
model_pid=""
otlp_pid=""
cleanup() {
  [ -n "$spine_pid" ] && kill -TERM "$spine_pid" 2>/dev/null && wait "$spine_pid" 2>/dev/null
  [ -n "$model_pid" ] && kill "$model_pid" 2>/dev/null
  [ -n "$otlp_pid" ] && kill "$otlp_pid" 2>/dev/null
  if [ "${KEEP_SCRATCH:-0}" = 1 ]; then echo "scratch kept at $scratch"; else rm -rf "$scratch"; fi
}
trap cleanup EXIT

failures=0
pass() { printf 'ok   %s\n' "$1"; }
fail() { printf 'FAIL %s\n' "$1" >&2; failures=$((failures + 1)); }
check() { local name="$1"; shift; if "$@"; then pass "$name"; else fail "$name"; fi; }
free_port() { python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])'; }

# --- a stub model: answers every chat completion with one fixed sentence -------
model_port="$(free_port)"
cat >"$scratch/model.py" <<'PY'
import json, sys, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ANSWER = "teeny spine says hello"

# Usage the way Surplus reports it: what the call was charged in buyer_cost_micro (micro-USD), which the core's meter
# turns into OpenClaw's provider-billed usage.cost, and the cache reads in prompt_tokens_details.
USAGE = {"prompt_tokens": 1, "completion_tokens": 5, "total_tokens": 6,
         "prompt_tokens_details": {"cached_tokens": 0}, "buyer_cost_micro": 7}


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _json(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    # The window is reported the way the ladder reports it. The core does not
    # ask a local-openai endpoint for it; bin/spine must.
    def do_GET(self):
        self._json({"object": "list", "data": [{"id": "stub", "object": "model", "context_length": 128000}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("content-length", 0))) or b"{}")
        # Like the ladder: no key, no answer. A core that never stored the key
        # (a secret write it could not make) must fail here, not pass.
        if self.headers.get("authorization") != "Bearer stub-key":
            data = json.dumps({"error": {"message": "missing or invalid api key", "type": "ladder_router_error"}}).encode()
            self.send_response(401)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        with open(sys.argv[2], "a") as log:
            log.write(self.path + "\n")
        # What the model was actually asked: the last user message it received.
        # OpenClaw sends content as a list of parts; the core of the old days sent a string.
        def flat(content):
            if isinstance(content, list):
                return "".join(p.get("text", "") for p in content if isinstance(p, dict))
            return content
        # OpenClaw also appends a user message of its own after the prompt ("OpenClaw runtime
        # context: ... Temporal Context"), and puts a "Conversation info" preamble before the
        # prompt. The prompt is the last user message that is not that appendix.
        users = [{**m, "content": flat(m.get("content"))} for m in body.get("messages", []) if m.get("role") == "user"]
        users = [m for m in users if not str(m["content"]).startswith("OpenClaw runtime context:")]
        # Every request whole, for checks on what an agent was offered.
        with open(sys.argv[4], "a") as log:
            log.write(json.dumps(body) + "\n")
        with open(sys.argv[3], "a") as log:
            log.write(json.dumps(users[-1].get("content") if users else None) + "\n")
        base = {"id": "stub-1", "created": int(time.time()), "model": body.get("model", "stub")}
        # A bin/act or bin/eval turn: answer the JSON it asks for.
        answer = ANSWER
        native_call = None
        last = users[-1].get("content") if users else None
        if isinstance(last, str) and "# playbook: hello" in last:
            answer = json.dumps({"action": "note", "text": "hello from a playbook"})
        # bin/eval: a draft for a task, and the judge comparing two.
        elif isinstance(last, str) and "# eval: " in last:
            answer = json.dumps({"text": "gm from an eval"})
        # bin/tick: a beat of the mind; the thought names the beat it saw.
        elif isinstance(last, str) and "# since you last looked" in last:
            answer = json.dumps({"thought": "the stub thought about it", "intents": []})
        # bin/reflect: the end of the day rewrites MEMORY.md.
        elif isinstance(last, str) and "# end of the day" in last:
            answer = json.dumps({"memory": "# MEMORY.md\n\n## people\n\n- ana: said gm in the live test.\n", "diary": "a stub day."})
        elif isinstance(last, str) and "# how to judge" in last:
            answer = json.dumps({"better": "tie", "breaks": {}, "notes": "the stub judged it"})
        # bin/doctor --live's "shell agent exec runs": one exec call of `date +%s`, then the answer is
        # whatever the command printed. So the doctor's check passes only if exec really ran through the
        # Gateway and the guardrails plugin let it; a stub that just talked would fail it, as it should.
        elif isinstance(last, str) and "Run exactly this with your shell tool: date +%s" in last:
            results = [m for m in body.get("messages", []) if m.get("role") == "tool"]
            if not results:
                native_call = {"name": "exec", "arguments": json.dumps({"command": "date +%s"})}
            else:
                answer = str(flat(results[-1].get("content")))
        # A shell agent (bin/ask --agent worker "# shell e2e"): three exec calls, then an answer that quotes
        # what each came back with. teeny-guardrails is the only gate on exec (OpenClaw's own allowlist is
        # off), so the live test asks the real Gateway: a plain `ls` and a read-only hand must run, and a
        # read of secrets/ (alone, and chained after an allowed command) must be refused.
        elif isinstance(last, str) and "# shell e2e" in last:
            root = last.split("# shell e2e", 1)[1].strip()
            steps = ["ls " + root + "/hands", "hands/hn --help", "cat " + root + "/secrets/spine.env", "ls " + root + "/hands && cat " + root + "/secrets/spine.env"]
            results = [m for m in body.get("messages", []) if m.get("role") == "tool"]
            if len(results) < len(steps):
                native_call = {"name": "exec", "arguments": json.dumps({"command": steps[len(results)]})}
            else:
                answer = "SHELL-E2E " + json.dumps([str(flat(m.get("content")))[:400] for m in results])
        # The browser operator with a task on its desk: open the start page in
        # the real browser, then write the report with the page's title. Its
        # desk is sys.argv[5].
        elif "doing one task in a web browser" in json.dumps(body):
            import os
            desk_dir = os.path.dirname(sys.argv[5])
            try:
                with open(os.path.join(desk_dir, "task.json")) as desk:
                    task = json.load(desk).get("task")
            except (OSError, ValueError):
                task = None
            messages = body.get("messages", [])
            results = [m for m in messages if m.get("role") == "tool"]
            wrote = any(c.get("function", {}).get("name") == "file_write"
                        for m in messages for c in (m.get("tool_calls") or []))
            call = None
            if task and task.get("login") and "keychain e2e" in task.get("goal", ""):
                # The keychain round trip on httpbin's echo form: open it,
                # type the login's placeholder into the name field, submit,
                # and read the page httpbin answers with, which echoes what
                # the field held. Report what that read showed.
                steps = [{"action": "open", "url": task["start_url"]},
                         {"action": "fill", "selector": "input[name=custname]", "value": task["login"]["password"]},
                         {"action": "click", "selector": "button"},
                         {"action": "read_page"}]
                if len(results) < len(steps):
                    call = {"name": "browser", "arguments": json.dumps(steps[len(results)])}
                elif not wrote:
                    seen = json.dumps(results[-1].get("content"))
                    report = {"task_id": task["task_id"], "outcome": "ok" if "[keychain]" in seen else "failed",
                              "notes": "the echo: " + seen[:400]}
                    call = {"name": "file_write", "arguments": json.dumps(
                        {"path": os.path.join(desk_dir, "task-done.json"), "content": json.dumps(report)})}
                else:
                    answer = "the task is done and reported"
            elif task and not results:
                call = {"name": "browser", "arguments": json.dumps({"action": "open", "url": task["start_url"]})}
            elif task and not wrote:
                seen = json.dumps(results[-1].get("content"))
                ok = "Example Domain" in seen
                report = {"task_id": task["task_id"], "outcome": "ok" if ok else "failed",
                          "notes": "the page title is Example Domain" if ok else "the browser said: " + seen[:300]}
                call = {"name": "file_write", "arguments": json.dumps(
                    {"path": os.path.join(desk_dir, "task-done.json"), "content": json.dumps(report)})}
            elif task:
                answer = "the task is done and reported"
            if call is not None:
                native_call = call
        if native_call is not None:
            call_id = "call_stub_%d" % (1 + sum(1 for m in body.get("messages", []) if m.get("role") == "tool"))
            tool_calls = [{"index": 0, "id": call_id, "type": "function", "function": native_call}]
            if body.get("stream"):
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                chunks = [
                    {**base, "object": "chat.completion.chunk",
                     "choices": [{"index": 0, "delta": {"role": "assistant", "content": None, "tool_calls": tool_calls}, "finish_reason": None}]},
                    {**base, "object": "chat.completion.chunk",
                     "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                     "usage": USAGE},
                ]
                for chunk in chunks:
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")
                return
            self._json({**base, "object": "chat.completion",
                        "choices": [{"index": 0, "message": {"role": "assistant", "content": None, "tool_calls": tool_calls}, "finish_reason": "tool_calls"}],
                        "usage": USAGE})
            return
        if body.get("stream"):
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            chunks = [
                {**base, "object": "chat.completion.chunk",
                 "choices": [{"index": 0, "delta": {"role": "assistant", "content": answer}, "finish_reason": None}]},
                {**base, "object": "chat.completion.chunk",
                 "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                 "usage": USAGE},
            ]
            for chunk in chunks:
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            return
        self._json({**base, "object": "chat.completion",
                    "choices": [{"index": 0, "message": {"role": "assistant", "content": answer}, "finish_reason": "stop"}],
                    "usage": USAGE})

ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Model).serve_forever()
PY
python3 -I "$scratch/model.py" "$model_port" "$scratch/model-calls.log" "$scratch/model-asked.log" "$scratch/model-bodies.jsonl" \
  "$scratch/root/state/workbench/desk/task.json" &
model_pid=$!

# --- a stub OTLP collector: records every export the Gateway's diagnostics-otel posts ---
otlp_port="$(free_port)"
cat >"$scratch/otlp.py" <<'PY'
import gzip, sys, zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

class Collector(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def _body(self):
        # The OTLP exporter streams its requests chunked, with no content-length.
        if "chunked" in (self.headers.get("transfer-encoding") or "").lower():
            out = b""
            while True:
                size = int(self.rfile.readline().split(b";")[0].strip() or b"0", 16)
                if size == 0:
                    self.rfile.readline()
                    return out
                out += self.rfile.read(size)
                self.rfile.readline()
        return self.rfile.read(int(self.headers.get("content-length", 0)))

    def do_POST(self):
        body = self._body()
        encoding = (self.headers.get("content-encoding") or "").lower()
        if encoding == "gzip":
            body = gzip.decompress(body)
        elif encoding == "deflate":
            body = zlib.decompress(body)
        # One line per export: the path, then the protobuf's raw bytes, so a check can grep the
        # service name and span names out of it without a protobuf decoder.
        with open(sys.argv[2], "ab") as log:
            log.write(self.path.encode() + b" " + body.replace(b"\n", b" ") + b"\n")
        with open(sys.argv[3], "a") as headers:
            headers.write(repr(sorted(k.lower() for k in self.headers.keys())) + "\n")
        self.send_response(200)
        self.send_header("content-type", "application/x-protobuf")
        self.send_header("content-length", "0")
        self.end_headers()

ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Collector).serve_forever()
PY
python3 -I "$scratch/otlp.py" "$otlp_port" "$scratch/otlp.log" "$scratch/otlp-headers.log" &
otlp_pid=$!
traces_url="${LIVE_TRACES_URL:-http://127.0.0.1:$otlp_port}"

# --- a scratch copy of the checkout, laid out as on the box ---------------------
# Cron shell jobs get an allowlisted environment and run from the action dir,
# so a job finds state/ and secrets/ only from the root it runs in. Relocating
# those with TEENY_* variables would test something production never does.
root="$scratch/root"
mkdir -p "$root/brain" "$root/secrets"
# A state/ made under umask 002 (a fresh clone): bin/spine must tighten it, or the Gateway will not start.
mkdir -m 775 "$root/state"
mkdir -p "$root/state/openclaw/logs"
chmod 775 "$root/state/openclaw" "$root/state/openclaw/logs"
cp -R "$repo/bin" "$root/bin"
cp -R "$repo/hands" "$root/hands"
cp -R "$repo/evals" "$root/evals"
mkdir -p "$root/deploy" "$root/core"
# The guardrails plugin, where the core looks for it: with no plugin in the config every shell agent's exec is "deny".
cp -R "$repo/core/plugins" "$repo/core/src" "$repo/core/package.json" "$root/core/"
cp "$repo/deploy/browser-allow.txt" "$repo/deploy/browser-deny.txt" "$root/deploy/"
# skills/ too: a playbook names the skills it loads (`skills = [...]`), and the
# doctor refuses a playbook whose skill file is missing, so the boot stops.
cp -R "$repo/brain/playbooks" "$repo/brain/agents" "$repo/brain/narrative" "$repo/brain/skills" "$root/brain/"
cp "$repo/brain/cron.toml" "$repo/brain/SOUL.md" "$repo/brain/CONTEXT.md" "$repo/brain/DRIVE.md" "$repo/brain/CHARTER.md" "$repo/brain/MEMORY.seed.md" "$root/brain/"
# home/tools/: a brain job may run one of my tools (bin/box NAME), and the
# cron policy checks that the tool exists.
mkdir -p "$root/home"
cp -R "$repo/home/tools" "$root/home/"
# No live page yet, as on a fresh checkout: the boot starts it from the seed.
printf '\n- the live test planted this: the tea tin moved again.\n' >>"$root/brain/MEMORY.seed.md"
cp "$root/brain/MEMORY.seed.md" "$scratch/memory-seed"
cat >"$root/secrets/spine.env" <<ENV
LADDER_URL=http://127.0.0.1:$model_port/v1
LADDER_API_KEY=stub-key
SPINE_MODEL=stub
CORTEX_API_URL=http://127.0.0.1:$(free_port)
CORTEX_API_KEY=stub-cortex-key
TRACES_OTLP_URL=$traces_url
ENV

core_port="$(free_port)"
export OPENHUMAN_CORE_PORT="$core_port" SPINE_BOOT_SECS=90
unset OPENHUMAN_CORE_TOKEN OPENHUMAN_CORE_URL OPENHUMAN_WORKSPACE CALENDAR_TZ \
  TEENY_ROOT TEENY_BRAIN TEENY_STORAGE TEENY_SECRETS TEENY_STATE
"$root/bin/spine" >"$scratch/spine.log" 2>&1 &
spine_pid=$!
# Ten minutes: a first boot seeds every pinned cron job at about 2 s an RPC
# (70 jobs and counting), and a seeding try that meets the Gateway mid-restart
# waits and starts over. At 300 s a boot that was still seeding failed CI.
for _ in $(seq 1 600); do
  grep -q '\[spine\] ready' "$scratch/spine.log" && break
  kill -0 "$spine_pid" 2>/dev/null || break
  sleep 1
done
if ! grep -q '\[spine\] ready' "$scratch/spine.log"; then
  cat "$scratch/spine.log" >&2
  echo "FAIL the spine never became ready" >&2
  exit 1
fi
pass "the spine boots and reports ready"

# --- first boot -----------------------------------------------------------------
check "mints the core token" test -s "$root/secrets/core.token"
check "mints the keyring master key" test -s "$root/secrets/openhuman.key"
mode_of() { stat -c %a "$1" 2>/dev/null || stat -f %Lp "$1"; }
check "bin/spine tightened a group-writable state/ before starting the Gateway" test "$(mode_of "$root/state")" = 755
check "and state/openclaw and its logs/, which an earlier boot made group-writable, are private now" test "$(mode_of "$root/state/openclaw")$(mode_of "$root/state/openclaw/logs")" = 700700
check "keeps the core's config (with the model key) private" test "$(mode_of "$root/.openhuman/config.toml")" = 600
check "keeps the token private" test "$(stat -c %a "$root/secrets/core.token" 2>/dev/null || stat -f %Lp "$root/secrets/core.token")" = 600
check "the Gateway's config is written, private, in state/openclaw/" \
  test "$(mode_of "$root/state/openclaw/openclaw.json")" = 600
check "the spine's log says the Gateway is locked down and the audit ran" \
  bash -c "grep -q '\[spine\] gateway: .*lockdown flags hold' '$scratch/spine.log' && grep -q '\[spine\] gateway: openclaw security audit: ' '$scratch/spine.log'"
check "the Gateway config skips missed cron slots" \
  test "$(jq -r .cron.skipMissedJobs "$root/state/openclaw/openclaw.json")" = true
check "the Gateway's config holds no token and no model key" \
  bash -c "! grep -q 'stub-key' '$root/state/openclaw/openclaw.json' && ! grep -q \"\$(cat '$root/state/openclaw/gateway.token')\" '$root/state/openclaw/openclaw.json'"
check "the model key and the Gateway token are private files beside it" \
  test "$(mode_of "$root/state/openclaw/model.key")$(mode_of "$root/state/openclaw/gateway.token")" = 600600
# What the Gateway's exec tool hands to every command it runs is the Gateway's own
# environment: it must hold neither secret, nor the core's token or master key.
# The Gateway's process: the one whose command line names openclaw and gateway (it may
# retitle itself), not the core's own (main.js serve).
gateway_pids=""
for proc in /proc/[0-9]*; do
  cmd="$(tr '\0' ' ' <"$proc/cmdline" 2>/dev/null || true)"
  case "$cmd" in *main.js\ serve*) continue ;; esac
  case "$cmd" in *openclaw*gateway*) gateway_pids="$gateway_pids ${proc#/proc/}" ;; esac
done
gateway_leaks=""
for pid in $gateway_pids; do
  if tr '\0' '\n' <"/proc/$pid/environ" 2>/dev/null | grep -E 'stub-key|OPENCLAW_GATEWAY_TOKEN|LOCAL_OPENAI_API_KEY|OPENHUMAN_CORE_TOKEN|KEYRING_MASTER' >/dev/null; then
    gateway_leaks="$gateway_leaks $pid"
  fi
done
check "the Gateway process was found" test -n "$gateway_pids"
check "and has no secret in its environment (the pids: $gateway_pids)" test -z "$gateway_leaks"
check "the Gateway answers over the core's readiness probe" \
  test "$("$root/bin/oh" modules_browser_check_readiness | jq -r .module_ready)" = true
check "leaves Teeny's SOUL.md exactly as it was" cmp -s "$repo/brain/SOUL.md" "$root/brain/SOUL.md"
check "keeps config out of the brain" test ! -e "$root/brain/config.toml"
check "puts config beside the brain" test -s "$root/.openhuman/config.toml"
check "never exports the model key to the core" \
  bash -c "! grep -q stub-key /proc/$spine_pid/environ 2>/dev/null"

# --- cron, seeded and visible as a query ----------------------------------------
crons="$("$root/bin/crons" 2>&1)"
check "bin/crons lists the seeded heartbeat" grep -q 'teeny.heartbeat' <<<"$crons"
check "bin/crons shows it as a shell job" grep -Eq 'teeny.heartbeat +shell' <<<"$crons"
# OpenHuman's own memory_background job is gone with OpenHuman: the store holds Teeny's jobs only.
check "bin/crons shows no job the core made itself" bash -c "! grep -q memory_background <<<\"\$1\"" _ "$crons"
check "bin/crons shows the job's timezone" grep -q 'teeny.heartbeat.*UTC' <<<"$crons"
check "bin/crons refuses a name that is not a job name" bash -c "! '$root/bin/crons' runs \"x'; drop table docs; --\" 2>/dev/null"

check "records the core URL for cron jobs" grep -q ":$core_port" "$root/state/core.url"
id="$("$root/bin/oh" cron_list | jq -r '.[] | select(.name == "teeny.heartbeat") | .id')"
check "bin/oh reads the job back over RPC" test -n "$id"
"$root/bin/oh" cron_run "$(jq -cn --arg id "$id" '{job_id: $id}')" >/dev/null
for _ in $(seq 1 30); do [ -s "$root/state/heartbeat" ] && break; sleep 1; done
check "the heartbeat job runs and writes state/heartbeat" test -s "$root/state/heartbeat"
sleep 1
check "bin/crons runs shows the run ok" grep -q ' ok ' <<<"$("$root/bin/crons" runs heartbeat 2>&1)"

TEENY_OH="$root/bin/oh" "$root/bin/seed-cron" 2>"$scratch/reseed.log"
check "re-seeding an unchanged file changes nothing" grep -q '0 change(s) applied' "$scratch/reseed.log"
sed -i.bak 's#\*/5 \* \* \* \*#*/10 * * * *#' "$root/brain/cron.toml"
"$root/bin/seed-cron" 2>"$scratch/reseed.log"
check "a changed schedule is updated on the real core" \
  test "$("$root/bin/oh" cron_list | jq -r '.[] | select(.name == "teeny.heartbeat") | .schedule.expr')" = "*/10 * * * *"

# --- bin/oh errors, bin/ask a whole turn ----------------------------------------
if "$root/bin/oh" cron_remove '{"job_id":"no-such-job"}' >/dev/null 2>"$scratch/err.log" ||
   ! grep -q 'openhuman.cron_remove' "$scratch/err.log"; then
  # A core that treats removing an unknown id as a no-op is fine too; what must
  # not happen is an error swallowed into a zero exit.
  if grep -q 'openhuman.cron_remove' "$scratch/err.log"; then fail "bin/oh exits non-zero on an RPC error"; else pass "bin/oh: removing an unknown id is a no-op on this core"; fi
else
  pass "bin/oh exits non-zero on an RPC error and names the method"
fi
if OPENHUMAN_CORE_TOKEN=wrong "$root/bin/oh" cron_list >/dev/null 2>&1; then
  fail "bin/oh is refused with the wrong token"
else
  pass "bin/oh is refused with the wrong token"
fi

answer="$("$root/bin/ask" "please say hello" 2>"$scratch/ask.log" || true)"
check "bin/ask completes a turn through the configured model" grep -q 'teeny spine says hello' <<<"$answer"
check "the turn went to the configured endpoint" grep -q 'chat/completions' "$scratch/model-calls.log"
# The core budgets a local-openai model it knows nothing about at a few
# thousand tokens; its own system prompt is bigger, so the trim drops the
# user's message and the model answers a turn with nothing in it.
check "the model is asked what bin/ask asked" grep -q 'please say hello' "$scratch/model-asked.log"
# --- the turn, traced: diagnostics-otel loaded from the core's own dependency ---
# shellcheck disable=SC2016 # $u is jq's, not the shell's
check "the Gateway's config loads diagnostics-otel and exports traces to TRACES_OTLP_URL" \
  jq -e --arg u "$traces_url" '(.plugins.allow | index("diagnostics-otel")) and .diagnostics.otel.endpoint == $u
    and .diagnostics.otel.traces == true and (.diagnostics.otel | has("headers") | not)' "$root/state/openclaw/openclaw.json"
check "and the lockdown accepts it" python3 "$root/bin/lib/gateway_check.py" lockdown "$root/state/openclaw/openclaw.json"
if [ -z "${LIVE_TRACES_URL:-}" ]; then
  # The batch span processor flushes every few seconds; give it a generous margin.
  for _ in $(seq 1 60); do grep -qa 'please say hello' "$scratch/otlp.log" 2>/dev/null && break; sleep 1; done
  check "the Gateway posts the turn's spans to the collector's /v1/traces" grep -qa '^/v1/traces ' "$scratch/otlp.log"
  check "as service teeny" grep -qa 'teeny' "$scratch/otlp.log"
  check "with the model call on them" grep -qa 'openclaw.model' "$scratch/otlp.log"
  check "and, with content capture on, what was asked" grep -qa 'please say hello' "$scratch/otlp.log"
  check "and no Authorization header: the collector holds the key, never the Gateway" \
    bash -c "! grep -q authorization '$scratch/otlp-headers.log'"
  # The core's meter bills each call: one surplus.charge generation per call, with Surplus's charge as its cost.
  for _ in $(seq 1 30); do grep -qa 'surplus.charge' "$scratch/otlp.log" 2>/dev/null && break; sleep 1; done
  check "the meter sends a surplus.charge generation per call" grep -qa 'surplus.charge' "$scratch/otlp.log"
  check "carrying the call's charge as its cost" grep -qa 'langfuse.observation.cost_details' "$scratch/otlp.log"
fi
# --- the model meter (core/src/gateway/meter.ts), between the Gateway and the endpoint ---
check "the Gateway calls the model through the core's meter on loopback" \
  jq -e '.models.providers["local-openai"].baseUrl | test("^http://127\\.0\\.0\\.1:[0-9]+/v1$")' "$root/state/openclaw/openclaw.json"
check "which keys each call's prompt cache by its stable prefix" grep -q '"prompt_cache_key": "teeny-' "$scratch/model-bodies.jsonl"
# --- a shell agent through the real Gateway: guardrails is the only gate on exec ---
shelled="$("$root/bin/ask" --agent worker --thread live:shell "# shell e2e $root" 2>"$scratch/shell.log" || true)"
check "a shell agent's turn runs and quotes its tool results" grep -q '^SHELL-E2E ' <<<"$shelled"
shell_results() { jq -r ".[$1] // \"NO-RESULT\"" <<<"${shelled#SHELL-E2E }" 2>/dev/null; }
check "exec runs a plain read-only program (ls <root>/hands)" grep -q 'guard' <<<"$(shell_results 0)"
check "exec runs a read-only hand (hands/hn --help)" grep -qi 'usage' <<<"$(shell_results 1)"
refused() { grep -qiE 'denied|blocked|not allowed|refus|guardrails' <<<"$1"; }
check "exec refuses cat secrets/spine.env" refused "$(shell_results 2)"
check "and the file's contents never reach the model" bash -c "! grep -qE 'stub-key|LADDER_URL' <<<\"\$1\"" _ "$shelled"
check "exec refuses a forbidden command chained after an allowed one (ls hands && cat secrets/...)" refused "$(shell_results 3)"
if ! grep -q '^SHELL-E2E ' <<<"$shelled" || ! grep -q guard <<<"$(shell_results 0)" || ! grep -qi usage <<<"$(shell_results 1)"; then
  { echo "the shell agent answered: ${shelled:0:1500}"; tail -n 5 "$scratch/shell.log"; } >&2
fi

# --- the doctor and bin/act ---------------------------------------------------
check "the spine ran the doctor before serving, and it passed" \
  test "$(jq -r .ok "$root/state/doctor.json" 2>/dev/null)" = true
if "$root/bin/doctor" --live >/dev/null 2>"$scratch/doctor.log"; then
  pass "bin/doctor --live passes on the running spine"
else
  fail "bin/doctor --live passes on the running spine"
  grep '^FAIL' "$scratch/doctor.log" >&2 || true
fi
cat >"$root/brain/playbooks/hello.md" <<'MD'
+++
description = "say hello, for the live test"
output = "none"
max_per_day = 5
+++
Say hello.
MD
acted="$("$root/bin/act" hello 2>"$scratch/act.log" || true)"
check "bin/act runs a playbook through the act agent" \
  test "$(jq -r '.actions[0].result.noted' <<<"$acted" 2>/dev/null)" = "hello from a playbook"
# The act agent drafts and nothing more: the request the model got offers no
# working tool (the stub logs every request whole). OpenClaw offers its three
# tool-search shims to every agent, tools.deny or not: tools.toolSearch is a
# global switch only (the agent schema has none), and the mind and operator
# need tool_search. The shims run nothing themselves: the guardrails plugin
# refuses tool_describe and dispatch_action to an agent without tool_search and
# judges a dispatch as the tool it names (core/test/plugins/guard.test.ts).
# Anything else offered fails.
offered_tools() { # PATTERN: the tool names in the last model request that carries PATTERN, bar the shims
  local request
  request="$(grep -F -- "$1" "$scratch/model-bodies.jsonl" | tail -n 1)" || true
  # No matching request must fail the caller's test -z, never pass it by printing nothing.
  [ -n "$request" ] || { echo "NO-MODEL-REQUEST-CARRIED($1)"; return 0; }
  jq -r '[(.tools // [])[] | .function.name | select(IN("tool_search", "tool_describe", "dispatch_action") | not)] | join(" ")' <<<"$request"
}
check "the act agent's turn offers the model no working tool" test -z "$(offered_tools '# playbook: hello')"
check "bin/act records the run" test -s "$root/state/act/hello/runs.jsonl"
# Context and memory (docs/architecture.md, 4a): the act turn's system
# prompt carries Teeny's world and MEMORY.md, the config folds at 100k, and
# a second playbook run on the teeny:act thread sees the first exchange.
act_request() { grep '# playbook: hello' "$scratch/model-bodies.jsonl" | tail -n 1; }
act_system() { act_request | jq -r '[.messages[] | select(.role == "system") | .content | if type == "string" then . else tojson end] | join("\n")'; }
check "the act agent's prompt carries Teeny's world" grep -q '# your world' <<<"$(act_system)"
check "and MEMORY.md" grep -q 'the tea tin moved again' <<<"$(act_system)"
check "the boot started the live MEMORY.md from the seed" cmp -s "$scratch/memory-seed" "$root/brain/MEMORY.md"
check "the Gateway folds a thread at 100k tokens, keeping the last 40k" \
  jq -e '.agents.defaults.compaction.keepRecentTokens == 40000 and (.models.providers["local-openai"].models | all(.contextTokens <= 100000))' "$root/state/openclaw/openclaw.json" >/dev/null
"$root/bin/act" hello >/dev/null 2>>"$scratch/act.log" || true
check "a second run on the teeny:act thread sees the first exchange" \
  test "$(act_request | jq '[.messages[] | select(.role == "user") | .content | tostring | select(contains("# playbook: hello"))] | length')" -ge 2
check "and the first draft in it" grep -q 'hello from a playbook' <<<"$(act_request | jq -c '[.messages[] | select(.role == "assistant")]')"
# The mind: two beats of bin/tick on the one teeny:mind thread, the second
# carrying the first.
mind_request() { grep '# since you last looked' "$scratch/model-bodies.jsonl" | tail -n 1; }
# Awake whatever the wall clock says, and on the minute.
export TEENY_QUIET_HOURS=off TEENY_TICK_JITTER_SECS=0
# X_REPLIES=0: the beat takes the X mention itself, as it did before
# bin/x-replies answered each mention in its own conversation's session.
echo "X_REPLIES=0" >>"$root/secrets/teeny.env"
(cd "$root" && printf '{"surface": "x", "kind": "mention", "ref": "live1", "text": "gm teeny from the live test", "who": "ana"}' | hands/stimuli add >/dev/null)
# The pinned tick job runs every five minutes in this spine too, with up to a
# minute of jitter while it holds the lock: a beat called then says `busy`.
# Wait it out rather than fail on the clock.
beat() {
  local out tries=0
  while :; do
    out="$("$root/bin/tick" 2>>"$scratch/tick.log" || true)"
    if [ "$(jq -r .kind <<<"$out" 2>/dev/null)" != busy ] || [ "$tries" -ge 40 ]; then break; fi
    tries=$((tries + 1))
    sleep 3
  done
  printf '%s\n' "$out"
}
ticked="$(beat)"
check "bin/tick runs a beat through the teeny agent" test "$(jq -r .thought <<<"$ticked" 2>/dev/null)" = "the stub thought about it"
check "the mind's turn offers the model no working tool" test -z "$(offered_tools '# since you last looked')"
check "the mind's prompt carries Teeny's world" grep -q '# your world' <<<"$(mind_request | jq -r '[.messages[] | select(.role == "system") | .content | tostring] | join("\n")')"
(cd "$root" && printf '{"surface": "moltbook", "kind": "comment", "ref": "live2", "text": "second thing", "who": "crab"}' | hands/stimuli add >/dev/null)
beat >/dev/null
check "a second beat on teeny:mind remembers the first" \
  grep -q 'gm teeny from the live test' <<<"$(mind_request | jq -r '[.messages[] | select(.role == "user") | .content | tostring] | join("\n")')"
reflected="$("$root/bin/reflect" 2>"$scratch/reflect.log" || true)"
check "bin/reflect rewrites MEMORY.md from the mind thread" grep -q 'said gm in the live test' "$root/brain/MEMORY.md"
check "and the mind's next prompt carries the new page" grep -q 'said gm in the live test' "$root/brain/agent/prompts/teeny.md"
check "but never writes the seed" cmp -s "$scratch/memory-seed" "$root/brain/MEMORY.seed.md"
[ "$(jq -r .ok <<<"$reflected" 2>/dev/null)" = true ] || { echo "bin/reflect said: $reflected"; tail -n 5 "$scratch/reflect.log"; } >&2
if [ "$(jq -r .thought <<<"$ticked" 2>/dev/null)" != "the stub thought about it" ]; then
  { echo "bin/tick said: $ticked"; tail -n 5 "$scratch/tick.log"; } >&2
fi
if [ "$(jq -r '.actions[0].result.noted' <<<"$acted" 2>/dev/null)" != "hello from a playbook" ]; then
  { echo "bin/act said: $acted"; tail -n 5 "$scratch/act.log"; tail -c 1500 "$root/state/act/hello/ask.err" 2>/dev/null; } >&2
fi

# bin/eval: one task drafted as the act agent, then judged as the judge agent.
evals="$scratch/evals"
"$root/bin/eval" run --samples 1 --only pr-merged-typo-fix "$evals/base" >/dev/null 2>"$scratch/eval.log" || true
check "bin/eval drafts a task through the act agent" \
  test "$(jq -r .draft.text "$evals/base/drafts.jsonl" 2>/dev/null)" = "gm from an eval"
cp -R "$evals/base" "$evals/cand"
code=0
"$root/bin/eval" compare --min-pairs 1 "$evals/base" "$evals/cand" "$evals/out" >/dev/null 2>>"$scratch/eval.log" || code=$?
check "bin/eval judges the pair through the judge agent" \
  test "$(jq -r '.pairs[0].notes[0]' "$evals/out/report.json" 2>/dev/null)" = "the stub judged it"
check "a tie promotes nothing" test "$code" = 2
check "the judge agent's turn offers the model no working tool" test -z "$(offered_tools '# how to judge')"
if [ "$(jq -r '.pairs[0].notes[0]' "$evals/out/report.json" 2>/dev/null)" != "the stub judged it" ]; then
  { tail -n 5 "$scratch/eval.log"; cat "$evals/base/drafts.jsonl" "$evals/out/judged.jsonl" 2>/dev/null; } >&2
fi

# --- the scheduled agents: seeded as agent jobs, run as CronActions ------------
jobs_json="$("$root/bin/oh" cron_list 2>/dev/null || echo '[]')"
# The builder is retired (2026-11-24): nothing seeds it, or its desk's job.
check "seeds no builder" \
  test "$(jq -r '[.[] | select(.name | IN("teeny.builder", "teeny.build-ship"))] | length' <<<"$jobs_json")" = 0
check "seeds the operator as an agent job" \
  test "$(jq -r '[.[] | select(.name == "teeny.operator")][0] | "\(.job_type) \(.agent_id)"' <<<"$jobs_json")" = "agent operator"
check "the core's config keeps the cron shell timeout" python3 -c 'import sys, tomllib
cfg = tomllib.load(open(sys.argv[1], "rb"))
assert cfg["cron"]["shell_timeout_secs"] == 1800, cfg.get("cron")' "$root/.openhuman/config.toml"
# Not covered here any more: a browser task in a real browser by the operator
# agent. It needed OpenHuman's tool-call surface on the model side and a page on
# the public web; the browser is OpenClaw's now, and the shadow run on a lab
# spine is where it is watched (docs/architecture.md, "The OpenClaw Gateway").
check "the operator's agent definition is provisioned on the Gateway" \
  jq -e '.agents.entries.operator != null' "$root/state/openclaw/openclaw.json" >/dev/null

check "the model's window comes from the endpoint" \
  test "$(jq -r '.models.providers["local-openai"].models[] | select(.id == "stub") | .contextWindow' "$root/state/openclaw/openclaw.json")" = 128000

# The memory store's endpoint and key go to the core at boot.
check "the core stores the cortexdb key at boot" grep -q '\[spine\] memory: cortexdb at' "$scratch/spine.log"

# --- the keyring survives a restart ---------------------------------------------
kill -TERM "$spine_pid"
wait "$spine_pid" 2>/dev/null || true
spine_pid=""
check "the spine stops on SIGTERM" bash -c "! curl -fsS -o /dev/null http://127.0.0.1:$core_port/health"
: >"$scratch/model-calls.log"
# A second boot with the key gone from spine.env must still reach the model.
sed -i.bak '/^LADDER_API_KEY=/d' "$root/secrets/spine.env"
"$root/bin/spine" >"$scratch/spine2.log" 2>&1 &
spine_pid=$!
for _ in $(seq 1 600); do grep -q '\[spine\] ready' "$scratch/spine2.log" && break; sleep 1; done
answer="$("$root/bin/ask" "say hello" 2>/dev/null || true)"
check "the model key survives a restart in the core's settings" grep -q 'teeny spine says hello' <<<"$answer"

if [ "$failures" -gt 0 ]; then
  printf '%d failure(s); spine log:\n' "$failures" >&2
  tail -40 "$scratch/spine.log" >&2
  exit 1
fi
echo "all passed"
