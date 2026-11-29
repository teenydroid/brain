// teeny-captcha: the `captcha` tool, for the browser operator only. OpenHuman's browser tried a
// checkbox or picture-grid captcha itself with Jev's image questions before a task stopped as
// needs_human (TinyComputer's solver, `[computer] captcha_solver`); OpenClaw's browser has no such
// step, so this plugin is that step. The operator calls it on the tab that shows the captcha; it
// runs the bounded loop (solve.ts) on the managed browser's own CDP endpoint and says how it went.
//
// The Jev key is a file the core writes (mode 0600) from its sealed credential store, read on each
// call and never returned, logged or put in an error. Every call is also judged by teeny-guardrails
// (only an agent with the operator's browser, and only on a page the deny list allows).
import { readFileSync } from "node:fs";
import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";
import { CdpSession, resolveTabRef, type TabLister } from "../../src/browser/cdp.js";
export { aliasTarget } from "../../src/browser/cdp.js";
import { DEFAULT_MODELS, Jev, type Post, type Provider } from "./jev.js";
import { CdpCaptchaPage } from "./page.js";
import { DEFAULT_ATTEMPTS, MAX_ATTEMPTS, solveCaptcha, type CaptchaPage, type Outcome } from "./solve.js";

export const PLUGIN_ID = "teeny-captcha";
export const TOOL_NAME = "captcha";
/** TinyComputer's MAX_SOLVED_WALLS: tries one tab gets before the next captcha goes to a person. */
export const MAX_TRIES_PER_TAB = 3;
/** Jev requests one try may make (a challenge round on Surplus is up to six). */
export const MAX_JEV_CALLS = 40;

export interface CaptchaConfig {
  agents: string[];
  cdpUrl: string;
  enabled: boolean;
  provider: Provider;
  model: string;
  keyFile?: string;
  maxAttempts: number;
  /** How to ask the Gateway's browser for its tab list, to read a tab alias (`t1`, a label) as its CDP id. */
  tabs?: TabLister;
}

export function parseConfig(raw: unknown): CaptchaConfig {
  const c = (raw ?? {}) as Record<string, unknown>;
  if (!Array.isArray(c.agents) || !c.agents.every((a) => typeof a === "string")) throw new Error(`${PLUGIN_ID}: agents must be a list of agent ids`);
  if (typeof c.cdpUrl !== "string" || !c.cdpUrl) throw new Error(`${PLUGIN_ID}: cdpUrl is required`);
  const provider = c.provider === "type_safe" ? "type_safe" : c.provider === "surplus" ? "surplus" : undefined;
  if (!provider) throw new Error(`${PLUGIN_ID}: provider must be surplus or type_safe`);
  const attempts = typeof c.maxAttempts === "number" && Number.isInteger(c.maxAttempts) ? Math.min(Math.max(c.maxAttempts, 1), MAX_ATTEMPTS) : DEFAULT_ATTEMPTS;
  return {
    agents: c.agents as string[],
    cdpUrl: c.cdpUrl,
    enabled: c.enabled === true,
    provider,
    model: typeof c.model === "string" && c.model.trim() ? c.model.trim() : DEFAULT_MODELS[provider],
    ...(typeof c.keyFile === "string" && c.keyFile ? { keyFile: c.keyFile } : {}),
    maxAttempts: attempts,
    ...(isTabs(c.tabs) ? { tabs: c.tabs } : {}),
  };
}

function isTabs(v: unknown): v is NonNullable<CaptchaConfig["tabs"]> {
  const t = v as Record<string, unknown> | undefined;
  return !!t && typeof t.cmd === "string" && Array.isArray(t.args) && t.args.every((a) => typeof a === "string") && typeof t.profile === "string";
}

/** What tests may replace: the HTTP Jev is asked over, and how a tab's page is opened. */
export const testing: {
  post: Post | undefined;
  openPage: ((cdpUrl: string, targetId: string | undefined) => Promise<{ page: CaptchaPage; url: string; close: () => void; tab: string }>) | undefined;
} = { post: undefined, openPage: undefined };

async function openCdpPage(cdpUrl: string, targetId: string | undefined): Promise<{ page: CaptchaPage; url: string; close: () => void; tab: string }> {
  const { session, target } = await CdpSession.forTab(cdpUrl, targetId);
  return { page: new CdpCaptchaPage(session), url: target.url, close: () => session.close(), tab: target.id };
}

function readKey(file: string | undefined): string | undefined {
  if (!file) return undefined;
  try {
    const key = readFileSync(file, "utf8").trim();
    return key && key !== "unset" ? key : undefined;
  } catch {
    return undefined;
  }
}

