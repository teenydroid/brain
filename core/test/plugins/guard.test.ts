import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { countMarks } from "../../plugins/teeny-guardrails/exec.js";
import { Guardrails, HOURLY_WAKE_PROMPT, ownWakeOf, QUIET_WAKE_TOOL_CALLS, WAKE_BLOCK_HOLD_MS, WAKE_TOOL_CALLS } from "../../plugins/teeny-guardrails/guard.js";
import { describe, expect, it } from "vitest";
import { REPO } from "../helpers.js";
import { blocked, link, makeFixture, rewritten } from "./fixture.js";

describe("file tools", () => {
  it("read, write and edit judge every path they carry, and run on the absolute path that was judged", async () => {
    const f = makeFixture();
    const d = await f.call("mind", "read", { path: "work/a.txt" });
    expect(rewritten(d)?.path).toBe(join(f.home, "work/a.txt"));
    expect(blocked(await f.call("mind", "write", { path: "work/new.txt", content: "x" }))).toBeUndefined();
    expect(blocked(await f.call("mind", "edit", { path: "work/a.txt", edits: [] }))).toBeUndefined();
    expect(blocked(await f.call("mind", "read", { path: "../../secrets/teeny.env" }))).toMatch(/closed to agents/);
    expect(blocked(await f.call("mind", "read", { file_path: "../../secrets/teeny.env" }))).toMatch(/closed to agents/);
    expect(blocked(await f.call("mind", "read", { filePath: "/etc/shadow" }))).toMatch(/may read/);
    expect(blocked(await f.call("mind", "read", { paths: ["work/a.txt", "../../secrets/teeny.env"] }))).toMatch(/closed/);
    expect(blocked(await f.call("mind", "write", { path: "../../hands/x", content: "#!/bin/sh" }))).toMatch(/may write/);
    expect(blocked(await f.call("mind", "edit", { path: "../../brain/MEMORY.md" }))).toMatch(/closed/);
    expect(blocked(await f.call("mind", "write", { content: "no path" }))).toMatch(/names no path/);
    expect(blocked(await f.call("mind", "read", { path: 5 }))).toMatch(/missing or not a string/);
  });

  it("a symlink in an allowed folder does not lead out of it", async () => {
    const f = makeFixture();
    link(join(f.root, "secrets"), join(f.home, "work", "out"));
    expect(blocked(await f.call("mind", "read", { path: "work/out/teeny.env" }))).toMatch(/closed/);
    expect(blocked(await f.call("mind", "write", { path: "work/out/x" }))).toMatch(/closed/);
  });

  it("the operator reads the task and writes its report, and nothing else", async () => {
    const f = makeFixture();
    expect(rewritten(await f.call("operator", "read", { path: "state/workbench/desk/task.json" }))?.path).toBe(join(f.root, "state/workbench/desk/task.json"));
    expect(blocked(await f.call("operator", "write", { path: "state/workbench/desk/task-done.json", content: "{}" }))).toBeUndefined();
    expect(blocked(await f.call("operator", "write", { path: "state/workbench/other.txt", content: "{}" }))).toMatch(/may write/);
    expect(blocked(await f.call("operator", "read", { path: "brain/SOUL.md" }))).toMatch(/closed|may read/);
    expect(blocked(await f.call("operator", "edit", { path: "state/workbench/desk/task.json" }))).toMatch(/no edit tool/);
  });

  it("the babysitter reads files and has no tool that writes them", async () => {
    const f = makeFixture();
    expect(blocked(await f.call("babysitter", "read", { path: "pr.json" }))).toBeUndefined();
    expect(blocked(await f.call("babysitter", "write", { path: "pr.json", content: "x" }))).toMatch(/no write tool/);
    expect(blocked(await f.call("babysitter", "edit", { path: "pr.json" }))).toMatch(/no edit tool/);
  });
});

describe("the tool list is the agent's own", () => {
  it("refuses a tool the definition does not give, and a tool this guard cannot judge", async () => {
    const f = makeFixture();
    expect(blocked(await f.call("evolver", "exec", { command: "ls" }))).toMatch(/no exec tool/);
    expect(blocked(await f.call("evolver", "browser", { action: "open" }))).toMatch(/no browser tool/);
    expect(blocked(await f.call("operator", "sessions_spawn", { agentId: "worker", task: "x" }))).toMatch(/no sessions_spawn tool/);
    for (const tool of ["apply_patch", "gateway", "cron", "message", "nodes", "canvas", "plugins", "wallet_pay", "x402_fetch"]) {
      expect(blocked(await f.call("mind", tool, {})), tool).toMatch(/has no .* tool/);
    }
    // an agent with no policy holds nothing, whatever it asks for
    expect(blocked(await f.call("teeny", "read", { path: "x" }))).toMatch(/holds no tools/);
    expect(blocked(await f.call("simple", "exec", { command: "ls" }))).toMatch(/holds no tools/);
    expect(blocked(await f.guard.beforeToolCall({ toolName: "read", params: {} }, {}))).toMatch(/holds no tools/);
  });

  it("is case-insensitive about tool names", async () => {
    const f = makeFixture();
    expect(blocked(await f.call("mind", "EXEC", { command: "curl x" }))).toMatch(/curl/);
  });

  it("passes the passive tools through", async () => {
    const f = makeFixture();
    for (const tool of ["tool_search", "process"]) expect(await f.call("mind", tool, { query: "x" }), tool).toBeUndefined();
  });

  it("does not offer memory-core's tools: the Gateway runs no memory plugin, and the mind's list names none", async () => {
    const f = makeFixture();
    for (const tool of ["memory_search", "memory_get"]) expect(blocked(await f.call("mind", tool, { query: "x" })), tool).toBeTruthy();
  });
});

