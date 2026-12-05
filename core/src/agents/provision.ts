// Turns Teeny's agent definitions into what the Gateway needs: one workspace
// per agent whose AGENTS.md is that agent's system prompt, and the
// agents.entries block of the generated config.
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { AgentEntry } from "../gateway/config.js";
import { agentEntry, effectiveModels, loadAgentDefs, type AgentDef } from "./definitions.js";
import { loadNativeDefs } from "./native.js";

/** A tool-less, prompt-less agent for one-shot completions (inference_agent_chat_simple, the judge). */
export const SIMPLE_AGENT: AgentDef = {
  id: "simple",
  displayName: "One-shot completion",
  whenToUse: "A tool-less one-shot completion; not a chat delegate.",
  tools: [],
  prompt: "",
  sandboxFilesystemOnly: false,
  subagentAllowlist: [],
  browserViewOnly: false,
  omitMemoryContext: true,
};

export class AgentCatalog {
  private defs = new Map<string, AgentDef>();
  /** Playbooks that say `run = "native"` and could not become an agent, with why (their cron job then has no agent and fails). */
  nativeErrors: Record<string, string> = {};

  constructor(
    private readonly brainDir: string,
    private readonly openclawDir: string,
    /** The checkout: where hands/ is, so a native playbook's hands are checked. Without it no playbook runs natively. */
    private readonly root?: string,
  ) {
    this.reload();
  }

  reload(): void {
    const native = this.root ? loadNativeDefs(this.brainDir, this.root) : { defs: [], errors: {} };
    this.nativeErrors = native.errors;
    this.defs = new Map([SIMPLE_AGENT, ...loadAgentDefs(this.brainDir), ...native.defs].map((d) => [d.id, d]));
  }

  definitions(): AgentDef[] {
    return [...this.defs.values()];
  }

  ids(): string[] {
    return [...this.defs.keys()];
  }

  has(id: string): boolean {
    return this.defs.has(id);
  }

  workspace(id: string): string {
    return join(this.openclawDir, "workspaces", id);
  }

  /** Rewrites the agent's AGENTS.md when its prompt changed (prompts.py rebuilds them at reflection). */
  prepare(id: string): string {
    // Re-read the definition so a rebuilt prompt reaches the next turn without a restart.
    this.reload();
    const def = this.defs.get(id);
    if (!def) throw new Error(`unknown agent: ${id}`);
    const dir = this.workspace(id);
    mkdirSync(dir, { recursive: true, mode: 0o700 });
    const file = join(dir, "AGENTS.md");
    const text = def.prompt ? `${def.prompt}\n` : "";
    if (!existsSync(file) || readFileSync(file, "utf8") !== text) writeFileSync(file, text, { mode: 0o600 });
    return dir;
  }

  /** `memoryTools`: teeny-cortexdb and teeny-guardrails are both in the Gateway's config, so an agent's "memory" tool is real. */
  entries(memoryTools = false): Record<string, AgentEntry> {
    const out: Record<string, AgentEntry> = {};
    const models = effectiveModels([...this.defs.values()]);
    for (const def of this.defs.values()) out[def.id] = agentEntry(def, this.prepare(def.id), models.get(def.id), memoryTools);
    return out;
  }

  /** Every model an agent is pinned to (own or inherited), bare: the provider must serve each. */
  pinnedModels(): string[] {
    return [...new Set(effectiveModels([...this.defs.values()]).values())];
  }
}
