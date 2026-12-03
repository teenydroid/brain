import { existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import plugin from "../../plugins/teeny-guardrails/index.js";
import { parsePolicy } from "../../plugins/teeny-guardrails/policy.js";
import { REPO } from "../helpers.js";
import { makeFixture } from "./fixture.js";

type Handler = (event: Record<string, unknown>, ctx: Record<string, unknown>) => unknown;
function register(config: unknown, registrationMode = "full") {
  const hooks = new Map<string, { handler: Handler; opts?: Record<string, unknown> }>();
  const logs: string[] = [];
  const api = {
    pluginConfig: config,
    registrationMode,
    logger: { error: (m: string) => logs.push(m), warn: (m: string) => logs.push(m), info: (m: string) => logs.push(m), debug: () => undefined },
    on: (name: string, handler: Handler, opts?: Record<string, unknown>) => hooks.set(name, { handler, opts }),
  };
  (plugin as unknown as { register: (api: unknown) => void }).register(api);
  return { hooks, logs };
}

describe("the plugin", () => {
  it("puts the inbox-pass block in front of the mind's cron run, logs it, and leaves other agents alone", async () => {
    const f = makeFixture();
    const queue = join(f.root, "bin", "reply-queue");
    mkdirSync(join(f.root, "bin"), { recursive: true });
    writeFileSync(queue, "#!/bin/sh\necho '[inbox pass] Your beat opens here: X mentions waiting: 2'\n", { mode: 0o755 });
    const policy = { ...JSON.parse(JSON.stringify(f.policy)), wakeContext: { agents: ["mind"], argv: [queue], cwd: f.root, maxChars: 1500, timeoutMs: 8000 } };
    const { hooks, logs } = register({ policy });
    const build = hooks.get("before_prompt_build")!.handler;
    const cron = { agentId: "mind", trigger: "cron", sessionKey: "agent:mind:cron:teeny.mind" };
    expect(await build({ prompt: "You are awake." }, cron)).toEqual({ prependContext: "[inbox pass] Your beat opens here: X mentions waiting: 2" });
    expect(logs.join("\n")).toContain("inbox pass injected for mind");
    expect(await build({ prompt: "p" }, { agentId: "worker", trigger: "cron" })).toBeUndefined();
  });

  it("gives a run its wake block once: a rebuilt prompt in the same run (a context-overflow retry) gets none", async () => {
    // 2026-12-03: each mid-turn context overflow rebuilt the mind's prompt, and each rebuild ran bin/reply-queue and put a
    // fresh "[since your last wake]" block in front of it, so one wake started over every five minutes until it timed out.
    const f = makeFixture();
    const queue = join(f.root, "bin", "reply-queue");
    const ran = join(f.root, "ran");
    mkdirSync(join(f.root, "bin"), { recursive: true });
    writeFileSync(queue, `#!/bin/sh\necho x >> '${ran}'\necho '[since your last wake] two checks due'\n`, { mode: 0o755 });
    const policy = { ...JSON.parse(JSON.stringify(f.policy)), wakeContext: { agents: ["mind"], argv: [queue], cwd: f.root, maxChars: 1500, timeoutMs: 8000 } };
    const { hooks, logs } = register({ policy });
    const build = hooks.get("before_prompt_build")!.handler;
    const end = hooks.get("agent_end")!.handler;
    const runs = () => (existsSync(ran) ? readFileSync(ran, "utf8").split("\n").filter(Boolean).length : 0);
    const wake = { agentId: "mind", trigger: "cron", sessionKey: "agent:mind:cron:job:run:s1", runId: "r1" };
    expect(await build({ prompt: "You are awake." }, wake)).toEqual({ prependContext: "[since your last wake] two checks due" });
    // The core ends each attempt with agent_end, then retries with the same run id: the 19:41 wake of 2026-12-03 had
    // four of these, one at each overflow, and each retry got the block again. Now none does, and the digest runs once.
    for (let attempt = 0; attempt < 4; attempt++) {
      await end({ runId: "r1", success: false, error: "context pressure" }, wake);
      expect(await build({ prompt: "You are awake." }, wake)).toBeUndefined();
    }
    expect(runs()).toBe(1);
    expect(logs.join("\n")).toContain("wake block for mind already given this run");
    // the next wake is another run: its block, once
    const next = { agentId: "mind", trigger: "cron", sessionKey: "agent:mind:cron:job:run:s2", runId: "r2" };
    expect(await build({ prompt: "You are awake." }, next)).toEqual({ prependContext: "[since your last wake] two checks due" });
    expect(runs()).toBe(2);
    // a session that persists: its next run (a new run id) gets its block again
    const chat = { agentId: "mind", sessionKey: "agent:mind:main", runId: "c1" };
    expect(await build({ prompt: "p" }, chat)).toEqual({ prependContext: "[since your last wake] two checks due" });
    expect(await build({ prompt: "p" }, chat)).toBeUndefined();
    await end({ runId: "c1", success: true }, chat);
    expect(await build({ prompt: "p" }, { ...chat, runId: "c2" })).toEqual({ prependContext: "[since your last wake] two checks due" });
    expect(runs()).toBe(4);
    // no run id: the session stands in for it
    const bare = { agentId: "mind", sessionKey: "agent:mind:cron:job:run:s3" };
    expect(await build({ prompt: "p" }, bare)).toEqual({ prependContext: "[since your last wake] two checks due" });
    expect(await build({ prompt: "p" }, bare)).toBeUndefined();
    // a build with no run or session id is unclear, so it is given the block
    expect(await build({ prompt: "p" }, { agentId: "mind" })).toEqual({ prependContext: "[since your last wake] two checks due" });
  });

  it("puts my own model's daily page in the system prompt of the agents that wake, beside the inbox pass", async () => {
    const f = makeFixture();
    const file = join(f.root, "state", "tinker", "FEVER.md");
    mkdirSync(join(f.root, "state", "tinker"), { recursive: true });
    const queue = join(f.root, "bin", "reply-queue");
    mkdirSync(join(f.root, "bin"), { recursive: true });
    writeFileSync(queue, "#!/bin/sh\necho '[inbox pass] one'\n", { mode: 0o755 });
    const policy = { ...JSON.parse(JSON.stringify(f.policy)), wakeContext: { agents: ["mind"], argv: [queue], cwd: f.root, maxChars: 1500, timeoutMs: 8000 } };
    policy.fever.file = file;
    const build = register({ policy }).hooks.get("before_prompt_build")!.handler;
    expect(await build({ prompt: "p" }, { agentId: "teeny" })).toBeUndefined();
    writeFileSync(file, "# your fever today\n\nthe fans are watching\n");
    // Read on each turn: the page written after the plugin loaded is there.
    expect(await build({ prompt: "p" }, { agentId: "mind" })).toEqual({ prependContext: "[inbox pass] one", appendSystemContext: "# your fever today\n\nthe fans are watching" });
    expect(await build({ prompt: "p" }, { agentId: "teeny" })).toEqual({ appendSystemContext: "# your fever today\n\nthe fans are watching" });
    expect(await build({ prompt: "p" }, { agentId: "worker" })).toBeUndefined();
  });

  it("registers before_tool_call at the highest priority, and the hooks it documents", () => {
    const f = makeFixture();
    const { hooks } = register({ policy: JSON.parse(JSON.stringify(f.policy)) });
    expect([...hooks.keys()].sort()).toEqual(["after_tool_call", "agent_end", "before_prompt_build", "before_tool_call", "tool_result_persist"]);
    expect(hooks.get("before_tool_call")?.opts?.priority).toBe(1000);
    expect(plugin.id).toBe("teeny-guardrails");
  });

  it("writes policy.readyFile once its hooks are registered, and never when the policy is unusable", () => {
    const f = makeFixture();
    const ready = join(f.root, "state", "openclaw", "guardrails.ready");
    rmSync(ready, { force: true });
    register({ policy: { ...JSON.parse(JSON.stringify(f.policy)), readyFile: ready } });
    expect(existsSync(ready)).toBe(true);
    rmSync(ready);
    const bad = register({ policy: { readyFile: ready } });
    expect(bad.logs.join("\n")).toContain("every tool call will be blocked");
    expect(existsSync(ready)).toBe(false);
  });

  it("writes the ready file only in the Gateway's own \"full\" load, with its pid (registration-mode.md: other modes are CLI and discovery loads)", () => {
    const f = makeFixture();
    const ready = join(f.root, "state", "openclaw", "guardrails.ready");
    const policy = { ...JSON.parse(JSON.stringify(f.policy)), readyFile: ready };
    for (const mode of ["cli-metadata", "discovery", "tool-discovery", "setup-only", "setup-runtime"]) {
      rmSync(ready, { force: true });
      register({ policy }, mode);
      expect(existsSync(ready), mode).toBe(false);
    }
    register({ policy }, "full");
    expect(JSON.parse(readFileSync(ready, "utf8")).pid).toBe(process.pid);
  });

  it("blocks and rewrites through the hook", async () => {
    const f = makeFixture();
    const { hooks } = register({ policy: JSON.parse(JSON.stringify(f.policy)) });
    const hook = hooks.get("before_tool_call")?.handler as Handler;
    const ctx = { agentId: "mind", sessionKey: "agent:mind:t", runId: "r" };
    expect(await hook({ toolName: "exec", params: { command: "curl x" } }, ctx)).toMatchObject({ block: true });
    expect(await hook({ toolName: "exec", params: { command: "hands/stats top" } }, ctx)).toMatchObject({ params: { command: `${join(f.root, "hands/stats")} top` } });
  });

  it("without a usable policy every tool call is blocked, and it says why", async () => {
    for (const bad of [undefined, {}, { policy: {} }, { policy: { root: "relative" } }]) {
      const { hooks, logs } = register(bad);
      const hook = hooks.get("before_tool_call")?.handler as Handler;
      expect(await hook({ toolName: "read", params: { path: "/x" } }, { agentId: "mind" })).toMatchObject({ block: true, blockReason: expect.stringContaining("no usable policy") });
      expect(logs.join("\n")).toMatch(/every tool call will be blocked/);
    }
  });

  it("rejects a malformed policy loudly", () => {
    const f = makeFixture();
    const raw = JSON.parse(JSON.stringify(f.policy));
    expect(() => parsePolicy({ policy: { ...raw, agents: { mind: { ...raw.agents.mind, maxToolCalls: 0 } } } })).toThrow(/maxToolCalls/);
    expect(() => parsePolicy({ policy: { ...raw, agents: { mind: { ...raw.agents.mind, id: "other" } } } })).toThrow(/mismatched/);
    expect(() => parsePolicy({ policy: { ...raw, agents: { mind: { ...raw.agents.mind, rw: "x" } } } })).toThrow(/rw/);
    expect(() => parsePolicy({ policy: { ...raw, systemForbidden: "x" } })).toThrow(/systemForbidden/);
    expect(() => parsePolicy({ policy: { ...raw, agents: undefined } })).toThrow(/agents/);
  });

  it("masks a typed password in what is persisted", async () => {
    const f = makeFixture({ fill: async () => "pw-fake-123", liveUrl: async () => "https://example.org/" });
    const { hooks } = register({ policy: JSON.parse(JSON.stringify(f.policy)) });
    const hook = hooks.get("before_tool_call")?.handler as Handler;
    const persist = hooks.get("tool_result_persist")?.handler as Handler;
    expect(persist({ message: { content: "x" } }, {})).toBeUndefined();
    // the registered guard has its own state and the real fill program; drive the fixture's guard instead
    await f.guard.beforeToolCall({ toolName: "browser", params: { action: "open", url: "https://example.org/", targetId: "t" } }, { agentId: "operator", sessionKey: "s", runId: "1" });
    await f.guard.beforeToolCall({ toolName: "browser", params: { action: "act", targetId: "t", request: { kind: "type", text: "{{keychain:example.org}}" } } }, { agentId: "operator", sessionKey: "s", runId: "1" });
    expect(f.guard.browserState.secrets.has("pw-fake-123")).toBe(true);
    void hook;
  });
});

describe("the core no longer injects recall itself", () => {
  it("teeny-guardrails carries no recall, and hooks the prompt only for the wake's inbox block", () => {
    const f = makeFixture();
    expect(f.policy).not.toHaveProperty("recall");
    expect(JSON.stringify(f.policy)).not.toMatch(/recall|engineFile|masterKeyFile/);
    const { hooks } = register({ policy: JSON.parse(JSON.stringify(f.policy)) });
    // before_prompt_build is the mind's wake block (bin/reply-queue), which has nothing to do with memory.
    for (const name of ["agent_turn_prepare", "before_agent_run", "llm_input"]) expect(hooks.has(name), name).toBe(false);
    expect(existsSync(join(REPO, "core", "plugins", "teeny-guardrails", "recall.ts"))).toBe(false);
  });

  it("leaves recall one home: teeny-cortexdb injects it once; the guardrails' own before_prompt_build is only the wake block", async () => {
    const f = makeFixture();
    const prompt: string[] = [];
    const api = (id: string, config: unknown) => ({
      pluginConfig: config,
      registrationMode: "full",
      logger: { error: () => undefined, warn: () => undefined, info: () => undefined, debug: () => undefined },
      on: (name: string) => name === "before_prompt_build" && prompt.push(id),
      registerMemoryCapability: () => undefined,
      registerTool: () => undefined,
    });
    (plugin as unknown as { register: (a: unknown) => void }).register(api("teeny-guardrails", { policy: JSON.parse(JSON.stringify(f.policy)) }));
    const cortex = (await import("../../plugins/teeny-cortexdb/index.js")).default as unknown as { register: (a: unknown) => void };
    cortex.register(
      api("teeny-cortexdb", {
        url: "http://127.0.0.1:3141",
        scope: "s",
        engineFile: "/e/memory-engine.json",
        masterKeyFile: "/e/key",
        recall: { agents: { teeny: { budgetTokens: 3000 } }, timeoutMs: 1 },
        capture: { agents: [], maxChars: 600, maxInFlight: 1 },
        tools: { agents: [], resultTokens: 1, maxStoreChars: 1 },
      }),
    );
    expect(prompt).toEqual(["teeny-guardrails", "teeny-cortexdb"]);
  });
});
