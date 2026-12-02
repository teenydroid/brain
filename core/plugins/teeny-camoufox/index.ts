// teeny-camoufox: the `camoufox` tool, a second browser for the browser operator only. OpenClaw's browser is
// Chromium, and some sites (Hugging Face's sign-up page, behind its CloudFront firewall) refuse it as a bot.
// Camoufox is a Firefox build that hides those tells; it cannot be OpenClaw's browser (it has no CDP), so this
// plugin runs it through driver.py and gives the operator a small set of actions on it.
//
// It keeps the fences OpenClaw's browser has under teeny-guardrails, with the same code (../teeny-guardrails):
// only public https pages off deploy/browser-deny.txt (judged before an open, read where the tab is now before
// every other action, and refused inside the browser for any page or frame a click or a redirect reaches), the
// {{keychain:<site>}} password typed only on that site's own pages and masked in everything the agent reads, and
// a picture of the page after each step, never of a page a password was typed into. A captcha goes through the
// same solver as `captcha` (../teeny-captcha) with the same few tries.
import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { readFileSync } from "node:fs";
import { judgeUrl, maskSecrets, pageKey, runKeychainFill, savePictureBytes } from "../teeny-guardrails/browser.js";
import { describe as describeCaptcha, MAX_JEV_CALLS, MAX_TRIES_PER_TAB } from "../teeny-captcha/index.js";
import { DEFAULT_MODELS, Jev, type Post, type Provider, type Shot } from "../teeny-captcha/jev.js";
import { fitClip } from "../teeny-captcha/page.js";
import { DEFAULT_ATTEMPTS, MAX_ATTEMPTS, parseScan, SCAN_SCRIPT, solveCaptcha, type CaptchaPage, type Scan } from "../teeny-captcha/solve.js";
import { DriverProcess, type Answer, type Transport } from "./transport.js";
import type { Rect } from "../../src/browser/cdp.js";

export const PLUGIN_ID = "teeny-camoufox";
export const TOOL_NAME = "camoufox";
export const ACTIONS = ["open", "snapshot", "click", "type", "select", "press", "scroll", "wait", "back", "screenshot", "tabs", "tab", "close", "captcha"] as const;
type Action = (typeof ACTIONS)[number];
/** Actions that read or change the page the tab is on now: the tab's page is judged before each. */
const ON_PAGE: readonly Action[] = ["snapshot", "click", "type", "select", "press", "scroll", "wait", "back", "screenshot", "captcha"];
/** Actions after which the page is pictured, as the operator's Chromium is (teeny-guardrails PICTURED_ACTIONS). */
const PICTURED: readonly Action[] = ["open", "click", "type", "select", "press", "back"];
const PLACEHOLDER = /\{\{keychain:([A-Za-z0-9.-]+)\}\}/g;
const PASSWORD_PAGES_KEPT = 64;
export const IDLE_MS = 10 * 60_000;

export interface CamoufoxCaptcha {
  enabled: boolean;
  provider: Provider;
  model: string;
  keyFile?: string;
  maxAttempts: number;
}

export interface CamoufoxConfig {
  agents: string[];
  python: string;
  profileDir: string;
  denyFile: string;
  headless: boolean;
  executablePath?: string;
  geoipDb?: string;
  proxyFile?: string;
  keychainFill?: string;
  picturesDir?: string;
  picturesKeep: number;
  captcha?: CamoufoxCaptcha;
}

const str = (v: unknown): string | undefined => (typeof v === "string" && v.trim() ? v.trim() : undefined);

