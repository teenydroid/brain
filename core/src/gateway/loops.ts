// Ends a turn the guardrails plugin has called a loop. The plugin (teeny-guardrails, `repeated()`) can only refuse
// each call: the model keeps calling, and every refused call is billed. A path-loaded plugin may not reach the
// Gateway's methods, and `before_prompt_build` runs before the loop starts (#745, #762). The core may: it holds the
// operator token, and `sessions.abort` is a session write it is already allowed to make. So the plugin writes one
// line to state/mind/loops.jsonl with the turn's run id and session key, and this tails that file and asks the
// Gateway to abort that turn, once.
//
// What the abort does, in the pinned OpenClaw (2026.11.10): with a `runId`, `sessions.abort` finds the run through
// resolveActiveEmbeddedRunOwnerByRunId and stops it (operation.abortByUser()); with only a `key`, through the
// session controller's operation for that key. Either way the run's AbortController is aborted. A cron turn is
// that kind of embedded run, inside the Gateway. The agent loop checks the signal before each turn and before
// each tool call, and an aborted reply runs no tools, so nothing after the abort reaches a tool. The guard keeps
// refusing every call in between.
import { closeSync, openSync, readSync, statSync } from "node:fs";
import { execFile } from "node:child_process";
import { openclawCommand } from "./cli.js";
import type { Exec } from "./client.js";

export interface LoopLine {
  agent?: string;
  runId?: string;
  sessionKey?: string;
}

type Log = (level: "info" | "warn" | "error", msg: string, fields?: Record<string, unknown>) => void;

export interface LoopAborterOptions {
  /** state/mind/loops.jsonl */
  file: string;
  /** Env for the openclaw CLI, the same one the agent runner uses. */
  env: () => NodeJS.ProcessEnv;
  log: Log;
  exec?: Exec;
  command?: { cmd: string; args: string[] };
  /** How often the file is checked (default 1 s). */
  intervalMs?: number;
}

const MAX_SEEN = 500;
const MAX_READ = 1024 * 1024;

const defaultExec: Exec = (cmd, args, opts) =>
  new Promise((resolve) => {
    execFile(cmd, args, { env: opts.env, timeout: opts.timeout, maxBuffer: opts.maxBuffer, encoding: "utf8" }, (err, stdout, stderr) => {
      const code = err ? (typeof (err as { code?: unknown }).code === "number" ? (err as { code: number }).code : 1) : 0;
      resolve({ stdout, stderr, code });
    });
  });

/** The abort's answer: "aborted", "no-active-run", or why the call failed. */
export function abortStatus(out: { stdout: string; stderr: string; code: number }): string {
  try {
    const doc = JSON.parse(out.stdout) as Record<string, unknown>;
    const body = (typeof doc.result === "object" && doc.result !== null ? doc.result : typeof doc.payload === "object" && doc.payload !== null ? doc.payload : doc) as Record<string, unknown>;
    if (typeof body.status === "string") return body.status;
    if (body.ok === false || doc.ok === false) return "error";
  } catch {
    // not JSON
  }
  return out.code === 0 ? "unknown" : `exit ${out.code}: ${(out.stderr || out.stdout).trim().slice(0, 200)}`;
}

export class LoopAborter {
  private offset = 0;
  private timer: NodeJS.Timeout | undefined;
  private busy: Promise<void> | undefined;
  private readonly seen = new Set<string>();

  constructor(private readonly opts: LoopAborterOptions) {}

  /** Starts at the file's end: a loop recorded before the core started belongs to a turn that is already over. */
  start(): void {
    this.offset = this.size();
    this.timer = setInterval(() => void this.check(), this.opts.intervalMs ?? 1000);
    this.timer.unref();
  }

  async stop(): Promise<void> {
    clearInterval(this.timer);
    this.timer = undefined;
    await this.busy;
  }

  /** Reads the lines added since the last check and aborts each one's turn. One check runs at a time. */
  check(): Promise<void> {
    if (!this.busy) {
      this.busy = this.read()
        .catch((e: unknown) => this.opts.log("warn", "could not read the loop records", { error: e instanceof Error ? e.message : String(e) }))
        .finally(() => {
          this.busy = undefined;
        });
    }
    return this.busy;
  }

  private size(): number {
    try {
      return statSync(this.opts.file).size;
    } catch {
      return 0;
    }
  }

  private async read(): Promise<void> {
    const size = this.size();
    if (size < this.offset) this.offset = 0; // the file was replaced or cut
    if (size === this.offset) return;
    const len = Math.min(size - this.offset, MAX_READ);
    const buf = Buffer.alloc(len);
    const fd = openSync(this.opts.file, "r");
    try {
      readSync(fd, buf, 0, len, this.offset);
    } finally {
      closeSync(fd);
    }
    const text = buf.toString("utf8");
    const end = text.lastIndexOf("\n");
    if (end < 0) {
      // a line still being written, unless it alone fills the read
      if (len === MAX_READ) this.offset += len;
      return;
    }
    this.offset += Buffer.byteLength(text.slice(0, end + 1));
    for (const raw of text.slice(0, end).split("\n")) {
      let line: LoopLine;
      try {
        line = JSON.parse(raw) as LoopLine;
      } catch {
        continue;
      }
      await this.abort(line);
    }
  }

  /** Asks the Gateway to abort the line's turn, once per turn. */
  async abort(line: LoopLine): Promise<void> {
    const runId = typeof line.runId === "string" && line.runId ? line.runId : undefined;
    const key = typeof line.sessionKey === "string" && line.sessionKey ? line.sessionKey : undefined;
    const id = runId ?? key;
    if (!id || this.seen.has(id)) return;
    this.seen.add(id);
    if (this.seen.size > MAX_SEEN) this.seen.delete(this.seen.values().next().value as string);
    // Both together first (the Gateway checks they belong to each other); then each alone, in case one is stale.
    const tries: Record<string, string>[] = [];
    if (runId && key) tries.push({ key, runId });
    if (runId) tries.push({ runId });
    if (key) tries.push({ key });
    const { cmd, args: lead } = this.opts.command ?? openclawCommand();
    const answers: string[] = [];
    for (const params of tries) {
      const out = await (this.opts.exec ?? defaultExec)(cmd, [...lead, "gateway", "call", "sessions.abort", "--params", JSON.stringify(params), "--json"], {
        env: this.opts.env(),
        timeout: 30_000,
        maxBuffer: 1024 * 1024,
      });
      const status = abortStatus(out);
      answers.push(status);
      if (status === "aborted") {
        this.opts.log("info", "ended a looping turn", { agent: line.agent, ...params });
        return;
      }
    }
    this.opts.log("warn", "could not end a looping turn", { agent: line.agent, runId, sessionKey: key, answers });
  }
}