describe("OpenClaw's tool-search controls", () => {
  // OpenClaw offers tool_describe and dispatch_action to every agent, tools.deny or not, and has no
  // per-agent switch for them (tools.toolSearch is global only). The guard is what keeps them harmless.
  it("refuses dispatch_action and tool_describe to an agent without tool_search", async () => {
    const f = makeFixture();
    for (const agent of ["evolver", "babysitter", "simple"]) {
      expect(blocked(await f.call(agent, "dispatch_action", { id: "read", args: { path: "x" } })), agent).toMatch(/no dispatch_action tool|holds no tools/);
      expect(blocked(await f.call(agent, "tool_describe", { id: "read" })), agent).toMatch(/no tool_describe tool|holds no tools/);
      expect(blocked(await f.call(agent, "tool_search", { query: "x" })), agent).toMatch(/no tool_search tool|holds no tools/);
    }
  });

  it("judges dispatch_action as the tool it names, with the arguments it passes", async () => {
    const f = makeFixture();
    // mind holds tool_search and exec, so exec is reachable through it, but under exec's own rules
    expect(blocked(await f.call("mind", "dispatch_action", { id: "exec", args: { command: "curl x" } }))).toMatch(/curl/);
    expect(blocked(await f.call("mind", "dispatch_action", { id: "read", args: { path: "../../secrets/teeny.env" } }))).toMatch(/closed to agents/);
    const ok = await f.call("mind", "dispatch_action", { id: "read", args: { path: "work/a.txt" } });
    expect((ok as { params: { id: string; args: { path: string } } }).params.id).toBe("read");
    expect((ok as { params: { args: { path: string } } }).params.args.path).toBe(join(f.home, "work/a.txt"));
  });

  it("refuses a dispatch of a tool the agent does not hold, of a control, or with no target", async () => {
    const f = makeFixture();
    expect(blocked(await f.call("operator", "dispatch_action", { id: "edit", args: { path: "state/workbench/desk/task.json" } }))).toMatch(/no edit tool/);
    expect(blocked(await f.call("mind", "dispatch_action", { id: "gateway", args: {} }))).toMatch(/no gateway tool/);
    expect(blocked(await f.call("mind", "dispatch_action", { id: "dispatch_action", args: { id: "exec" } }))).toMatch(/not a tool it may run/);
    expect(blocked(await f.call("mind", "dispatch_action", { args: {} }))).toMatch(/no id/);
    expect(blocked(await f.call("mind", "dispatch_action", { id: "read", args: ["x"] }))).toMatch(/args is not an object/);
  });

  it("counts a dispatch once against the run's budget", async () => {
    const f = makeFixture();
    for (let i = 1; i <= 30; i++) {
      const d = await f.call("operator", "dispatch_action", { id: "read", args: { path: "state/workbench/desk/task.json" } }, { runId: "r" });
      expect(blocked(d), `dispatch ${i}`).toBeUndefined();
    }
    expect(blocked(await f.call("operator", "tool_describe", { id: "read" }, { runId: "r" }))).toMatch(/30 tool calls/);
  });
});

describe("helpers: sessions_spawn", () => {
  it("lets the mind spawn its worker and nobody else, with nothing widened", async () => {
    const f = makeFixture();
    expect(blocked(await f.call("mind", "sessions_spawn", { agentId: "worker", task: "read a paper" }))).toBeUndefined();
    expect(blocked(await f.call("mind", "sessions_spawn", { agentId: "operator", task: "x" }))).toMatch(/may spawn only worker/);
    expect(blocked(await f.call("mind", "sessions_spawn", { agentId: "mind", task: "x" }))).toMatch(/may spawn only worker/);
    expect(blocked(await f.call("mind", "sessions_spawn", { task: "x" }))).toMatch(/may spawn only worker/);
    expect(blocked(await f.call("mind", "sessions_spawn", { agentId: "worker", task: "x", runtime: "acp" }))).toMatch(/subagent runs/);
    for (const k of ["model", "cwd", "projectGitUrl", "resumeSessionId"]) {
      expect(blocked(await f.call("mind", "sessions_spawn", { agentId: "worker", task: "x", [k]: "v" })), k).toMatch(/may not be set/);
    }
    expect(blocked(await f.call("mind", "subagents", { action: "list" }))).toBeUndefined();
    // the worker has no helpers of its own
    expect(blocked(await f.call("worker", "sessions_spawn", { agentId: "worker", task: "x" }))).toMatch(/no sessions_spawn tool/);
  });
});

describe("raw http tools", () => {
  it("only the allow list, when an agent ever holds one", async () => {
    const f = makeFixture();
    f.agent("mind").tools.push("web_fetch");
    expect(blocked(await f.call("mind", "web_fetch", { url: "https://api.example.org/x" }))).toBeUndefined();
    expect(blocked(await f.call("mind", "web_fetch", { url: "https://example.org/x" }))).toMatch(/not on deploy/);
  });
});