export function parseConfig(raw: unknown): CamoufoxConfig {
  const c = (raw ?? {}) as Record<string, unknown>;
  if (!Array.isArray(c.agents) || !c.agents.every((a) => typeof a === "string")) throw new Error(`${PLUGIN_ID}: agents must be a list of agent ids`);
  for (const k of ["python", "profileDir", "denyFile"]) if (!str(c[k])) throw new Error(`${PLUGIN_ID}: ${k} is required`);
  const cap = c.captcha as Record<string, unknown> | undefined;
  let captcha: CamoufoxCaptcha | undefined;
  if (cap && typeof cap === "object") {
    const provider: Provider = cap.provider === "type_safe" ? "type_safe" : "surplus";
    const attempts = typeof cap.maxAttempts === "number" && Number.isInteger(cap.maxAttempts) ? Math.min(Math.max(cap.maxAttempts, 1), MAX_ATTEMPTS) : DEFAULT_ATTEMPTS;
    captcha = { enabled: cap.enabled === true, provider, model: str(cap.model) ?? DEFAULT_MODELS[provider], ...(str(cap.keyFile) ? { keyFile: str(cap.keyFile) as string } : {}), maxAttempts: attempts };
  }
  return {
    agents: c.agents as string[],
    python: str(c.python) as string,
    profileDir: str(c.profileDir) as string,
    denyFile: str(c.denyFile) as string,
    headless: c.headless !== false,
    ...(str(c.executablePath) ? { executablePath: str(c.executablePath) as string } : {}),
    ...(str(c.geoipDb) ? { geoipDb: str(c.geoipDb) as string } : {}),
    ...(str(c.proxyFile) ? { proxyFile: str(c.proxyFile) as string } : {}),
    ...(str(c.keychainFill) ? { keychainFill: str(c.keychainFill) as string } : {}),
    ...(str(c.picturesDir)?.startsWith("/") ? { picturesDir: str(c.picturesDir) as string } : {}),
    picturesKeep: typeof c.picturesKeep === "number" && c.picturesKeep > 0 ? Math.floor(c.picturesKeep) : 24,
    ...(captcha ? { captcha } : {}),
  };
}

export interface ToolDeps {
  transport: Transport;
  /** bin/keychain-fill <host> (teeny-guardrails runKeychainFill); tests replace it. */
  fill?: (program: string, host: string) => Promise<string>;
  /** Where pictures go (teeny-guardrails savePictureBytes); tests replace it. */
  savePicture?: (dir: string, pngBase64: string, keep: number) => string;
  /** The HTTP Jev is asked over; tests replace it. */
  post?: Post;
}

export type Content = { type: "text"; text: string } | { type: "image"; data: string; mimeType: string };
export interface Result {
  ok: boolean;
  content: Content[];
}

const text = (ok: boolean, t: string): Result => ({ ok, content: [{ type: "text", text: t }] });

/** The solver's eyes and hand on Camoufox, through the driver (the CDP twin is teeny-captcha's CdpCaptchaPage). */
export class DriverCaptchaPage implements CaptchaPage {
  private viewport: { width: number; height: number } | undefined;
  constructor(private readonly t: Transport) {}

  async scan(): Promise<Scan | undefined> {
    const a = await this.t.call("eval", { script: SCAN_SCRIPT });
    const s = a.ok ? parseScan(a.value) : undefined;
    if (s) this.viewport = s.viewport;
    return s;
  }

  async shoot(rect: Rect): Promise<Shot | undefined> {
    if (!this.viewport) return undefined;
    const clip = fitClip(rect, this.viewport);
    if (!clip) return undefined;
    const a = await this.t.call("screenshot", { clip: { x: clip.x, y: clip.y, width: clip.width, height: clip.height }, scale: clip.scale });
    if (!a.ok || typeof a.png !== "string") return undefined;
    return { rect: { x: clip.x, y: clip.y, width: clip.width, height: clip.height }, png: a.png };
  }

  async press(x: number, y: number): Promise<boolean> {
    if (!this.viewport || x < 0 || y < 0 || x > this.viewport.width || y > this.viewport.height) return false;
    return (await this.t.call("mouse", { x, y })).ok;
  }

  pause(ms: number): Promise<void> {
    return new Promise((r) => setTimeout(r, ms));
  }
}

function readKey(file: string | undefined): string | undefined {
  if (!file) return undefined;
  try {
    const k = readFileSync(file, "utf8").trim();
    return k && k !== "unset" ? k : undefined;
  } catch {
    return undefined;
  }
}

interface Element {
  ref: string;
  tag: string;
  name?: string;
  role?: string;
  type?: string;
  href?: string;
  value?: string;
  checked?: boolean;
  options?: string[];
  disabled?: boolean;
  frame?: number;
}

