import { appendFileSync, mkdirSync, mkdtempSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import type { Exec } from "../../src/gateway/client.js";
import { abortStatus, LoopAborter } from "../../src/gateway/loops.js";
import { blocked, makeFixture } from "../plugins/fixture.js";

const made: string[] = [];
afterEach(() => {
  for (const dir of made.splice(0)) rmSync(dir, { recursive: true, force: true });
});

function scratch(): string {
  const dir = mkdtempSync(join(tmpdir(), "loops-"));
  made.push(dir);
  return join(dir, "loops.jsonl");
}

/** A fake `openclaw gateway call`: records each sessions.abort and answers with the given statuses in turn. */
function gateway(answers: string[] = []) {
  const calls: { args: string[]; params: Record<string, unknown> }[] = [];
  const exec: Exec = async (_cmd, args) => {
    const params = JSON.parse(args[args.indexOf("--params") + 1] ?? "{}") as Record<string, unknown>;
    calls.push({ args, params });
    const status = answers.shift() ?? "aborted";
    return { stdout: JSON.stringify({ ok: true, abortedRunId: status === "aborted" ? params.runId ?? "r" : null, status }), stderr: "", code: 0 };
  };
  return { calls, exec };
}

function aborter(file: string, exec: Exec, logs: string[] = []) {
  return new LoopAborter({ file, env: () => ({}), exec, command: { cmd: "openclaw", args: [] }, log: (_l, m) => void logs.push(m), intervalMs: 60_000 });
}

const line = (o: Record<string, unknown>) => `${JSON.stringify({ at: "2026-12-02T00:00:00Z", status: "loop", tool: "read", calls: 22, ...o })}\n`;

describe("LoopAborter", () => {
  it("ends the turn the guard called a loop, once, through sessions.abort (#737)", async () => {
    // The real guard, fed the same call over and over, writes the loop line; the core reads it and aborts that turn.
    const f = makeFixture();
    const file = join(f.paths.stateDir, "mind", "loops.jsonl");
    const gw = gateway();
    const a = aborter(file, gw.exec);
    a.start();
    try {
      const ctx = { agentId: "babysitter", sessionKey: "agent:babysitter:cron:job-1:run:sess-1", runId: "run-1" };
      const call = () => f.guard.beforeToolCall({ toolName: "read", params: { path: "pr.json" } }, ctx);
      for (let i = 0; i < 5; i++) await call();
      // Every call between the verdict and the abort is refused, so none reaches the tool.
      for (let i = 0; i < 4; i++) expect(blocked(await call())).toMatch(/ended as a loop/);
      await a.check();
      await a.check();
      expect(gw.calls).toHaveLength(1);
      expect(gw.calls[0]?.args.slice(0, 3)).toEqual(["gateway", "call", "sessions.abort"]);
      expect(gw.calls[0]?.args).toContain("--json");
      expect(gw.calls[0]?.params).toEqual({ key: "agent:babysitter:cron:job-1:run:sess-1", runId: "run-1" });
    } finally {
      await a.stop();
    }
  });

  it("leaves alone the loops recorded before it started: those turns are over", async () => {
    const file = scratch();
    writeFileSync(file, line({ agent: "babysitter", runId: "old" }));
    const gw = gateway();
    const a = aborter(file, gw.exec);
    a.start();
    await a.check();
    expect(gw.calls).toHaveLength(0);
    appendFileSync(file, line({ agent: "babysitter", runId: "new" }));
    await a.check();
    await a.stop();
    expect(gw.calls.map((c) => c.params)).toEqual([{ runId: "new" }]);
  });

  it("aborts a run once even when its loop is written twice, and waits for a line still being written", async () => {
    const file = scratch();
    mkdirSync(join(file, ".."), { recursive: true });
    const gw = gateway();
    const a = aborter(file, gw.exec);
    a.start();
    const whole = line({ agent: "mind", runId: "r2", sessionKey: "k2" });
    appendFileSync(file, whole.slice(0, 20));
    await a.check();
    expect(gw.calls).toHaveLength(0);
    appendFileSync(file, whole.slice(20) + whole + "not json\n");
    await a.check();
    await a.stop();
    expect(gw.calls).toHaveLength(1);
  });

  it("keeps the abort on the recorded run: the pair, then the run id alone, never the key alone", async () => {
    const file = scratch();
    writeFileSync(file, "");
    const gw = gateway(["no-active-run", "aborted"]);
    const logs: string[] = [];
    const a = aborter(file, gw.exec, logs);
    a.start();
    appendFileSync(file, line({ agent: "babysitter", runId: "r3", sessionKey: "k3" }));
    await a.check();
    await a.check();
    await a.stop();
    expect(gw.calls.map((c) => c.params)).toEqual([{ key: "k3", runId: "r3" }, { runId: "r3" }]);
    expect(logs).toContain("ended a looping turn");
  });

  it("settles a turn that had already ended, and skips a line with neither a run id nor a key", async () => {
    const file = scratch();
    writeFileSync(file, "");
    const gw = gateway(["no-active-run"]);
    const logs: string[] = [];
    const a = aborter(file, gw.exec, logs);
    a.start();
    appendFileSync(file, line({ agent: "babysitter", run: "" }) + line({ agent: "babysitter", runId: "r4" }));
    await a.check();
    await a.check();
    await a.stop();
    expect(gw.calls.map((c) => c.params)).toEqual([{ runId: "r4" }]);
    expect(logs).toContain("a looping turn had already ended");
  });

  it("tries a failed abort again later, and gives up after three rounds", async () => {
    const file = scratch();
    writeFileSync(file, "");
    let now = 0;
    const calls: Record<string, unknown>[] = [];
    const exec: Exec = async (_cmd, args) => {
      calls.push(JSON.parse(args[args.indexOf("--params") + 1] ?? "{}") as Record<string, unknown>);
      return { stdout: "", stderr: "gateway closed", code: 1 };
    };
    const logs: string[] = [];
    const a = new LoopAborter({ file, env: () => ({}), exec, command: { cmd: "openclaw", args: [] }, log: (_l, m) => void logs.push(m), intervalMs: 60_000, now: () => now });
    a.start();
    appendFileSync(file, line({ agent: "babysitter", runId: "r5" }));
    await a.check();
    expect(calls).toHaveLength(1);
    await a.check(); // not yet: the retry waits
    expect(calls).toHaveLength(1);
    now += 10_000;
    await a.check();
    expect(calls).toHaveLength(2);
    now += 20_000;
    await a.check();
    now += 60_000;
    await a.check();
    await a.stop();
    expect(calls).toHaveLength(3);
    expect(logs).toContain("gave up ending a looping turn");
  });

  it("keeps a run pending when the pair found nothing but the run id alone failed", async () => {
    const file = scratch();
    writeFileSync(file, "");
    let now = 0;
    const answers = [
      { stdout: JSON.stringify({ ok: true, status: "no-active-run" }), stderr: "", code: 0 },
      { stdout: "", stderr: "gateway closed", code: 1 },
      { stdout: JSON.stringify({ ok: true, status: "no-active-run" }), stderr: "", code: 0 },
      { stdout: JSON.stringify({ ok: true, status: "aborted" }), stderr: "", code: 0 },
    ];
    const calls: Record<string, unknown>[] = [];
    const exec: Exec = async (_cmd, args) => {
      calls.push(JSON.parse(args[args.indexOf("--params") + 1] ?? "{}") as Record<string, unknown>);
      return answers.shift() ?? { stdout: "", stderr: "", code: 1 };
    };
    const a = new LoopAborter({ file, env: () => ({}), exec, command: { cmd: "openclaw", args: [] }, log: () => undefined, intervalMs: 60_000, now: () => now });
    a.start();
    appendFileSync(file, line({ runId: "r8", sessionKey: "k8" }));
    await a.check();
    now += 10_000;
    await a.check();
    now += 60_000;
    await a.check();
    await a.stop();
    expect(calls).toEqual([{ key: "k8", runId: "r8" }, { runId: "r8" }, { key: "k8", runId: "r8" }, { runId: "r8" }]);
  });

  it("gives a loop with only a session key one round, so a retry can't end a newer turn", async () => {
    const file = scratch();
    writeFileSync(file, "");
    let now = 0;
    const calls: Record<string, unknown>[] = [];
    const exec: Exec = async (_cmd, args) => {
      calls.push(JSON.parse(args[args.indexOf("--params") + 1] ?? "{}") as Record<string, unknown>);
      return { stdout: "", stderr: "timed out", code: 1 };
    };
    const logs: string[] = [];
    const a = new LoopAborter({ file, env: () => ({}), exec, command: { cmd: "openclaw", args: [] }, log: (_l, m) => void logs.push(m), intervalMs: 60_000, now: () => now });
    a.start();
    appendFileSync(file, line({ sessionKey: "k9" }));
    await a.check();
    now += 60_000;
    await a.check();
    await a.stop();
    expect(calls).toEqual([{ key: "k9" }]);
    expect(logs).toContain("gave up ending a looping turn");
  });

  it("starts no fallback once a stop has begun", async () => {
    const file = scratch();
    writeFileSync(file, "");
    const calls: Record<string, unknown>[] = [];
    let release: () => void = () => undefined;
    const exec: Exec = (_cmd, args) => {
      calls.push(JSON.parse(args[args.indexOf("--params") + 1] ?? "{}") as Record<string, unknown>);
      return new Promise((resolve) => {
        release = () => resolve({ stdout: JSON.stringify({ ok: true, status: "no-active-run" }), stderr: "", code: 0 });
      });
    };
    const a = aborter(file, exec);
    a.start();
    appendFileSync(file, line({ runId: "r10", sessionKey: "k10" }));
    const checking = a.check();
    await new Promise((r) => setTimeout(r, 10));
    const stopping = a.stop();
    release();
    await checking;
    await stopping;
    expect(calls).toEqual([{ key: "k10", runId: "r10" }]);
  });

  it("aborts each loop of a session recorded without a run id, by its key", async () => {
    const file = scratch();
    writeFileSync(file, "");
    const gw = gateway();
    const a = aborter(file, gw.exec);
    a.start();
    appendFileSync(file, line({ sessionKey: "k6", at: "2026-12-02T01:00:00Z" }));
    await a.check();
    appendFileSync(file, line({ sessionKey: "k6", at: "2026-12-02T02:00:00Z" }));
    await a.check();
    await a.stop();
    expect(gw.calls.map((c) => c.params)).toEqual([{ key: "k6" }, { key: "k6" }]);
  });

  it("starts no abort once it is stopping", async () => {
    const file = scratch();
    writeFileSync(file, "");
    const gw = gateway();
    const a = aborter(file, gw.exec);
    a.start();
    appendFileSync(file, line({ runId: "r7" }));
    await a.stop();
    await a.check();
    expect(gw.calls).toHaveLength(0);
  });

  it("starts over when the file is cut or replaced, even by one of the same size", async () => {
    const file = scratch();
    writeFileSync(file, line({ runId: "a" }) + line({ runId: "b" }));
    const gw = gateway();
    const a = aborter(file, gw.exec);
    a.start();
    writeFileSync(file, line({ runId: "c" }));
    await a.check();
    const next = `${file}.new`;
    writeFileSync(next, line({ runId: "d" }));
    renameSync(next, file);
    await a.check();
    await a.stop();
    expect(gw.calls.map((c) => c.params)).toEqual([{ runId: "c" }, { runId: "d" }]);
  });
});

describe("abortStatus", () => {
  it("reads the status from the answer, or says why the call failed", () => {
    expect(abortStatus({ stdout: JSON.stringify({ ok: true, abortedRunId: "r", status: "aborted" }), stderr: "", code: 0 })).toBe("aborted");
    expect(abortStatus({ stdout: JSON.stringify({ result: { status: "no-active-run" } }), stderr: "", code: 0 })).toBe("no-active-run");
    expect(abortStatus({ stdout: "", stderr: "gateway closed", code: 1 })).toBe("exit 1: gateway closed");
  });
});