describe("the per-run tool-call budget", () => {
  it("lets the mind make 250 calls a wake and refuses the 251st", async () => {
    const f = makeFixture();
    expect(f.agent("mind").maxToolCalls).toBe(250);
    for (let i = 1; i <= 249; i++) {
      const d = await f.call("mind", "tool_search", { query: "x" }, { runId: "wake-1" });
      if (d) throw new Error(`call ${i} was refused: ${blocked(d)}`);
    }
    // a call refused by an ordinary policy check is call 250 and counts
    expect(blocked(await f.call("mind", "read", { path: "../../secrets/teeny.env" }, { runId: "wake-1" }))).toMatch(/closed/);
    // the next call would be allowed on its merits: it is the budget that refuses it
    expect(blocked(await f.call("mind", "tool_search", { query: "x" }, { runId: "wake-1" }))).toMatch(/250 tool calls/);
    expect(blocked(await f.call("mind", "tool_search", { query: "x" }, { runId: "wake-1" }))).toMatch(/250 tool calls/);
    // a refused call still counts: the run cannot probe its way past the cap
    expect(blocked(await f.call("mind", "read", { path: "work/a.txt" }, { runId: "wake-1" }))).toMatch(/250 tool calls/);
    // another wake starts fresh
    expect(await f.call("mind", "tool_search", { query: "x" }, { runId: "wake-2" })).toBeUndefined();
  });

  it("holds a quiet wake the digest told to end to a few calls, and leaves every other wake its 250 (#705)", async () => {
    const now = Date.parse("2026-12-02T10:00:05Z");
    const started = now - 10_000;
    const f = makeFixture({ now: () => now });
    const guard = new Guardrails({ ...f.policy, wakeContext: { agents: ["mind"], argv: ["/bin/true"], cwd: f.root, maxChars: 100, timeoutMs: 1000 } }, { now: () => now });
    const digest = (rec: Record<string, unknown>) => {
      mkdirSync(join(f.paths.stateDir, "wake"), { recursive: true });
      writeFileSync(join(f.paths.stateDir, "wake", "digest.json"), JSON.stringify({ at: now / 1000 - 5, inbox: {}, ...rec }));
    };
    const calls = async (runId: string, n: number) => {
      let last;
      for (let i = 0; i < n; i++) last = blocked(await guard.beforeToolCall({ toolName: "tool_search", params: { query: "x" } }, { agentId: "mind", runId }));
      return last;
    };
    // a quiet wake told to end
    digest({ kind: "quiet", quiet_streak: 2 });
    guard.wakeGiven({ agentId: "mind", runId: "quiet-1" }, HOURLY_WAKE_PROMPT, started);
    expect(await calls("quiet-1", QUIET_WAKE_TOOL_CALLS)).toBeUndefined();
    expect(await calls("quiet-1", 1)).toMatch(/quiet wake has made its 10 tool calls/);
    // the third quiet wake, told to start a project (its record's streak is reset to 0), keeps the full budget
    digest({ kind: "quiet", quiet_streak: 0 });
    guard.wakeGiven({ agentId: "mind", runId: "project-1" }, HOURLY_WAKE_PROMPT, started);
    expect(await calls("project-1", 40)).toBeUndefined();
    // a wake with work, an old record, no record, or another agent: the full budget
    digest({ kind: "work", quiet_streak: 0 });
    guard.wakeGiven({ agentId: "mind", runId: "work-1" }, HOURLY_WAKE_PROMPT, started);
    expect(await calls("work-1", 40)).toBeUndefined();
    digest({ kind: "quiet", quiet_streak: 1, at: now / 1000 - 3600 });
    guard.wakeGiven({ agentId: "mind", runId: "stale-1" }, HOURLY_WAKE_PROMPT, started);
    expect(await calls("stale-1", 40)).toBeUndefined();
    writeFileSync(join(f.paths.stateDir, "wake", "digest.json"), "not json");
    guard.wakeGiven({ agentId: "mind", runId: "broken-1" }, HOURLY_WAKE_PROMPT, started);
    expect(await calls("broken-1", 40)).toBeUndefined();
    digest({ kind: "quiet", quiet_streak: 1 });
    guard.wakeGiven({ agentId: "worker", runId: "w-1" }, HOURLY_WAKE_PROMPT, started);
    for (let i = 0; i < 20; i++) expect(blocked(await guard.beforeToolCall({ toolName: "list", params: { path: "work" } }, { agentId: "worker", runId: "w-1" }))).not.toMatch(/quiet wake/);
    // valid JSON that is no record
    writeFileSync(join(f.paths.stateDir, "wake", "digest.json"), "null");
    guard.wakeGiven({ agentId: "mind", runId: "null-1" }, HOURLY_WAKE_PROMPT, started);
    expect(await calls("null-1", 40)).toBeUndefined();
    // an earlier wake's record, a moment before this hook began (this run's inbox command failed)
    digest({ kind: "quiet", quiet_streak: 1, at: started / 1000 - 60 });
    guard.wakeGiven({ agentId: "mind", runId: "earlier-1" }, HOURLY_WAKE_PROMPT, started);
    expect(await calls("earlier-1", 40)).toBeUndefined();
    // a wake the mind set for itself has work to do
    digest({ kind: "quiet", quiet_streak: 1 });
    guard.wakeGiven({ agentId: "mind", runId: "own-1" }, "Check the film render and post it.", started);
    expect(await calls("own-1", 40)).toBeUndefined();
    guard.wakeGiven({ agentId: "mind", runId: "own-2" }, `[cron:j2 mind.check] Check this cron text: ${HOURLY_WAKE_PROMPT}`, started);
    expect(await calls("own-2", 40)).toBeUndefined();
    // the hourly job's prompt as OpenClaw sends it; a retry of the same run does not widen it
    guard.wakeGiven({ agentId: "mind", runId: "retry-1" }, `[cron:j1 teeny.mind] ${HOURLY_WAKE_PROMPT}, before`, started);
    digest({ kind: "work", quiet_streak: 0 });
    guard.wakeGiven({ agentId: "mind", runId: "retry-1" }, `[cron:j1 teeny.mind] ${HOURLY_WAKE_PROMPT}, before`, started);
    expect(await calls("retry-1", QUIET_WAKE_TOOL_CALLS + 1)).toMatch(/quiet wake/);
    digest({ kind: "quiet", quiet_streak: 1 });
    // the prompt hook had only the session; the tool call carries a run id too
    guard.wakeGiven({ agentId: "mind", sessionKey: "s" }, HOURLY_WAKE_PROMPT, started);
    let last;
    for (let i = 0; i <= QUIET_WAKE_TOOL_CALLS; i++) last = blocked(await guard.beforeToolCall({ toolName: "tool_search", params: { query: "x" }, runId: "ev-1" }, { agentId: "mind", sessionKey: "s" }));
    expect(last).toMatch(/quiet wake/);
    // the marker is the pinned job's own prompt
    expect(readFileSync(join(REPO, "evals", "cron.pinned.toml"), "utf8")).toContain(`prompt = "${HOURLY_WAKE_PROMPT}`);
    // the small budget ends with the run
    guard.runEnded({ runId: "quiet-1", success: true }, { agentId: "mind", runId: "quiet-1" });
    expect(await calls("quiet-1", 20)).toBeUndefined();
  });

  it("holds every wake of the mind to its kind's budget: quiet, owed, work, and its own wakes as work", async () => {
    const now = Date.parse("2026-12-02T10:00:05Z");
    const started = now - 10_000;
    const f = makeFixture({ now: () => now });
    const guard = new Guardrails({ ...f.policy, wakeContext: { agents: ["mind"], argv: ["/bin/true"], cwd: f.root, maxChars: 100, timeoutMs: 1000 } }, { now: () => now });
    const digest = (rec: Record<string, unknown>) => {
      mkdirSync(join(f.paths.stateDir, "wake"), { recursive: true });
      writeFileSync(join(f.paths.stateDir, "wake", "digest.json"), JSON.stringify({ at: now / 1000 - 5, inbox: {}, ...rec }));
    };
    const calls = async (runId: string, n: number) => {
      let last;
      for (let i = 0; i < n; i++) last = blocked(await guard.beforeToolCall({ toolName: "tool_search", params: { query: "x" } }, { agentId: "mind", runId }));
      return last;
    };
    expect(WAKE_TOOL_CALLS.quiet).toBeLessThan(WAKE_TOOL_CALLS.owed);
    expect(WAKE_TOOL_CALLS.owed).toBeLessThan(WAKE_TOOL_CALLS.work);
    expect(WAKE_TOOL_CALLS.work).toBeLessThan(f.agent("mind").maxToolCalls);
    // an owed wake
    digest({ kind: "owed", quiet_streak: 0 });
    guard.wakeGiven({ agentId: "mind", runId: "owed-1" }, HOURLY_WAKE_PROMPT, started);
    expect(await calls("owed-1", WAKE_TOOL_CALLS.owed)).toBeUndefined();
    expect(await calls("owed-1", 1)).toMatch(new RegExp(`owed wake has made its ${WAKE_TOOL_CALLS.owed} tool calls`));
    // a wake with work
    digest({ kind: "work", quiet_streak: 0 });
    guard.wakeGiven({ agentId: "mind", runId: "work-1" }, HOURLY_WAKE_PROMPT, started);
    expect(await calls("work-1", WAKE_TOOL_CALLS.work)).toBeUndefined();
    expect(await calls("work-1", 1)).toMatch(new RegExp(`work wake has made its ${WAKE_TOOL_CALLS.work} tool calls`));
    // the project wake (quiet, its streak reset to 0) works like a wake with work
    digest({ kind: "quiet", quiet_streak: 0 });
    guard.wakeGiven({ agentId: "mind", runId: "project-1" }, HOURLY_WAKE_PROMPT, started);
    expect(await calls("project-1", WAKE_TOOL_CALLS.work)).toBeUndefined();
    expect(await calls("project-1", 1)).toMatch(/work wake/);
    // one of the mind's own wakes, when this run's record names it
    expect(ownWakeOf("[cron:j9 mind.film-check] look at the render")).toBe("mind.film-check");
    expect(ownWakeOf("[cron:j9 teeny.mind] You are awake")).toBeUndefined();
    expect(ownWakeOf("mind.film-check look")).toBeUndefined();
    digest({ kind: "work", quiet_streak: 0, job: "mind.film-check" });
    guard.wakeGiven({ agentId: "mind", runId: "own-1" }, "[cron:j9 mind.film-check] look at the render", started);
    expect(await calls("own-1", WAKE_TOOL_CALLS.work)).toBeUndefined();
    expect(await calls("own-1", 1)).toMatch(/work wake/);
    // a record of another job, or of the hourly wake, is not this own wake's: the full budget
    guard.wakeGiven({ agentId: "mind", runId: "own-2" }, "[cron:j8 mind.other] something else", started);
    expect(await calls("own-2", WAKE_TOOL_CALLS.work + 1)).toBeUndefined();
    digest({ kind: "quiet", quiet_streak: 2 });
    guard.wakeGiven({ agentId: "mind", runId: "own-3" }, "[cron:j9 mind.film-check] look at the render", started);
    expect(await calls("own-3", QUIET_WAKE_TOOL_CALLS + 5)).toBeUndefined();
    // the hourly wake ignores a record an own wake wrote
    digest({ kind: "work", quiet_streak: 0, job: "mind.film-check" });
    guard.wakeGiven({ agentId: "mind", runId: "hourly-1" }, HOURLY_WAKE_PROMPT, started);
    expect(await calls("hourly-1", WAKE_TOOL_CALLS.work + 1)).toBeUndefined();
    // a kind it does not know leaves the full budget
    digest({ kind: "busy", quiet_streak: 0 });
    guard.wakeGiven({ agentId: "mind", runId: "odd-1" }, HOURLY_WAKE_PROMPT, started);
    expect(await calls("odd-1", WAKE_TOOL_CALLS.work + 1)).toBeUndefined();
  });

  it("takes each agent's cap from its definition", async () => {
    const f = makeFixture();
    expect([f.agent("operator").maxToolCalls, f.agent("babysitter").maxToolCalls, f.agent("evolver").maxToolCalls, f.agent("worker").maxToolCalls]).toEqual([30, 200, 30, 40]);
    for (let i = 0; i < 30; i++) expect(await f.call("evolver", "list", { path: "x" }, { runId: "r" })).toBeDefined();
    for (let i = 0; i < 30; i++) await f.call("operator", "tool_search", {}, { runId: "r" });
    expect(blocked(await f.call("operator", "tool_search", {}, { runId: "r" }))).toMatch(/30 tool calls/);
  });

  it("counts two agents' runs apart even when a run id repeats", async () => {
    const f = makeFixture();
    // the lower cap goes first: were the key shared, the mind's next call would be the operator's 31st
    for (let i = 0; i < 30; i++) await f.call("mind", "tool_search", {}, { runId: "same" });
    expect(await f.call("operator", "tool_search", {}, { runId: "same" })).toBeUndefined();
  });

  it("forgets old runs without growing without bound", async () => {
    const f = makeFixture();
    // an old run is used up, then pushed out by newer ones: it starts fresh, while a recent used-up run stays used up
    for (let i = 0; i < 30; i++) await f.call("operator", "tool_search", {}, { runId: "old" });
    expect(blocked(await f.call("operator", "tool_search", {}, { runId: "old" }))).toMatch(/30 tool calls/);
    for (let i = 0; i < 4200; i++) await f.call("mind", "tool_search", {}, { runId: `r${i}` });
    for (let i = 0; i < 30; i++) await f.call("operator", "tool_search", {}, { runId: "recent" });
    expect(await f.call("operator", "tool_search", {}, { runId: "old" })).toBeUndefined();
    expect(blocked(await f.call("operator", "tool_search", {}, { runId: "recent" }))).toMatch(/30 tool calls/);
  });
});