/** One line per element, the way the agent reads a page: `[e3] button "Sign up"`. */
export function formatSnapshot(a: Answer): string {
  const lines = [`tab ${String(a.tab ?? "t1")}: ${String(a.url ?? "")}`, `title: ${String(a.title ?? "")}`, "", "page text:", String(a.text ?? "") + (a.truncated ? "\n[…cut]" : ""), "", "elements (use the ref):"];
  for (const e of (Array.isArray(a.elements) ? a.elements : []) as Element[]) {
    const kind = e.role ?? (e.tag === "input" ? `input ${e.type ?? "text"}` : e.tag);
    const bits = [`[${e.ref}] ${kind}`, e.name ? JSON.stringify(e.name) : ""];
    if (e.value !== undefined) bits.push(`value=${JSON.stringify(e.value)}`);
    if (e.checked !== undefined) bits.push(e.checked ? "checked" : "unchecked");
    if (e.options) bits.push(`options=${JSON.stringify(e.options)}`);
    if (e.href) bits.push(`→ ${e.href}`);
    if (e.disabled) bits.push("disabled");
    if (e.frame) bits.push(`(frame ${e.frame})`);
    lines.push(bits.filter(Boolean).join(" "));
  }
  return lines.join("\n");
}

export class CamoufoxTool {
  readonly secrets = new Set<string>();
  readonly passwordPages = new Set<string>();
  private readonly tries = new Map<string, number>();

  constructor(
    private readonly config: CamoufoxConfig,
    private readonly deps: ToolDeps,
  ) {}

  private mask(r: Result): Result {
    return { ok: r.ok, content: r.content.map((c) => (c.type === "text" ? { type: "text", text: maskSecrets(c.text, this.secrets) } : c)) };
  }

  async run(params: Record<string, unknown>): Promise<Result> {
    try {
      return this.mask(await this.act(params));
    } catch (e) {
      return this.mask(text(false, `the browser call failed: ${e instanceof Error ? e.message : String(e)}`));
    }
  }

  private async live(): Promise<{ url: string } | { block: string }> {
    const a = await this.deps.transport.call("url");
    if (!a.ok) return { block: `the browser did not answer (${a.error ?? "no reason"})` };
    const url = String(a.url ?? "");
    if (url === "about:blank" || url === "") return { url: "about:blank" };
    const v = judgeUrl(url, this.config.denyFile);
    return v.ok ? { url } : { block: `the tab is on a page the browser may not be on: ${v.reason ?? "refused"}; close the tab` };
  }

  private async picture(): Promise<void> {
    const dir = this.config.picturesDir;
    if (!dir) return;
    const a = await this.deps.transport.call("screenshot", {}, 30_000);
    if (!a.ok || typeof a.png !== "string" || typeof a.url !== "string") return;
    if (this.passwordPages.has(pageKey(a.url)) || !judgeUrl(a.url, this.config.denyFile).ok) return;
    (this.deps.savePicture ?? savePictureBytes)(dir, a.png, this.config.picturesKeep);
  }

  private where(a: Answer, did: string): Result {
    if (!a.ok) return text(false, `${did} failed: ${a.error ?? "no reason"}. Take a snapshot to see where the tab is.`);
    const status = typeof a.status === "number" ? ` (HTTP ${a.status})` : "";
    const err = typeof a.error === "string" ? ` ${a.error}.` : "";
    return text(true, `${did}: the tab is on ${String(a.url ?? "")}${status} — ${JSON.stringify(String(a.title ?? ""))}.${err} Take a snapshot to read it.`);
  }

