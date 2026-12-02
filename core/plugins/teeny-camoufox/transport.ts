// The line to driver.py: one Camoufox process, started on the first call and stopped after a quiet spell, so a
// browser holds no memory between operator runs (the profile on disk keeps the sign-ins). Calls go one at a time,
// in order, as the driver works them; a call that overruns its time kills the process, and the next call starts
// a fresh one.
import { spawn, type ChildProcessWithoutNullStreams } from "node:child_process";
import { createInterface } from "node:readline";

export type Answer = Record<string, unknown> & { ok: boolean; error?: string };

export interface Transport {
  call(op: string, args?: Record<string, unknown>, timeoutMs?: number): Promise<Answer>;
  stop(): Promise<void>;
}

export interface DriverSpec {
  python: string;
  script: string;
  /** driver.py's one argument: profile_dir, deny_file, headless, executable_path?, proxy_file?. */
  config: Record<string, unknown>;
  /** Quiet time after which the browser is closed. */
  idleMs: number;
  log?: (msg: string) => void;
}

export const DEFAULT_TIMEOUT_MS = 90_000;
/** The first call also starts Firefox, which takes longer on a cold box. */
const START_GRACE_MS = 60_000;

export class DriverProcess implements Transport {
  private child: ChildProcessWithoutNullStreams | undefined;
  private waiting = new Map<number, { resolve: (a: Answer) => void; timer: NodeJS.Timeout; child: ChildProcessWithoutNullStreams }>();
  private nextId = 1;
  private queue: Promise<unknown> = Promise.resolve();
  private idle: NodeJS.Timeout | undefined;
  private fresh = false;

  constructor(private readonly spec: DriverSpec) {}

  call(op: string, args: Record<string, unknown> = {}, timeoutMs = DEFAULT_TIMEOUT_MS): Promise<Answer> {
    const run = this.queue.then(() => this.send(op, args, timeoutMs));
    this.queue = run.catch(() => undefined);
    return run;
  }

  private ensure(): ChildProcessWithoutNullStreams {
    if (this.child && this.child.exitCode === null && !this.child.killed) return this.child;
    // Only what Firefox needs: no secret of the Gateway's reaches the browser's environment.
    const env: Record<string, string> = { PATH: process.env.PATH ?? "/usr/bin:/bin", HOME: process.env.HOME ?? "/tmp" };
    for (const k of ["LANG", "TZ", "XDG_CACHE_HOME"]) if (process.env[k]) env[k] = process.env[k] as string;
    const child = spawn(this.spec.python, [this.spec.script, JSON.stringify(this.spec.config)], { stdio: ["pipe", "pipe", "pipe"], env });
    this.child = child;
    this.fresh = true;
    createInterface({ input: child.stdout }).on("line", (line) => {
      let a: Answer & { id?: number };
      try {
        a = JSON.parse(line) as Answer & { id?: number };
      } catch {
        return;
      }
      const w = typeof a.id === "number" ? this.waiting.get(a.id) : undefined;
      if (!w) return;
      clearTimeout(w.timer);
      this.waiting.delete(a.id as number);
      w.resolve(a);
    });
    // Firefox and Playwright talk on stderr; only the last line is kept, for a crash.
    let last = "";
    createInterface({ input: child.stderr }).on("line", (line) => {
      if (line.trim()) last = line.trim().slice(0, 300);
    });
    child.on("exit", (code) => {
      if (this.child === child) this.child = undefined;
      // Only this process's calls: a killed driver's late exit must not fail a call already on its successor.
      for (const [id, w] of this.waiting) {
        if (w.child !== child) continue;
        clearTimeout(w.timer);
        w.resolve({ ok: false, error: `the Camoufox driver stopped (exit ${code ?? "signal"})` });
        this.waiting.delete(id);
      }
      if (code) this.spec.log?.(`teeny-camoufox: the driver exited with ${code}: ${last}`);
    });
    child.on("error", (e) => this.spec.log?.(`teeny-camoufox: the driver did not start: ${e.message}`));
    return child;
  }

  private send(op: string, args: Record<string, unknown>, timeoutMs: number): Promise<Answer> {
    if (this.idle) clearTimeout(this.idle);
    const child = this.ensure();
    const limit = timeoutMs + (this.fresh ? START_GRACE_MS : 0);
    this.fresh = false;
    const id = this.nextId++;
    return new Promise<Answer>((resolve) => {
      const timer = setTimeout(() => {
        this.waiting.delete(id);
        if (this.child === child) this.child = undefined;
        child.kill("SIGKILL");
        resolve({ ok: false, error: `the browser took longer than ${Math.round(limit / 1000)}s; it was restarted, and the page must be opened again` });
      }, limit);
      this.waiting.set(id, { resolve, timer, child });
      child.stdin.write(`${JSON.stringify({ ...args, id, op })}\n`);
    }).finally(() => {
      this.idle = setTimeout(() => void this.stop(), this.spec.idleMs);
      this.idle.unref();
    });
  }

  async stop(): Promise<void> {
    if (this.idle) clearTimeout(this.idle);
    const child = this.child;
    if (!child) return;
    const exited = new Promise<void>((r) => child.once("exit", () => r()));
    try {
      child.stdin.write(`${JSON.stringify({ id: 0, op: "stop" })}\n`);
      child.stdin.end();
    } catch {
      // already gone
    }
    const timer = setTimeout(() => child.kill("SIGKILL"), 15_000);
    await exited;
    clearTimeout(timer);
  }
}