/** The words the operator reads back: what happened and what to do next. */
export function describe(o: Outcome): string {
  switch (o.outcome) {
    case "solved":
      return `solved: the captcha took the answer${o.attempts > 0 ? ` after ${o.attempts} picture challenge${o.attempts === 1 ? "" : "s"}` : ""}. Take a snapshot and carry on with the task.`;
    case "unsupported":
      return `unsupported: ${o.reason}. Only a person can go on: end the task as needs_human with the page's link in notes.`;
    case "unsolved":
      return `unsolved: ${o.reason}. Take a snapshot; if the captcha still stands, end the task as needs_human with the page's link in notes.`;
  }
}

export class CaptchaTool {
  /** Tries per tab, newest last; kept small. */
  private readonly tries = new Map<string, number>();

  constructor(private readonly config: CaptchaConfig) {}

  async run(params: Record<string, unknown>): Promise<{ ok: boolean; text: string }> {
    const c = this.config;
    if (!c.enabled) return { ok: false, text: "the captcha solver is off (TEENY_CAPTCHA_SOLVER=0): end the task as needs_human with the page's link in notes" };
    const key = readKey(c.keyFile);
    if (!key) return { ok: false, text: `the captcha solver has no ${c.provider === "surplus" ? "Surplus" : "TypeSafe"} key: end the task as needs_human with the page's link in notes` };
    const named = typeof params.targetId === "string" && params.targetId.trim() ? params.targetId.trim() : undefined;
    const targetId = testing.openPage ? named : await resolveTabRef(c.cdpUrl, named, c.tabs);
    let opened: Awaited<ReturnType<typeof openCdpPage>>;
    try {
      opened = await (testing.openPage ?? openCdpPage)(c.cdpUrl, targetId);
    } catch (e) {
      return { ok: false, text: `the captcha solver could not reach the tab: ${e instanceof Error ? e.message : String(e)}` };
    }
    try {
      if (!/^https:\/\//i.test(opened.url)) return { ok: false, text: "the tab is not on an https page" };
      const used = this.tries.get(opened.tab) ?? 0;
      if (used >= MAX_TRIES_PER_TAB) return { ok: false, text: `this tab has had its ${MAX_TRIES_PER_TAB} captcha tries: end the task as needs_human with the page's link in notes` };
      this.tries.delete(opened.tab);
      this.tries.set(opened.tab, used + 1);
      while (this.tries.size > 64) this.tries.delete(this.tries.keys().next().value as string);
      let calls = 0;
      const jev = new Jev({ provider: c.provider, model: c.model, key, ...(testing.post ? { post: testing.post } : {}), reserve: () => ++calls <= MAX_JEV_CALLS });
      const outcome = await solveCaptcha(opened.page, jev, c.maxAttempts);
      return { ok: outcome.outcome === "solved", text: describe(outcome) };
    } catch (e) {
      // Never the error's own text: it could carry a request, and a request carries the key in its header.
      return { ok: false, text: `the captcha solver failed (${e instanceof Error ? e.name : "error"}): end the task as needs_human with the page's link in notes` };
    } finally {
      opened.close();
    }
  }
}

export default definePluginEntry({
  id: PLUGIN_ID,
  name: "Teeny captcha solver",
  description: "Gets the browser operator past a checkbox or picture-grid captcha with Jev's image questions, a few tries, before a task stops for a person.",
  register(api) {
    let config: CaptchaConfig;
    try {
      config = parseConfig(api.pluginConfig);
    } catch (e) {
      api.logger.error(`${(e as Error).message}; no captcha tool this run`);
      return;
    }
    const tool = new CaptchaTool(config);
    api.registerTool(
      (ctx) => {
        const agentId = (ctx as { agentId?: string }).agentId;
        if (!agentId || !config.agents.includes(agentId)) return null;
        return [
          {
            name: TOOL_NAME,
            label: "Captcha",
            description:
              "Tries to get past a checkbox or picture-grid captcha (reCAPTCHA, hCaptcha, Cloudflare Turnstile) on an open browser tab, a few times, by itself. Call it on the tab that shows the captcha instead of clicking the captcha yourself. It answers solved, unsolved or unsupported.",
            parameters: {
              type: "object",
              additionalProperties: false,
              properties: { targetId: { type: "string", description: "The tab that shows the captcha (the browser's targetId); may be left out when only one tab is open." } },
            },
            async execute(_id: string, params: Record<string, unknown>) {
              const r = await tool.run(params ?? {});
              return { content: [{ type: "text" as const, text: r.text }], details: { ok: r.ok } };
            },
          },
        ] as never;
      },
      { names: [TOOL_NAME], optional: true },
    );
  },
});