describe("the per-run reply caps (the mind's inbox pass)", () => {
  const x = (f: ReturnType<typeof makeFixture>, runId: string, agent = "mind") => f.call(agent, "exec", { command: "hands/x reply --to 1" }, { runId });
  const mail = (f: ReturnType<typeof makeFixture>, runId: string) => f.call("mind", "exec", { command: "hands/mail reply" }, { runId });

  it("the mind and its worker hold 3 X replies and 2 mail replies a run, and no one else holds a cap", () => {
    const f = makeFixture();
    expect(f.agent("mind").replyCaps).toEqual({ x: 3, mail: 2 });
    expect(f.agent("worker").replyCaps).toEqual({ x: 3, mail: 2 });
    expect(f.agent("operator").replyCaps).toBeUndefined();
  });

  it("refuses the 4th hands/x reply in one mind run; another run and another agent are unaffected", async () => {
    const f = makeFixture();
    for (let i = 0; i < 3; i++) expect(blocked(await x(f, "beat-1")), `reply ${i + 1}`).toBeUndefined();
    expect(blocked(await x(f, "beat-1"))).toMatch(/already sent its 3 X replies/);
    expect(blocked(await x(f, "beat-1"))).toMatch(/already sent its 3 X replies/);
    // a read of the same hand is not a reply
    expect(blocked(await f.call("mind", "exec", { command: "hands/x mentions --status offered" }, { runId: "beat-1" }))).toBeUndefined();
    // the next beat starts fresh
    expect(blocked(await x(f, "beat-2"))).toBeUndefined();
    // the worker's own run has its own count
    expect(blocked(await x(f, "beat-1", "worker"))).toBeUndefined();
  });

  describe("the inbox-pass record", () => {
    const lines = (f: ReturnType<typeof makeFixture>) => {
      const file = join(f.paths.stateDir, "mind", "inbox-pass.jsonl");
      return existsSync(file) ? readFileSync(file, "utf8").trim().split("\n").map((l) => JSON.parse(l) as Record<string, unknown>) : [];
    };
    const end = (f: ReturnType<typeof makeFixture>, runId: string, agent = "mind") => f.guard.runEnded({ runId, success: true }, { agentId: agent, sessionKey: `agent:${agent}:t`, runId });

    it("flags a wake that was given the block and neither replied nor marked", async () => {
      const f = makeFixture();
      f.guard.blockGiven({ agentId: "mind", sessionKey: "agent:mind:t", runId: "w1" });
      await f.call("mind", "exec", { command: "hands/x mentions --status offered" }, { runId: "w1" });
      end(f, "w1");
      expect(lines(f)).toMatchObject([{ agent: "mind", run: "w1", block: true, replies: { x: 0, mail: 0 }, marks: 0, owed: true }]);
    });

    it("a reply, or a mark of a mention or mail as not worth answering, pays the pass", async () => {
      const f = makeFixture();
      for (const [run, command] of [["a", "bin/teeny do '{\"do\": \"reply_x\", \"to\": \"1\", \"text\": \"hi\"}'"], ["b", "hands/x mark 5 --status skipped --note 'a bare link'"], ["c", "hands/stimuli close"], ["d", "hands/x reply --to 1"]] as const) {
        f.guard.blockGiven({ agentId: "mind", sessionKey: "agent:mind:t", runId: run });
        await f.call("mind", "exec", { command }, { runId: run });
        end(f, run);
      }
      expect(lines(f).map((l) => [l.run, l.owed])).toEqual([["a", false], ["b", false], ["c", false], ["d", false]]);
      expect(lines(f)[0]).toMatchObject({ replies: { x: 1, mail: 0 }, marks: 0 });
      expect(lines(f)[1]).toMatchObject({ replies: { x: 0, mail: 0 }, marks: 1 });
    });

    it("a run that was given no block owes nothing", async () => {
      const f = makeFixture();
      end(f, "quiet");
      expect(lines(f)).toMatchObject([{ run: "quiet", block: false, owed: false }]);
    });

    it("counts only the marking hands: hands/x mentions and a mark of something else are not marks", () => {
      expect(countMarks("hands/x mentions --status offered")).toBe(0);
      expect(countMarks("hands/x mark 5 --status skipped && hands/stimuli close")).toBe(2);
      expect(countMarks("echo hands/x mark")).toBe(0);
    });
  });

  it("refuses the 3rd mail reply, counts the broker's reply_x and the timeout wrapper, and the channels are separate", async () => {
    const f = makeFixture();
    expect(blocked(await mail(f, "b"))).toBeUndefined();
    expect(blocked(await mail(f, "b"))).toBeUndefined();
    expect(blocked(await mail(f, "b"))).toMatch(/already sent its 2 mail replies/);
    expect(blocked(await f.call("mind", "exec", { command: "timeout 30 hands/x reply --to 1" }, { runId: "b" }))).toBeUndefined();
    expect(blocked(await f.call("mind", "exec", { command: "bin/teeny do '{\"do\": \"reply_x\", \"to\": \"1\", \"text\": \"hi\"}'" }, { runId: "b" }))).toBeUndefined();
    expect(blocked(await f.call("mind", "exec", { command: "hands/x reply --to 2 && hands/x reply --to 3" }, { runId: "b" }))).toMatch(/3 X replies/);
  });

  it("counts a hand named through a dotted path and a broker verb written with a JSON escape", async () => {
    const f = makeFixture();
    expect(blocked(await f.call("mind", "exec", { command: "hands/./x reply --to 1" }, { runId: "d" }))).toBeUndefined();
    expect(blocked(await f.call("mind", "exec", { command: "hands//x reply --to 1" }, { runId: "d" }))).toBeUndefined();
    expect(blocked(await f.call("mind", "exec", { command: "bin/teeny do '{\"do\":\"reply\\u005fx\",\"to\":\"1\",\"text\":\"hi\"}'" }, { runId: "d" }))).toBeUndefined();
    expect(blocked(await f.call("mind", "exec", { command: "hands/./x reply --to 1" }, { runId: "d" }))).toMatch(/already sent its 3 X replies/);
  });

  it("counts a body built from a file fragment as a reply, and reads only the verb of a JSON body", async () => {
    const f = makeFixture();
    const call = (command: string, runId: string) => f.call("mind", "exec", { command }, { runId });
    // `"{\"do\":$(cat work/verb.json)...}"` is one text with a file spliced in: the guard cannot read it whole.
    const mixed = 'bin/teeny do "{\\"do\\":$(cat work/verb.json),\\"to\\":\\"1\\"}"';
    expect(blocked(await call(mixed, "e"))).toBeUndefined();
    expect(blocked(await call(mixed, "e"))).toBeUndefined();
    expect(blocked(await call(mixed, "e"))).toMatch(/already sent its 2 mail replies|already sent its 3 X replies/);
    // a mail reply that mentions reply_x is one mail reply, not an X reply
    const g = makeFixture();
    const text = (n: number) => g.call("mind", "exec", { command: `bin/teeny do '{"do":"reply_mail","text":"not a reply_x ${n}"}'` }, { runId: "g" });
    expect(blocked(await text(1))).toBeUndefined();
    expect(blocked(await text(2))).toBeUndefined();
    expect(blocked(await g.call("mind", "exec", { command: "hands/x reply --to 1" }, { runId: "g" }))).toBeUndefined();
    // a JSON body whose do is something else counts nothing, whatever its text says
    for (let i = 0; i < 4; i++) {
      expect(blocked(await g.call("mind", "exec", { command: "bin/teeny do '{\"do\":\"status\",\"text\":\"reply_x reply_mail\"}'" }, { runId: "g" })), `status ${i}`).toBeUndefined();
    }
  });

  it("counts a verb that comes from a file, and a body that an earlier part of the command could have replaced", async () => {
    const f = makeFixture();
    const call = (command: string, runId: string) => f.call("mind", "exec", { command }, { runId });
    // hands/mail "$(cat verb)": the verb is unknown, so it is a mail reply
    expect(blocked(await call('hands/mail "$(cat work/verb)" < work/mail.json', "h"))).toBeUndefined();
    expect(blocked(await call('hands/mail "$(cat work/verb)" < work/mail.json', "h"))).toBeUndefined();
    expect(blocked(await call('hands/mail "$(cat work/verb)" < work/mail.json', "h"))).toMatch(/2 mail replies/);
    // a body read after another command of the same call (which may have rewritten the file) counts on every channel
    const g = makeFixture();
    const chained = 'cp work/reply.json work/intent.json && bin/teeny do "$(cat work/intent.json)"';
    expect(blocked(await g.call("mind", "exec", { command: chained }, { runId: "i" }))).toBeUndefined();
    expect(blocked(await g.call("mind", "exec", { command: chained }, { runId: "i" }))).toBeUndefined();
    expect(blocked(await g.call("mind", "exec", { command: chained }, { runId: "i" }))).toMatch(/2 mail replies/);
  });

  it("a refused call still spends the reply, and a chain of two over the cap is refused whole", async () => {
    const f = makeFixture();
    expect(blocked(await f.call("mind", "exec", { command: "hands/x reply --to 1 && hands/x reply --to 2 && hands/x reply --to 3 && hands/x reply --to 4" }, { runId: "c" }))).toMatch(/3 X replies/);
    expect(blocked(await x(f, "c"))).toBeUndefined();
  });
});