  private async act(params: Record<string, unknown>): Promise<Result> {
    const action = params.action as Action;
    if (!ACTIONS.includes(action)) return text(false, `camoufox has no action ${String(params.action)}; use one of ${ACTIONS.join(", ")}`);
    const t = this.deps.transport;
    let liveUrl = "about:blank";
    if (ON_PAGE.includes(action)) {
      const l = await this.live();
      if ("block" in l) return text(false, l.block);
      liveUrl = l.url;
    }
    const ref = str(params.ref);
    let answer: Answer;
    switch (action) {
      case "open": {
        const v = judgeUrl(params.url, this.config.denyFile);
        if (!v.ok) return text(false, v.reason ?? "refused");
        answer = await t.call("open", { url: params.url });
        break;
      }
      case "snapshot": {
        const a = await t.call("snapshot");
        return a.ok ? text(true, formatSnapshot(a)) : text(false, `snapshot failed: ${a.error ?? "no reason"}`);
      }
      case "click":
        if (!ref) return text(false, "click needs ref (from the last snapshot)");
        answer = await t.call("click", { ref });
        break;
      case "type": {
        if (!ref || typeof params.text !== "string") return text(false, "type needs ref and text");
        let typed = params.text;
        let keychainSite: string | undefined;
        const sites = [...typed.matchAll(PLACEHOLDER)].map((m) => (m[1] as string).toLowerCase());
        if (sites.length > 0) {
          if (!this.config.keychainFill) return text(false, "this browser has no keychain");
          if (new Set(sites).size !== 1) return text(false, "one keychain site per call");
          const site = sites[0] as string;
          keychainSite = site;
          let host: string;
          try {
            const u = new URL(liveUrl);
            if (u.protocol !== "https:") throw new Error("not https");
            host = u.hostname.toLowerCase();
          } catch {
            return text(false, "the keychain placeholder is typed only on a site's own https page");
          }
          if (host !== site && !host.endsWith(`.${site}`)) return text(false, `the keychain placeholder for ${site} is typed only on ${site}'s own pages (this tab is on ${host})`);
          let secret = "";
          try {
            secret = await (this.deps.fill ?? runKeychainFill)(this.config.keychainFill, host);
          } catch {
            secret = "";
          }
          if (!secret) return text(false, "the keychain gave no password for this site");
          this.secrets.add(secret);
          this.passwordPages.delete(pageKey(liveUrl));
          this.passwordPages.add(pageKey(liveUrl));
          while (this.passwordPages.size > PASSWORD_PAGES_KEPT) this.passwordPages.delete(this.passwordPages.values().next().value as string);
          typed = typed.replace(PLACEHOLDER, () => secret);
        }
        answer = await t.call("type", { ref, text: typed, submit: params.submit === true, ...(keychainSite ? { keychain_site: keychainSite } : {}) });
        break;
      }
      case "select":
        if (!ref || typeof params.value !== "string") return text(false, "select needs ref and value (an option's text)");
        answer = await t.call("select", { ref, value: params.value });
        break;
      case "press":
        if (typeof params.key !== "string" || !params.key) return text(false, "press needs key (Enter, Tab, Escape, ArrowDown…)");
        answer = await t.call("press", { key: params.key });
        break;
      case "scroll":
        answer = await t.call("scroll", { dy: typeof params.dy === "number" ? params.dy : 600 });
        break;
      case "wait":
        answer = await t.call("wait", { ms: typeof params.ms === "number" ? params.ms : 1500 });
        break;
      case "back":
        answer = await t.call("back");
        break;
      case "screenshot": {
        // The pixels of a page a password was typed into may show it; mask() cannot reach an image.
        if (this.passwordPages.has(pageKey(liveUrl))) return text(false, "screenshots are disabled on a page a password was typed into");
        const a = await t.call("screenshot", {}, 30_000);
        if (!a.ok || typeof a.png !== "string") return text(false, `screenshot failed: ${a.error ?? "no reason"}`);
        return { ok: true, content: [{ type: "text", text: `tab on ${String(a.url ?? "")}` }, { type: "image", data: a.png, mimeType: "image/png" }] };
      }
      case "tabs": {
        const a = await t.call("tabs");
        if (!a.ok) return text(false, `tabs failed: ${a.error ?? "no reason"}`);
        const tabs = (Array.isArray(a.tabs) ? a.tabs : []) as { tab: string; url: string; active: boolean }[];
        return text(true, tabs.length ? tabs.map((x) => `${x.tab}${x.active ? " (active)" : ""}: ${x.url}`).join("\n") : "no tab is open");
      }
      case "tab": {
        if (typeof params.tab !== "string") return text(false, "tab needs tab (t1, t2… from tabs)");
        answer = await t.call("tab", { tab: params.tab });
        if (answer.ok) {
          const v = judgeUrl(String(answer.url ?? ""), this.config.denyFile);
          if (!v.ok && answer.url !== "about:blank") return text(false, `that tab is on a page the browser may not be on: ${v.reason ?? "refused"}; close it`);
        }
        return this.where(answer, "switched tab");
      }
      case "close":
        answer = await t.call("close", typeof params.tab === "string" ? { tab: params.tab } : {});
        return this.where(answer, "closed the tab");
      case "captcha":
        return this.captcha(liveUrl);
    }
    if (PICTURED.includes(action) && answer.ok) await this.picture().catch(() => undefined);
    return this.where(answer, action === "open" ? "opened" : `${action} done`);
  }

