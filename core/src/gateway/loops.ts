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
  at?: string;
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
  now?: () => number;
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

/** A round settles a loop when the turn was ended, or every try found it already over. Anything else is tried again. */
function settled(answers: string[]): boolean {
  return answers.includes("aborted") || (answers.length > 0 && answers.every((a) => a === "no-active-run"));
}
/** Tries per loop before it is given up; the n-th retry waits n x RETRY_MS. */
const MAX_TRIES = 3;
const RETRY_MS = 10_000;

interface Pending {
  line: LoopLine;
  tries: number;
  notBefore: number;
}

export class LoopAborter {
  private offset = 0;
  private inode = 0;
  private timer: NodeJS.Timeout | undefined;
  private busy: Promise<void> | undefined;
  private stopping = false;
  /** Loops that are settled or given up, by run id (or, without one, by session key and time). */
  private readonly seen = new Set<string>();
  private readonly pending = new Map<string, Pending>();

  constructor(private readonly opts: LoopAborterOptions) {}

  /** Starts at the file's end: a loop recorded before the core started belongs to a turn that is already over. */
  start(): void {
    const st = this.stat();
    this.offset = st.size;
    this.inode = st.ino;
    this.stopping = false;
    this.timer = setInterval(() => void this.check(), this.opts.intervalMs ?? 1000);
    this.timer.unref();
  }

  /** No abort starts after this; one already sent finishes (each is bounded by its 30 s timeout). */
  async stop(): Promise<void> {
    this.stopping = true;
    clearInterval(this.timer);
    this.timer = undefined;
    await this.busy;
  }

  /** Reads the lines added since the last check, and aborts each new loop's turn and any still owed a retry. One check runs at a time. */
  check(): Promise<void> {
    if (!this.busy) {
      this.busy = this.read()
        .then(() => this.drain())
        .catch((e: unknown) => this.opts.log("warn", "could not read the loop records", { error: e instanceof Error ? e.message : String(e) }))
        .finally(() => {
          this.busy = undefined;
        });
    }
    return this.busy;
  }

  private stat(): { size: number; ino: number } {
    try {
      const st = statSync(this.opts.file);
      return { size: st.size, ino: st.ino };
    } catch {
      return { size: 0, ino: 0 };
    }
  }

  private now(): number {
    return (this.opts.now ?? Date.now)();
  }

  private async read(): Promise<void> {
    const { size, ino } = this.stat();
    // A replaced file (another inode) or a cut one is read from its start.
    if (ino !== this.inode || size < this.offset) {
      this.offset = 0;
      this.inode = ino;
    }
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
      const id = loopId(line);
      if (id && !this.seen.has(id) && !this.pending.has(id)) this.pending.set(id, { line, tries: 0, notBefore: 0 });
    }
  }

  private settle(id: string): void {
    this.pending.delete(id);
    this.seen.add(id);
    if (this.seen.size > MAX_SEEN) this.seen.delete(this.seen.values().next().value as string);
  }

  private async drain(): Promise<void> {
    for (const [id, p] of [...this.pending]) {
      if (this.stopping) return;
      if (p.notBefore > this.now()) continue;
      const answers = await this.abort(p.line);
      if (this.stopping && !settled(answers)) return; // cut short by the stop: nothing to count
      if (settled(answers)) {
        this.settle(id);
        continue;
      }
      p.tries += 1;
      // A loop with only a session key gets one round: a retry by key could end a newer turn on that session if the
      // first call ended this one and its answer was lost. A run id names one turn, so that can be tried again.
      if (p.tries >= MAX_TRIES || !p.line.runId) {
        this.opts.log("warn", "gave up ending a looping turn", { agent: p.line.agent, runId: p.line.runId, sessionKey: p.line.sessionKey, answers });
        this.settle(id);
      } else {
        p.notBefore = this.now() + RETRY_MS * p.tries;
      }
    }
  }

  /** One round of sessions.abort for the line's turn; returns the Gateway's answers. */
  async abort(line: LoopLine): Promise<string[]> {
    const runId = typeof line.runId === "string" && line.runId ? line.runId : undefined;
    const key = typeof line.sessionKey === "string" && line.sessionKey ? line.sessionKey : undefined;
    // With a run id the abort stays on that run: the pair first (the Gateway checks they belong together), then the
    // run id alone in case the key is not the one the Gateway files the run under. Never the key alone, which would
    // stop whatever turn holds that session now. A loop recorded without a run id has only its key.
    const tries: Record<string, string>[] = runId ? [...(key ? [{ key, runId }] : []), { runId }] : key ? [{ key }] : [];
    const { cmd, args: lead } = this.opts.command ?? openclawCommand();
    const answers: string[] = [];
    for (const params of tries) {
      if (this.stopping) break;
      const out = await (this.opts.exec ?? defaultExec)(cmd, [...lead, "gateway", "call", "sessions.abort", "--params", JSON.stringify(params), "--json"], {
        env: this.opts.env(),
        timeout: 30_000,
        maxBuffer: 1024 * 1024,
      });
      const status = abortStatus(out);
      answers.push(status);
      if (status === "aborted") {
        this.opts.log("info", "ended a looping turn", { agent: line.agent, ...params });
        return answers;
      }
    }
    if (answers.length === 0) return answers;
    if (answers.every((a) => a === "no-active-run")) this.opts.log("info", "a looping turn had already ended", { agent: line.agent, runId, sessionKey: key });
    else this.opts.log("warn", "could not end a looping turn", { agent: line.agent, runId, sessionKey: key, answers });
    return answers;
  }
}

/** Which loop a line is: its run id, or, without one, its session key and time (the guard writes one line per loop). */
function loopId(line: LoopLine): string | undefined {
  if (typeof line.runId === "string" && line.runId) return `run:${line.runId}`;
  if (typeof line.sessionKey === "string" && line.sessionKey) return `key:${line.sessionKey}|${String(line.at ?? "")}`;
  return undefined;
}