describe("the memory tools of teeny-cortexdb", () => {
  const all = ["memory_recall", "memory_list", "memory_store", "memory_forget"];

  it("belong to no agent while the memory plugin is not in the config", async () => {
    const f = makeFixture();
    for (const tool of all) expect(blocked(await f.call("mind", tool, { query: "x", content: "x", reason: "a good reason" })), tool).toMatch(/mind has no .* tool/);
    expect(f.agent("mind").tools).not.toContain("memory_recall");
  });

  it("are the mind's, and no other shell agent's", async () => {
    const f = makeFixture({ memoryTools: true });
    expect(f.agent("mind").tools).toEqual(expect.arrayContaining(all));
    expect(blocked(await f.call("mind", "memory_recall", { query: "ships" }))).toBeUndefined();
    expect(blocked(await f.call("mind", "memory_list", { limit: 5 }))).toBeUndefined();
    expect(blocked(await f.call("mind", "memory_store", { content: "the harbour opens at dawn" }))).toBeUndefined();
    expect(blocked(await f.call("mind", "memory_forget", { query: "harbour", reason: "it was retracted" }))).toBeUndefined();
    for (const id of ["worker", "operator", "evolver", "babysitter"]) {
      for (const tool of all) expect(blocked(await f.call(id, tool, { query: "x", content: "x", reason: "a good reason" })), `${id} ${tool}`).toMatch(/has no .* tool/);
    }
  });

  it("leave a tool-less agent tool-less, even with the plugin in", async () => {
    const f = makeFixture({ memoryTools: true });
    for (const id of ["teeny", "simple", "judge", "act", "writer", "editor", "teeny-mail"]) {
      expect(f.policy.agents[id], id).toBeUndefined();
      expect(blocked(await f.call(id, "memory_recall", { query: "x" })), id).toMatch(/holds no tools/);
    }
  });

  it("refuse a forget without a reason or a query, and any argument that asks for more than the tool offers", async () => {
    const f = makeFixture({ memoryTools: true });
    expect(blocked(await f.call("mind", "memory_forget", { query: "harbour" }))).toMatch(/reason/);
    expect(blocked(await f.call("mind", "memory_forget", { query: "harbour", reason: "short" }))).toMatch(/reason/);
    expect(blocked(await f.call("mind", "memory_forget", { reason: "it was retracted" }))).toMatch(/query/);
    expect(blocked(await f.call("mind", "memory_forget", { query: "ha", reason: "it was retracted" }))).toMatch(/query/);
    for (const extra of [{ confirmAll: true }, { all: true }, { scope: "app:x" }, { cascade: "redact_events" }, { ids: ["a"] }]) {
      expect(blocked(await f.call("mind", "memory_forget", { query: "harbour", reason: "it was retracted", ...extra })), JSON.stringify(extra)).toMatch(/takes query, reason and nothing else/);
    }
    expect(blocked(await f.call("mind", "memory_recall", { query: "" }))).toMatch(/query/);
    expect(blocked(await f.call("mind", "memory_recall", { query: "x", scope: "other" }))).toMatch(/nothing else/);
    expect(blocked(await f.call("mind", "memory_store", { content: "x".repeat(4001) }))).toMatch(/longer than/);
    expect(blocked(await f.call("mind", "memory_store", {}))).toMatch(/content/);
    expect(blocked(await f.call("mind", "memory_list", { query: "x" }))).toMatch(/nothing else/);
  });

  it("count against the run's tool-call budget like any other tool", async () => {
    const f = makeFixture({ memoryTools: true });
    const max = f.agent("mind").maxToolCalls;
    let last: string | undefined;
    for (let i = 0; i <= max; i++) last = blocked(await f.call("mind", "memory_list", {}, { runId: "budget" }));
    expect(last).toMatch(/tool calls/);
  });
});