  private async captcha(liveUrl: string): Promise<Result> {
    const c = this.config.captcha;
    const stop = "end the task as needs_human with the page's link in notes";
    if (!c || !c.enabled) return text(false, `the captcha solver is off: ${stop}`);
    const key = readKey(c.keyFile);
    if (!key) return text(false, `the captcha solver has no ${c.provider === "surplus" ? "Surplus" : "TypeSafe"} key: ${stop}`);
    if (!/^https:\/\//i.test(liveUrl)) return text(false, "the tab is not on an https page");
    const page = pageKey(liveUrl);
    const used = this.tries.get(page) ?? 0;
    if (used >= MAX_TRIES_PER_TAB) return text(false, `this page has had its ${MAX_TRIES_PER_TAB} captcha tries: ${stop}`);
    this.tries.delete(page);
    this.tries.set(page, used + 1);
    while (this.tries.size > 64) this.tries.delete(this.tries.keys().next().value as string);
    let calls = 0;
    try {
      const jev = new Jev({ provider: c.provider, model: c.model, key, ...(this.deps.post ? { post: this.deps.post } : {}), reserve: () => ++calls <= MAX_JEV_CALLS });
      const outcome = await solveCaptcha(new DriverCaptchaPage(this.deps.transport), jev, c.maxAttempts);
      return text(outcome.outcome === "solved", describeCaptcha(outcome));
    } catch (e) {
      // Never the error's own text: it could carry the request, and the request carries the key.
      return text(false, `the captcha solver failed (${e instanceof Error ? e.name : "error"}): ${stop}`);
    }
  }
}

export const DRIVER_SCRIPT = join(dirname(fileURLToPath(import.meta.url)), "driver.py");

export function driverConfig(c: CamoufoxConfig): Record<string, unknown> {
  return { profile_dir: c.profileDir, deny_file: c.denyFile, headless: c.headless, ...(c.executablePath ? { executable_path: c.executablePath } : {}), ...(c.geoipDb ? { geoip_db: c.geoipDb } : {}), ...(c.proxyFile ? { proxy_file: c.proxyFile } : {}) };
}

export const PARAMETERS = {
  type: "object",
  additionalProperties: false,
  required: ["action"],
  properties: {
    action: { type: "string", enum: [...ACTIONS], description: "What to do. open a url; snapshot to read the page and get element refs; click/type/select on a ref; press a key; scroll; wait; back; screenshot; tabs/tab/close; captcha on a captcha the snapshot shows." },
    url: { type: "string", description: "open: a public https page." },
    ref: { type: "string", description: "click, type, select: an element ref from the last snapshot (e12)." },
    text: { type: "string", description: "type: the text; a password only as {{keychain:<site>}}." },
    submit: { type: "boolean", description: "type: press Enter after typing." },
    value: { type: "string", description: "select: the option's text." },
    key: { type: "string", description: "press: a key name (Enter, Tab, Escape, ArrowDown)." },
    dy: { type: "number", description: "scroll: pixels down (negative scrolls up); default 600." },
    ms: { type: "number", description: "wait: milliseconds, at most 15000." },
    tab: { type: "string", description: "tab, close: a tab from tabs (t1, t2)." },
  },
} as const;

export default definePluginEntry({
  id: PLUGIN_ID,
  name: "Teeny Camoufox browser",
  description: "A hardened Firefox (Camoufox) for the browser operator, for sites that refuse OpenClaw's Chromium as a bot; the same fences as the operator's browser.",
  register(api) {
    let config: CamoufoxConfig;
    try {
      config = parseConfig(api.pluginConfig);
    } catch (e) {
      api.logger.error(`${(e as Error).message}; no camoufox tool this run`);
      return;
    }
    const transport = new DriverProcess({ python: config.python, script: DRIVER_SCRIPT, config: driverConfig(config), idleMs: IDLE_MS, log: (m) => api.logger.warn(m) });
    const tool = new CamoufoxTool(config, { transport });
    api.registerTool(
      (ctx) => {
        const agentId = (ctx as { agentId?: string }).agentId;
        if (!agentId || !config.agents.includes(agentId)) return null;
        return [
          {
            name: TOOL_NAME,
            label: "Camoufox",
            description:
              "A second browser (Camoufox, a hardened Firefox) for a site that refuses the normal browser as a bot: a 403 'Request blocked', an endless 'checking your browser', or a bot wall. It has its own tabs and its own sign-ins. Open a page, take a snapshot to read it and get element refs, then click, type and select by ref.",
            parameters: PARAMETERS,
            async execute(_id: string, params: Record<string, unknown>) {
              const r = await tool.run(params ?? {});
              return { content: r.content, details: { ok: r.ok } };
            },
          },
        ] as never;
      },
      { names: [TOOL_NAME], optional: true },
    );
  },
});
