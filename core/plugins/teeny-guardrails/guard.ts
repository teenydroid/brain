// Every rule on one tool call, in one place, so the hook in index.ts is a thin
// shell and the rules are testable without a Gateway. The plugin can only
// refuse a call or narrow it (an absolute program path, a typed password); it
// never adds a tool, a path, a program or an environment variable.
import { appendFileSync, mkdirSync, readFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { checkPath, expandHome, type PathRules } from "./paths.js";
import { countMarks, countReplies, judgeExec } from "./exec.js";
import { judgeAllowedFetch, judgeBrowser, judgeUrl, newBrowserState, openclawLiveUrl, runKeychainFill, type BrowserDeps, type BrowserState } from "./browser.js";
import { exitCodeOf, NativeState } from "./native.js";
import type { AgentPolicy, GuardrailsPolicy } from "./policy.js";

export interface ToolEvent {
  toolName: string;
  params: Record<string, unknown>;
  runId?: string;
}
export interface ToolContext {
  agentId?: string;
  sessionKey?: string;
  runId?: string;
}
export type Decision = { block: true; blockReason: string } | { params: Record<string, unknown> } | undefined;

const PATH_KEYS = ["path", "file_path", "filePath", "file", "filename", "paths"];
/** Tools that never carry a path or a command and cannot reach outside the agent's own session. */
const PASSIVE = new Set(["tool_search", "memory_search", "memory_get", "process"]);
/** The tool-search controls, which are never themselves the target of a dispatch. */
const CONTROLS = new Set(["tool_search", "tool_describe", "dispatch_action"]);
const MAX_RUNS_KEPT = 4096;
/** How much of a looping call's arguments its loop line keeps. */
const LOOP_CALL_CHARS = 300;
/** How long a run counts as already given its wake block: longer than the 25 minutes a mind wake may last. */
export const WAKE_BLOCK_HOLD_MS = 30 * 60 * 1000;
/**
 * Tool calls a wake of the mind may make, by the kind bin/lib/wake_digest.py gave it (#705). A quiet wake is told to
 * write one journal line and end, and a live test ended in 2 or 3 calls: 10 leaves room for the line, a look at the
 * soonest blocked item and a slip or two. A wake owed replies or an operator's note answers a few (3 X replies and 2
 * mails a beat at most) and does what the note asks; a wake with work does a piece of it and writes down where it
 * stopped. Neither needs the agent's 250, which only a runaway reaches. The third quiet wake in a row, the one told to
 * start a project, gets the work budget. The agent's own budget still applies when it is smaller.
 */
export const WAKE_TOOL_CALLS = { quiet: 10, owed: 100, work: 150 } as const;
export type WakeKind = keyof typeof WAKE_TOOL_CALLS;
export const QUIET_WAKE_TOOL_CALLS = WAKE_TOOL_CALLS.quiet;
/** How the hourly wake's prompt starts (evals/cron.pinned.toml, jobs.mind). */
export const HOURLY_WAKE_PROMPT = "You are awake. First, the inbox pass";
/** What OpenClaw puts before a cron job's message: `[cron:<job id> <job name>] `. Only the hourly job's own name. */
const CRON_PREFIX = /^\[cron:\S+ teeny\.mind\] /;
/** The same prefix on one of the mind's own wakes (`teeny wake`, bin/lib/broker.py: `mind.<slug>`), the name caught. */
const OWN_WAKE_PREFIX = /^\[cron:\S+ (mind\.[a-z0-9][a-z0-9-]{0,31})\] /;

/** The `mind.<slug>` wake a prompt is the message of, or undefined. */
export function ownWakeOf(prompt: unknown): string | undefined {
  return typeof prompt === "string" ? OWN_WAKE_PREFIX.exec(prompt)?.[1] : undefined;
}

/**
 * The memory tools teeny-cortexdb registers (agents/definitions.ts MEMORY_TOOLS): the keys each takes. A call
 * with any other key is refused, so an argument that asks for more than the tool offers (a scope, an `all`, a
 * `confirmAll`) never reaches it. memory_forget also must name what to forget and why.
 */
const MEMORY_PARAMS: Record<string, readonly string[]> = {
  memory_recall: ["query", "limit"],
  memory_list: ["limit", "cursor"],
  memory_store: ["content", "kind"],
  memory_forget: ["query", "reason"],
};
const MEMORY_TEXT_MAX = 4000;

function judgeMemory(tool: string, params: Record<string, unknown>): string | undefined {
  const allowed = MEMORY_PARAMS[tool] as readonly string[];
  for (const key of Object.keys(params)) if (!allowed.includes(key)) return `${tool} takes ${allowed.join(", ")} and nothing else (not ${key})`;
  const text = (key: string, min: number): string | undefined => {
    const v = params[key];
    if (typeof v !== "string" || v.trim().length < min) return `${tool}: ${key} must be text of at least ${min} characters`;
    if (v.length > MEMORY_TEXT_MAX) return `${tool}: ${key} is longer than ${MEMORY_TEXT_MAX} characters`;
    return undefined;
  };
  switch (tool) {
    case "memory_recall":
      return text("query", 1);
    case "memory_store":
      return text("content", 1);
    case "memory_forget":
      return text("query", 3) ?? text("reason", 8);
    default:
      return undefined;
  }
}

/** JSON with object keys in sorted order at every depth (array order kept), so the same arguments in another key order match. */
function stable(v: unknown): string {
  if (Array.isArray(v)) return `[${v.map(stable).join(",")}]`;
  if (v !== null && typeof v === "object") {
    const o = v as Record<string, unknown>;
    return `{${Object.keys(o).sort().map((k) => `${JSON.stringify(k)}:${stable(o[k])}`).join(",")}}`;
  }
  return JSON.stringify(v) ?? "null";
}

const refuse = (why: string): Decision => ({ block: true, blockReason: `teeny-guardrails: ${why}` });

export interface GuardDeps {
  fill?: (program: string, host: string) => Promise<string>;
  liveUrl?: (profile: string, targetId: string | undefined) => Promise<string>;
  /** The clock, for the native playbooks' UTC day. */
  now?: () => number;
}

export class Guardrails {
  private readonly runs = new Map<string, number>();
  /** Runs held to a smaller budget than their agent's: wakes of the mind, by kind (WAKE_TOOL_CALLS). */
  private readonly budgets = new Map<string, { budget: number; kind: WakeKind }>();
  /** Each run's last tool call (tool and arguments) and how many times in a row it has been made. */
  private readonly repeats = new Map<string, { sig: string; n: number }>();
  /** Runs that ended as a `loop`: every further call is refused. */
  private readonly looped = new Set<string>();
  /** Replies sent so far by each run (the same key as `runs`), against AgentPolicy.replyCaps. */
  private readonly replies = new Map<string, { x: number; mail: number }>();
  /** Runs given an inbox-pass block, and how many mentions or mail each marked as not worth an answer. */
  private readonly blocks = new Map<string, number>();
  /** Runs whose prompt has been built, and when first: the wake block, and the digest that records a wake, belong to that first build. */
  private readonly woken = new Map<string, number>();
  /** The acting-hand calls a judged exec call holds, by the params object judge returned for it. */
  private readonly actingIn = new WeakMap<Record<string, unknown>, { calls: number; last: boolean }>();
  readonly browserState: BrowserState = newBrowserState();
  /** The day's count, the lock and the run log of the native playbooks (native.ts). */
  readonly native: NativeState;

  constructor(
    readonly policy: GuardrailsPolicy,
    private readonly deps: GuardDeps = {},
  ) {
    this.native = new NativeState(policy.stateDir, deps.now);
  }

  private runKeyOf(agent: AgentPolicy, ctx: ToolContext, event?: ToolEvent): string {
    return `${agent.id}|${ctx.runId ?? event?.runId ?? ctx.sessionKey ?? ""}`;
  }

  /** after_tool_call: a native hand's refusal (exit 2) gives the day's reservation back. Observation only. */
  observe(event: { toolName: string; params: Record<string, unknown>; result?: unknown; runId?: string }, ctx: ToolContext): void {
    const agent = ctx.agentId ? this.policy.agents[ctx.agentId] : undefined;
    const n = agent?.exec?.native;
    if (!agent || !n || event.toolName.toLowerCase() !== "exec" || typeof event.params.command !== "string") return;
    this.native.settle(n, this.runKeyOf(agent, ctx, event), event.params.command, exitCodeOf(event.result));
  }

  /**
   * before_prompt_build: true the first time a run of a waking agent builds its prompt, false on every later build of
   * the same run. The core rebuilds a run's prompt when its context overflows mid-turn, and on 2026-12-03 that put a
   * fresh wake block in front of my mind every five minutes of one wake: the digest recorded a new wake each time,
   * the tool budget was handed out again, and the mind started its routine over until the 25-minute limit ended it.
   * A build with neither a run nor a session id counts as first: unclear, so the block is given.
   *
   * agent_end does not forget the run: the core fires it at the end of every attempt, not only of the run (the 19:41
   * wake of 2026-12-03 had four, all with one run id, one at each overflow), so forgetting there gave each retry the
   * block again. A run is remembered by its run id for WAKE_BLOCK_HOLD_MS from its first build instead, longer than a
   * wake may last; the next run, in the same session or another, has a new run id and gets its block.
   */
  firstBuild(ctx: ToolContext): boolean {
    const agent = ctx.agentId ? this.policy.agents[ctx.agentId] : undefined;
    if (!agent || !this.policy.wakeContext?.agents.includes(agent.id)) return true;
    // The run id: every attempt of a run carries the same one, and the next run a new one. The session only stands in
    // for a run id that is missing.
    const id = ctx.runId || ctx.sessionKey;
    if (!id) return true;
    const keys = [`${agent.id}|${id}`];
    const now = (this.deps.now ?? Date.now)();
    const held = keys.map((key) => this.woken.get(key)).find((at) => at !== undefined && now - at < WAKE_BLOCK_HOLD_MS);
    if (held !== undefined) {
      for (const key of keys) if (!this.woken.has(key)) this.woken.set(key, held);
      return false;
    }
    for (const key of keys) {
      this.woken.delete(key);
      this.woken.set(key, now);
    }
    while (this.woken.size > MAX_RUNS_KEPT) this.woken.delete(this.woken.keys().next().value as string);
    return true;
  }

  /** before_prompt_build: this run was given the inbox-pass block, so it owes a reply or a mark for it. */
  blockGiven(ctx: ToolContext): void {
    const agent = ctx.agentId ? this.policy.agents[ctx.agentId] : undefined;
    if (agent?.replyCaps) this.blocks.set(this.runKeyOf(agent, ctx), 0);
  }

  /**
   * before_prompt_build, after the wake block: a wake of the mind gets the budget of the kind the digest gave it
   * (WAKE_TOOL_CALLS): `quiet` with a streak above 0 (told to end), `owed`, `work`, and the project wake (`quiet`, its
   * record's streak reset to 0) as `work`. The record is state/wake/digest.json, outside the mind's home, and counts
   * only when this run's bin/reply-queue wrote it (`started`: when the hook began). The hourly wake is matched by its
   * prompt; a wake the mind set itself (`teeny wake`, `[cron:<id> mind.<name>] `) only when the record names that
   * same job, and the digest never calls one quiet. Anything unclear leaves the full budget: this only ever narrows.
   */
  wakeGiven(ctx: ToolContext, prompt: unknown, started: number): void {
    const agent = ctx.agentId ? this.policy.agents[ctx.agentId] : undefined;
    if (!agent || !this.policy.wakeContext?.agents.includes(agent.id)) return;
    // Both ids: the tool hook may carry a run id this hook did not, or the other way round.
    const keys = [ctx.runId, ctx.sessionKey].filter((id): id is string => Boolean(id)).map((id) => `${agent.id}|${id}`);
    // The hook ran again for the same run (a retry): the run stays held until it ends.
    if (ctx.runId && this.budgets.has(`${agent.id}|${ctx.runId}`)) return;
    for (const key of keys) this.budgets.delete(key);
    if (typeof prompt !== "string") return;
    const own = ownWakeOf(prompt);
    if (!own && !prompt.replace(CRON_PREFIX, "").startsWith(HOURLY_WAKE_PROMPT)) return;
    let rec: { kind?: unknown; quiet_streak?: unknown; at?: unknown; job?: unknown } | null;
    try {
      rec = JSON.parse(readFileSync(join(this.policy.stateDir, "wake", "digest.json"), "utf8")) as typeof rec;
    } catch {
      return;
    }
    if (typeof rec !== "object" || rec === null) return;
    // One second of slack: `at` may be whole seconds.
    if (typeof rec.at !== "number" || rec.at * 1000 < started - 1000) return;
    // An own wake's record names its job: a record of the hourly wake is not this run's.
    if (own ? rec.job !== own : rec.job !== undefined) return;
    let kind: WakeKind;
    if (rec.kind === "quiet") {
      if (typeof rec.quiet_streak !== "number") return;
      kind = rec.quiet_streak > 0 ? "quiet" : "work";
    } else if (rec.kind === "owed" || rec.kind === "work") {
      kind = rec.kind;
    } else {
      return;
    }
    for (const key of keys) this.budgets.set(key, { budget: Math.min(WAKE_TOOL_CALLS[kind], agent.maxToolCalls), kind });
    while (this.budgets.size > MAX_RUNS_KEPT) this.budgets.delete(this.budgets.keys().next().value as string);
  }

  /**
   * The run's inbox-pass record, one line to state/mind/inbox-pass.jsonl (what bin/teeny pulse reads): whether
   * it was given the block, how many replies it sent or tried, how many it marked, and `owed` when it was given
   * the block and did neither. Best effort: a record that cannot be written never stops a run.
   */
  private recordPass(agent: AgentPolicy, key: string, ctx: ToolContext): void {
    const block = this.blocks.has(key);
    const replies = this.replies.get(key) ?? { x: 0, mail: 0 };
    const marks = this.blocks.get(key) ?? 0;
    this.blocks.delete(key);
    this.replies.delete(key);
    try {
      const dir = join(this.policy.stateDir, "mind");
      mkdirSync(dir, { recursive: true, mode: 0o700 });
      const owed = block && replies.x + replies.mail + marks === 0;
      const line = { at: new Date((this.deps.now ?? Date.now)()).toISOString(), agent: agent.id, run: ctx.runId ?? ctx.sessionKey ?? "", block, replies, marks, owed };
      appendFileSync(join(dir, "inbox-pass.jsonl"), `${JSON.stringify(line)}\n`, { mode: 0o600 });
    } catch {
      // not recorded
    }
  }

  /** agent_end: the run is over; its lock is released and its record written. */
  runEnded(event: { runId?: string; success: boolean; error?: string }, ctx: ToolContext): void {
    const agent = ctx.agentId ? this.policy.agents[ctx.agentId] : undefined;
    if (!agent) return;
    const full = { ...ctx, ...(event.runId ? { runId: event.runId } : {}) };
    // before_tool_call may carry no run id (the key then falls back to the session), so clear every key this run could have used.
    for (const id of new Set([event.runId, ctx.runId, ctx.sessionKey])) {
      if (id === undefined) continue;
      this.repeats.delete(`${agent.id}|${id}`);
      this.looped.delete(`${agent.id}|${id}`);
      this.budgets.delete(`${agent.id}|${id}`);
    }
    if (agent.replyCaps) this.recordPass(agent, this.runKeyOf(agent, full), full);
    if (!agent.exec?.native) return;
    this.native.end(this.runKeyOf(agent, { ...ctx, ...(event.runId ? { runId: event.runId } : {}) }), { ok: event.success, ...(event.error ? { error: event.error } : {}) });
  }

  /** Counts a tool call against its run; true when the run has spent its budget. */
  private spent(agent: AgentPolicy, key: string, sessionKey?: string): { used: number; over: boolean; budget: number; kind?: WakeKind } {
    const used = (this.runs.get(key) ?? 0) + 1;
    this.runs.delete(key);
    this.runs.set(key, used);
    if (this.runs.size > MAX_RUNS_KEPT) {
      const oldest = this.runs.keys().next().value;
      if (oldest !== undefined) this.runs.delete(oldest);
    }
    const held = this.budgets.get(key) ?? (sessionKey ? this.budgets.get(`${agent.id}|${sessionKey}`) : undefined);
    const budget = held?.budget ?? agent.maxToolCalls;
    return { used, over: used > budget, budget, ...(held ? { kind: held.kind } : {}) };
  }

  /**
   * A call identical to the run's last one (same tool, same arguments) is counted. The repeat_limit-th is refused
   * with a message to change it or stop; two more ends the run as a `loop`, which is recorded to
   * state/mind/loops.jsonl and refuses every call after it. A different call resets the count. Counted whether or
   * not the call is then allowed, so a refused repeat still counts. Only for an agent that sets repeat_limit.
   * The loop line carries the turn's run id and session key, so the core can end the turn itself
   * (core/src/gateway/loops.ts): a plugin can only refuse calls, and the model keeps calling until the turn ends.
   */
  private repeated(agent: AgentPolicy, key: string, tool: string, params: Record<string, unknown>, turn: { runId?: string; sessionKey?: string } = {}): string | undefined {
    const limit = agent.repeatLimit;
    if (limit === undefined) return undefined;
    if (this.looped.has(key)) return `this run ended as a loop on ${agent.id}; end the run`;
    const sig = `${tool}\0${stable(params)}`;
    const last = this.repeats.get(key);
    const n = last && last.sig === sig ? last.n + 1 : 1;
    this.repeats.delete(key);
    this.repeats.set(key, { sig, n });
    if (this.repeats.size > MAX_RUNS_KEPT) {
      const oldest = this.repeats.keys().next().value;
      if (oldest !== undefined) this.repeats.delete(oldest);
    }
    if (n >= limit + 2) {
      this.looped.add(key);
      if (this.looped.size > MAX_RUNS_KEPT) {
        const oldest = this.looped.values().next().value;
        if (oldest !== undefined) this.looped.delete(oldest);
      }
      this.recordLoop(agent, key, tool, n, turn, sig.slice(tool.length + 1));
      return `you have made this exact ${tool} call ${n} times in a row; the run ends here as a loop`;
    }
    if (n >= limit) return `you have made this exact ${tool} call ${n} times in a row; change it or stop`;
    return undefined;
  }

  /**
   * The loop, one line to state/mind/loops.jsonl. Best effort: a record that cannot be written never stops a run.
   * `call` is the start of the repeated call's arguments, so whoever picks the work up next can be told what the
   * run kept doing (hands/lib/teeny_hands/babysit/sitter.py puts it in the babysitter's next brief).
   */
  private recordLoop(agent: AgentPolicy, key: string, tool: string, calls: number, turn: { runId?: string; sessionKey?: string }, args: string): void {
    try {
      const dir = join(this.policy.stateDir, "mind");
      mkdirSync(dir, { recursive: true, mode: 0o700 });
      const line = { at: new Date((this.deps.now ?? Date.now)()).toISOString(), agent: agent.id, run: key.slice(agent.id.length + 1), status: "loop", tool, calls, call: args.slice(0, LOOP_CALL_CHARS),
        ...(turn.runId ? { runId: turn.runId } : {}), ...(turn.sessionKey ? { sessionKey: turn.sessionKey } : {}) };
      appendFileSync(join(dir, "loops.jsonl"), `${JSON.stringify(line)}\n`, { mode: 0o600 });
    } catch {
      // not recorded
    }
  }

  private rules(agent: AgentPolicy): PathRules {
    return { workspace: agent.workspace, rw: agent.rw, ro: agent.ro, closed: agent.closed, systemForbidden: this.policy.systemForbidden, home: this.policy.home };
  }

  async beforeToolCall(event: ToolEvent, ctx: ToolContext): Promise<Decision> {
    const agent = ctx.agentId ? this.policy.agents[ctx.agentId] : undefined;
    if (!agent) return refuse(`agent ${ctx.agentId ?? "(unknown)"} holds no tools`);
    const tool = event.toolName.toLowerCase();
    const runKey = this.runKeyOf(agent, ctx, event);
    const budget = this.spent(agent, runKey, ctx.sessionKey);
    if (budget.over) {
      return refuse(budget.kind === "quiet"
        ? `this quiet wake has made its ${budget.budget} tool calls (nothing changed since your last wake); end the wake`
        : budget.kind
          ? `this ${budget.kind} wake has made its ${budget.budget} tool calls (the budget for a ${budget.kind} wake); end the wake, and say where you stopped in your final answer`
          : `this run has made its ${budget.budget} tool calls (the budget for ${agent.id}); end the run`);
    }
    const runId = ctx.runId ?? event.runId;
    const again = this.repeated(agent, runKey, tool, event.params ?? {}, { ...(runId ? { runId } : {}), ...(ctx.sessionKey ? { sessionKey: ctx.sessionKey } : {}) });
    if (again) return refuse(again);
    // A native playbook runs one at a time: the first call of a run takes its lock (the same one bin/act takes).
    const native = agent.exec?.native;
    if (native) {
      const held = this.native.begin(native, runKey);
      if (held) return refuse(held);
    }
    const decision = await this.judge(agent, ctx, tool, event.toolName, event.params ?? {}, runKey);
    // The acting hand is counted here, before it runs, and only for a call that is otherwise allowed.
    if (native && decision && "params" in decision && tool === "exec") {
      const acting = this.actingIn.get(decision.params);
      if (acting) {
        const why = this.native.reserve(native, runKey, acting.calls, String(decision.params.command), acting.last);
        if (why) return refuse(why);
      }
    }
    return decision;
  }

  /**
   * The per-run reply caps: a run (one beat of the mind) that has already sent its allowance of replies on a
   * channel is refused the next. Counted when the call is made, as the hands' own daily caps are, so a reply the
   * hand then refuses still uses one: a beat cannot probe its way past the count. Another run, or another agent,
   * has its own count.
   */
  private repliesSpent(agent: AgentPolicy, runKey: string, command: string, cwd: string): string | undefined {
    const caps = agent.replyCaps;
    if (!caps) return undefined;
    const asked = countReplies(command, cwd);
    const channels = ["x", "mail"] as const;
    if (channels.every((c) => asked[c] === 0)) return undefined;
    const sent = this.replies.get(runKey) ?? { x: 0, mail: 0 };
    for (const c of channels) {
      const cap = caps[c];
      if (cap !== undefined && asked[c] > 0 && sent[c] + asked[c] > cap) {
        return `this run has already sent its ${cap} ${c === "x" ? "X" : "mail"} repl${cap === 1 ? "y" : "ies"} (the most one beat of ${agent.id} answers); leave the rest for the next beat`;
      }
    }
    this.replies.delete(runKey);
    this.replies.set(runKey, { x: sent.x + asked.x, mail: sent.mail + asked.mail });
    if (this.replies.size > MAX_RUNS_KEPT) {
      const oldest = this.replies.keys().next().value;
      if (oldest !== undefined) this.replies.delete(oldest);
    }
    return undefined;
  }

  /** How the browser fences reach the browser and the keychain (tests replace both). */
  private browserDeps(): BrowserDeps {
    return {
      denyFile: this.policy.browserDenyFile,
      keychainFill: this.policy.keychainFill,
      liveUrl: this.deps.liveUrl ?? (this.policy.openclaw ? openclawLiveUrl(this.policy.openclaw) : async () => { throw new Error("no way to ask the browser"); }),
      fill: this.deps.fill ?? runKeychainFill,
    };
  }

  /** One tool call against one agent's own list; the budget is already spent. */
  private async judge(agent: AgentPolicy, ctx: ToolContext, tool: string, shown: string, params: Record<string, unknown>, runKey: string): Promise<Decision> {
    const event = { toolName: shown, params };
    const holds = (name: string): boolean => agent.tools.some((t) => t.toLowerCase() === name);

    // OpenClaw offers tool_describe and dispatch_action to every agent whatever its tools.deny says. They
    // belong to the tool_search tool: an agent without it holds neither, and dispatch_action is judged as the
    // tool it names, with the arguments it passes, so it can reach nothing the agent's own list does not.
    if (tool === "tool_describe" || tool === "dispatch_action") {
      if (!holds("tool_search")) return refuse(`${agent.id} has no ${shown} tool`);
      if (tool === "tool_describe") return undefined;
      const id = params.id;
      const target = typeof id === "string" ? id.toLowerCase() : "";
      if (!target || CONTROLS.has(target)) return refuse(`dispatch_action: ${typeof id === "string" && id ? id : "(no id)"} is not a tool it may run`);
      if (!holds(target)) return refuse(`dispatch_action: ${agent.id} has no ${id as string} tool`);
      const args = params.args;
      if (args !== undefined && (typeof args !== "object" || args === null || Array.isArray(args))) return refuse("dispatch_action: args is not an object");
      const inner = await this.judge(agent, ctx, target, id as string, (args ?? {}) as Record<string, unknown>, runKey);
      if (inner && "params" in inner) return { params: { ...params, args: inner.params } };
      return inner;
    }
    if (!holds(tool)) return refuse(`${agent.id} has no ${shown} tool`);

    if (PASSIVE.has(tool)) return undefined;

    switch (tool) {
      case "read":
      case "write":
      case "edit": {
        const access = tool === "read" ? "read" : "write";
        const raws: unknown[] = [];
        for (const key of PATH_KEYS) {
          const v = params[key];
          if (Array.isArray(v)) raws.push(...v);
          else if (v !== undefined) raws.push(v);
        }
        if (raws.length === 0) return refuse(`${tool} names no path I can check`);
        for (const raw of raws) {
          const why = checkPath(this.rules(agent), raw, access);
          if (why) return refuse(`${tool}: ${why}`);
        }
        // Run the tool on the absolute path that was judged, whatever its own working folder is.
        const absolute = (raw: unknown): unknown => (typeof raw === "string" ? resolve(agent.workspace, expandHome(raw, this.policy.home)) : raw);
        const fixed: Record<string, unknown> = { ...params };
        for (const key of PATH_KEYS) {
          const v = params[key];
          if (Array.isArray(v)) fixed[key] = v.map(absolute);
          else if (v !== undefined) fixed[key] = absolute(v);
        }
        return { params: fixed };
      }
      case "exec": {
        const verdict = judgeExec(this.policy, agent, params);
        if (!verdict.ok) return refuse(`exec: ${verdict.reason}`);
        const over = this.repliesSpent(agent, runKey, params.command as string, verdict.cwd);
        if (over) return refuse(`exec: ${over}`);
        if (this.blocks.has(runKey)) this.blocks.set(runKey, (this.blocks.get(runKey) ?? 0) + countMarks(params.command as string));
        const next = { ...params, command: verdict.command, workdir: verdict.cwd };
        if (verdict.acting > 0) this.actingIn.set(next, { calls: verdict.acting, last: verdict.actingLast });
        return { params: next };
      }
      case "browser": {
        if (!agent.browser) return refuse("this agent has no browser");
        const v = await judgeBrowser(agent.browser, this.browserDeps(), this.browserState, ctx.sessionKey, params);
        if (v && "block" in v) return refuse(`browser: ${v.block}`);
        const next = v?.params ?? params;
        // A named profile keeps the mind's throwaway browser apart from the one signed in as Teeny.
        const profile = agent.browser.profile;
        if (profile && next.profile !== profile) return { params: { ...next, profile } };
        return v?.params ? { params: v.params } : undefined;
      }
      case "captcha": {
        // teeny-captcha presses the captcha on a tab of the operator's own browser: only an agent that may act in
        // that browser, and only on a page it may be on (the tab is read where it is now, as for any tab action).
        const b = agent.browser;
        if (!b || !b.actions.includes("act") || b.actKinds.length === 0) return refuse("captcha: only the browser operator solves captchas");
        const target = typeof params.targetId === "string" && params.targetId ? params.targetId : undefined;
        let live: string;
        try {
          live = await this.browserDeps().liveUrl(b.profile ?? "", target);
        } catch (e) {
          return refuse(`captcha: the guard could not confirm which page the tab is on (${(e as Error).message})`);
        }
        const v = judgeUrl(live, this.policy.browserDenyFile);
        return v.ok ? undefined : refuse(`captcha: the tab is on a page the browser may not be on: ${v.reason ?? "refused"}`);
      }
      case "camoufox": {
        // teeny-camoufox is the operator's second browser. It judges every page itself (it alone knows where its
        // tabs are) with this plugin's own code; the guard holds who may call it, and judges an open's URL first.
        const b = agent.browser;
        if (!b || !b.actions.includes("act") || b.actKinds.length === 0 || !b.keychain) return refuse("camoufox: only the browser operator has the second browser");
        if (params.action === "open") {
          const v = judgeUrl(params.url, this.policy.browserDenyFile);
          if (!v.ok) return refuse(`camoufox: ${v.reason ?? "refused"}`);
        }
        return undefined;
      }
      case "web_fetch":
      case "http_request": {
        const v = judgeAllowedFetch(params.url, this.policy.browserAllowFile);
        return v.ok ? undefined : refuse(`${tool}: ${v.reason}`);
      }
      case "sessions_spawn": {
        const id = params.agentId;
        if (typeof id !== "string" || !agent.subagents.includes(id)) {
          return refuse(`sessions_spawn: ${agent.id} may spawn only ${agent.subagents.join(", ") || "nobody"}`);
        }
        if (params.runtime !== undefined && params.runtime !== "subagent") return refuse("sessions_spawn: only subagent runs are allowed");
        for (const k of ["model", "cwd", "projectGitUrl", "projectId", "resumeSessionId", "cyberAccessProgram"]) {
          if (params[k] !== undefined) return refuse(`sessions_spawn: ${k} may not be set`);
        }
        if (params.sandbox === "inherit" || params.sandbox === undefined || params.sandbox === "require") return undefined;
        return refuse("sessions_spawn: sandbox may only inherit or require");
      }
      case "subagents":
        return agent.subagents.length > 0 ? undefined : refuse("this agent has no helpers");
      case "memory_recall":
      case "memory_list":
      case "memory_store":
      case "memory_forget": {
        const why = judgeMemory(tool, params);
        return why ? refuse(why) : undefined;
      }
      default:
        return refuse(`${event.toolName} is not a tool this guard knows how to judge`);
    }
  }
}