describe("a call repeated in a row", () => {
  const same = { path: "pr.json" };
  it("is refused on the third identical call, and a different call runs and resets the count", async () => {
    const f = makeFixture();
    expect(f.agent("babysitter").repeatLimit).toBe(3);
    const run = { runId: "rep-1" };
    expect(await f.call("babysitter", "read", same, run)).toBeDefined();
    expect(blocked(await f.call("babysitter", "read", same, run))).toBeUndefined();
    expect(blocked(await f.call("babysitter", "read", same, run))).toMatch(/3 times in a row; change it or stop/);
    // a different call runs normally ...
    expect(blocked(await f.call("babysitter", "read", { path: "other.json" }, run))).toBeUndefined();
    // ... and the count starts again
    expect(blocked(await f.call("babysitter", "read", same, run))).toBeUndefined();
    expect(blocked(await f.call("babysitter", "read", same, run))).toBeUndefined();
    expect(blocked(await f.call("babysitter", "read", same, run))).toMatch(/3 times/);
  });

  it("ends the run as a loop on the fifth, records it, and refuses every call after", async () => {
    const f = makeFixture();
    const run = { runId: "rep-2" };
    for (let i = 0; i < 4; i++) await f.call("babysitter", "read", same, run);
    expect(blocked(await f.call("babysitter", "read", same, run))).toMatch(/ends here as a loop/);
    expect(blocked(await f.call("babysitter", "read", { path: "other.json" }, run))).toMatch(/ended as a loop/);
    const lines = readFileSync(join(f.paths.stateDir, "mind", "loops.jsonl"), "utf8").trim().split("\n").map((l) => JSON.parse(l));
    expect(lines).toHaveLength(1);
    expect(lines[0]).toMatchObject({ agent: "babysitter", run: "rep-2", status: "loop", tool: "read", calls: 5 });
    // what it kept calling, for the babysitter's next brief
    expect(lines[0].call).toBe(JSON.stringify(same));
    // another run is unaffected
    expect(blocked(await f.call("babysitter", "read", same, { runId: "rep-3" }))).toBeUndefined();
  });

  it("keeps only the start of a long looping call on its line", async () => {
    const f = makeFixture();
    const long = { command: `grep -rn ${"x".repeat(1000)} repo` };
    for (let i = 0; i < 5; i++) await f.call("babysitter", "exec", long, { runId: "rep-long" });
    const line = JSON.parse(readFileSync(join(f.paths.stateDir, "mind", "loops.jsonl"), "utf8").trim());
    expect(line.call).toHaveLength(300);
    expect(line.call.startsWith('{"command":"grep -rn x')).toBe(true);
  });

  it("counts the same arguments in another key order as the same call, and records a run id that only the event carries", async () => {
    const f = makeFixture();
    const call = (params: Record<string, unknown>) => f.guard.beforeToolCall({ toolName: "read", params, runId: "ev-1" }, { agentId: "babysitter" });
    await call({ path: "pr.json", offset: 0 });
    await call({ offset: 0, path: "pr.json" });
    expect(blocked(await call({ path: "pr.json", offset: 0 }))).toMatch(/3 times/);
    await call({ offset: 0, path: "pr.json" });
    expect(blocked(await call({ path: "pr.json", offset: 0 }))).toMatch(/as a loop/);
    const line = JSON.parse(readFileSync(join(f.paths.stateDir, "mind", "loops.jsonl"), "utf8").trim());
    expect(line.run).toBe("ev-1");
  });

  it("puts the turn's run id and session key on the loop line, so the core can end that turn (#737)", async () => {
    const f = makeFixture();
    const ctx = { agentId: "babysitter", sessionKey: "agent:babysitter:cron:job-1:run:sess-7", runId: "run-7" };
    const call = () => f.guard.beforeToolCall({ toolName: "read", params: { path: "pr.json" } }, ctx);
    for (let i = 0; i < 5; i++) await call();
    for (let i = 0; i < 3; i++) expect(blocked(await call())).toMatch(/ended as a loop/);
    const lines = readFileSync(join(f.paths.stateDir, "mind", "loops.jsonl"), "utf8").trim().split("\n").map((l) => JSON.parse(l));
    expect(lines).toEqual([expect.objectContaining({ agent: "babysitter", run: "run-7", runId: "run-7", sessionKey: "agent:babysitter:cron:job-1:run:sess-7", calls: 5 })]);
  });

  it("forgets a run's count when it ends, even if its calls were counted under the session key", async () => {
    const f = makeFixture();
    const ctx = { agentId: "babysitter", sessionKey: "sess-1" };
    const call = () => f.guard.beforeToolCall({ toolName: "read", params: { path: "pr.json" } }, ctx);
    for (let i = 0; i < 5; i++) await call();
    expect(blocked(await call())).toMatch(/ended as a loop/);
    f.guard.runEnded({ runId: "run-9", success: true }, ctx);
    expect(blocked(await call())).toBeUndefined();
  });

  it("is off for an agent that sets no repeat_limit", async () => {
    const f = makeFixture();
    expect(f.agent("mind").repeatLimit).toBeUndefined();
    for (let i = 0; i < 10; i++) expect(blocked(await f.call("mind", "tool_search", { query: "x" }, { runId: "rep-4" }))).toBeUndefined();
  });
});

describe("the wake block, once a run", () => {
  it("holds a run across its attempts for WAKE_BLOCK_HOLD_MS, whatever agent_end says, and only for waking agents", () => {
    let now = Date.parse("2026-12-03T19:41:53Z");
    const f = makeFixture({ now: () => now });
    const guard = new Guardrails({ ...f.policy, wakeContext: { agents: ["mind"], argv: ["/bin/true"], cwd: f.root, maxChars: 100, timeoutMs: 1000 } }, { now: () => now });
    const run = { agentId: "mind", sessionKey: "agent:mind:cron:j:run:s", runId: "9d562ddc" };
    expect(guard.firstBuild(run)).toBe(true);
    guard.runEnded({ runId: "9d562ddc", success: false }, run);
    now += 22 * 60 * 1000;
    expect(guard.firstBuild(run)).toBe(false);
    now += WAKE_BLOCK_HOLD_MS;
    expect(guard.firstBuild(run)).toBe(true);
    // an agent that is not given wake blocks always counts as first
    expect(guard.firstBuild({ agentId: "worker", runId: "w" })).toBe(true);
    expect(guard.firstBuild({ agentId: "worker", runId: "w" })).toBe(true);
  });
});
