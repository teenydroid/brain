import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import plugin, { aliasTarget, CaptchaTool, MAX_TRIES_PER_TAB, parseConfig, testing, type CaptchaConfig } from "../../plugins/teeny-captcha/index.js";
import { grid, Jev, pick, refinementRegion, type Post } from "../../plugins/teeny-captcha/jev.js";
import { fitClip, MAX_SIDE, MIN_SIDE } from "../../plugins/teeny-captcha/page.js";
import { solveCaptcha, type CaptchaPage, type Scan, type Widget } from "../../plugins/teeny-captcha/solve.js";
import { pickTarget } from "../../src/browser/cdp.js";
import { buildCaptchaPluginConfig, captchaProvider } from "../../src/browser/captcha.js";
import { loadAgentDefs } from "../../src/agents/definitions.js";
import { REPO } from "../helpers.js";

const KEY = "jev-secret-key-do-not-leak";
const VIEW = { width: 1280, height: 800 };
const box: Widget = { vendor: "recaptcha", role: "checkbox", visible: true, answered: false, rect: { x: 100, y: 100, width: 300, height: 80 } };
const challenge: Widget = { vendor: "recaptcha", role: "challenge", visible: true, answered: false, rect: { x: 100, y: 100, width: 400, height: 580 } };

/** A page that shows `scans` in turn (the last one stays) and records each press. */
function scripted(scans: Scan[]): CaptchaPage & { presses: [number, number][] } {
  let i = 0;
  const presses: [number, number][] = [];
  return {
    presses,
    scan: async () => scans[Math.min(i++, scans.length - 1)],
    shoot: async (rect) => ({ rect, png: "cG5n" }),
    press: async (x, y) => {
      presses.push([x, y]);
      return true;
    },
    pause: async () => undefined,
  };
}
const scan = (widgets: Widget[], solved = false): Scan => ({ widgets, solved, viewport: VIEW });

/** Jev that answers every question it is asked, and records each request. */
function fakeJev(answer: (id: string, q: { type: string }) => unknown): Post & { bodies: Record<string, unknown>[]; headers: Record<string, string>[] } {
  const bodies: Record<string, unknown>[] = [];
  const headers: Record<string, string>[] = [];
  const post = (async (_url: string, init: { headers: Record<string, string>; body: string }) => {
    const body = JSON.parse(init.body) as { questions: Record<string, { type: string }> };
    bodies.push(body);
    headers.push(init.headers);
    const answers = Object.fromEntries(Object.entries(body.questions).map(([id, q]) => [id, answer(id, q)]));
    return { ok: true, status: 200, json: async () => ({ answers }) };
  }) as unknown as Post & { bodies: typeof bodies; headers: typeof headers };
  post.bodies = bodies;
  post.headers = headers;
  return post;
}
const centreBox = { type: "box", box: { left: 0.4, right: 0.6, top: 0.4, bottom: 0.6 }, confidence: 0.9 };

describe("the captcha solver loop", () => {
  it("ticks a checkbox where Jev puts it, and stops as soon as the page holds a token", async () => {
    const page = scripted([scan([box]), scan([], true)]);
    const post = fakeJev(() => centreBox);
    const out = await solveCaptcha(page, new Jev({ provider: "type_safe", model: "jev-preview", key: KEY, post }));
    expect(out).toEqual({ outcome: "solved", attempts: 0 });
    expect(page.presses).toEqual([[250, 140]]);
    expect(post.headers[0]?.authorization).toBe(`Bearer ${KEY}`);
    expect(post.headers[0]?.["TypeSafe-Danger-Zone-Images"] ?? post.headers[0]?.["typesafe-danger-zone-images"]).toBe("true");
  });

  it("presses the tiles Jev says match, then verify, and gives up after its attempts", async () => {
    const page = scripted([scan([challenge])]);
    const post = fakeJev((id, q) => {
      if (id === "layout") return { type: "choice", choice: "grid_3x3" };
      if (q.type === "box") return { type: "box", box: id === "grid" ? { left: 0, right: 1, top: 0.1, bottom: 0.85 } : { left: 0.7, right: 0.95, top: 0.9, bottom: 0.98 }, confidence: 0.9 };
      return { type: "noul", noul: id === "tile_1" || id === "tile_5" ? 0.9 : 0.1 };
    });
    const out = await solveCaptcha(page, new Jev({ provider: "type_safe", model: "m", key: KEY, post }), 2);
    expect(out.outcome).toBe("unsolved");
    // two rounds of: tile 1, tile 5, verify
    expect(page.presses).toHaveLength(6);
    expect(post.bodies).toHaveLength(4);
  });

  it("calls a slider or an audio challenge unsupported at once", async () => {
    const page = scripted([scan([challenge])]);
    const post = fakeJev((id, q) => (id === "layout" ? { type: "choice", choice: "other" } : q.type === "box" ? centreBox : { type: "noul", noul: 0 }));
    const out = await solveCaptcha(page, new Jev({ provider: "type_safe", model: "m", key: KEY, post }));
    expect(out.outcome).toBe("unsupported");
    expect(page.presses).toHaveLength(0);
  });

  it("on Surplus finds a box by asking about grid cells, since Surplus has no box questions", async () => {
    const page = scripted([scan([box]), scan([], true)]);
    // the checkbox sits in the top-left cell of the 4x4 grid on both rounds
    const post = fakeJev((id) => ({ type: "noul", noul: id === "tile_1" ? 0.95 : 0.05 }));
    const out = await solveCaptcha(page, new Jev({ provider: "surplus", model: "jev-1.14", key: KEY, post }));
    expect(out.outcome).toBe("solved");
    for (const b of post.bodies) for (const q of Object.values(b.questions as Record<string, { type: string }>)) expect(q.type).toBe("noul");
    const [x, y] = page.presses[0] as [number, number];
    expect(x).toBeLessThan(box.rect.x + box.rect.width / 4);
    expect(y).toBeLessThan(box.rect.y + box.rect.height / 4);
  });
});

describe("the solver's geometry", () => {
  it("photographs any part of the viewport within Jev's 280 to 1568 pixel sides", () => {
    for (const rect of [{ x: 10, y: 10, width: 20, height: 20 }, { x: 0, y: 0, width: 1280, height: 800 }, { x: 100, y: 300, width: 900, height: 30 }, { x: 1200, y: 700, width: 300, height: 300 }]) {
      const c = fitClip(rect, VIEW);
      expect(c).toBeDefined();
      const w = (c?.width ?? 0) * (c?.scale ?? 0);
      const h = (c?.height ?? 0) * (c?.scale ?? 0);
      expect(Math.min(w, h)).toBeGreaterThanOrEqual(MIN_SIDE);
      expect(Math.max(w, h)).toBeLessThanOrEqual(MAX_SIDE);
      expect((c?.x ?? -1) >= 0 && (c?.x ?? 0) + (c?.width ?? 0) <= VIEW.width).toBe(true);
    }
    expect(fitClip({ x: 2000, y: 0, width: 10, height: 10 }, VIEW)).toBeUndefined();
  });

  it("grows the best cell by its positive neighbours, and refines only a region worth refining", () => {
    const cells = grid({ x: 0, y: 0, width: 400, height: 400 }, 4);
    const p = pick(cells, [0.9, 0.8, 0, 0, 0, 0.1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0.7], 4);
    expect(p).toEqual({ rect: { x: 0, y: 0, width: 200, height: 100 }, confidence: 0.9, found: true });
    expect(pick(cells, new Array(16).fill(0.2), 4).found).toBe(false);
    expect(refinementRegion(p.rect, { x: 0, y: 0, width: 400, height: 400 }, 4)).toEqual({ x: 0, y: 0, width: 200, height: 100 });
    expect(refinementRegion({ x: 0, y: 0, width: 400, height: 400 }, { x: 0, y: 0, width: 400, height: 400 }, 4)).toBeUndefined();
    expect(refinementRegion({ x: 0, y: 0, width: 20, height: 20 }, { x: 0, y: 0, width: 400, height: 400 }, 4)).toBeUndefined();
  });

  it("reads OpenClaw's tab alias as the tab's CDP id", () => {
    const doc = { tabs: [{ targetId: "AAAA1111", tabId: "t1", url: "https://a/" }, { targetId: "BBBB2222", tabId: "t2", label: "signup", url: "https://b/" }] };
    expect(aliasTarget(doc, "t2")).toBe("BBBB2222");
    expect(aliasTarget(doc, "signup")).toBe("BBBB2222");
    expect(aliasTarget(doc, "t9")).toBeUndefined();
  });

  it("takes the named tab, or the only one", () => {
    const tabs = [{ id: "ABCDEF123456", type: "page", url: "https://a/", webSocketDebuggerUrl: "ws://127.0.0.1:1/a" }, { id: "999999ZZZZZZ", type: "page", url: "https://b/", webSocketDebuggerUrl: "ws://127.0.0.1:1/b" }];
    expect(pickTarget(tabs, "ABCDEF").url).toBe("https://a/");
    expect(() => pickTarget(tabs, undefined)).toThrow();
    expect(pickTarget([tabs[1] as (typeof tabs)[number]], undefined).url).toBe("https://b/");
  });
});

describe("the captcha tool", () => {
  let dir: string;
  beforeEach(() => {
    dir = mkdtempSync(join(tmpdir(), "captcha-"));
  });
  afterEach(() => {
    testing.post = undefined;
    testing.openPage = undefined;
    rmSync(dir, { recursive: true, force: true });
  });
  const config = (over: Partial<CaptchaConfig> = {}): CaptchaConfig => {
    const keyFile = join(dir, "captcha.key");
    writeFileSync(keyFile, `${KEY}\n`);
    return { agents: ["operator"], cdpUrl: "http://127.0.0.1:18800", enabled: true, provider: "type_safe", model: "jev-preview", keyFile, maxAttempts: 3, ...over };
  };
  const tab = (page: CaptchaPage, url = "https://huggingface.co/join") => async () => ({ page, url, close: () => undefined, tab: "T1" });

  it("solves, and never says the key", async () => {
    testing.post = fakeJev(() => centreBox);
    testing.openPage = tab(scripted([scan([box]), scan([], true)]));
    const r = await new CaptchaTool(config()).run({});
    expect(r.ok).toBe(true);
    expect(r.text).toMatch(/^solved/);
    expect(r.text).not.toContain(KEY);
  });

  it("a failing Jev comes back as words without the request in them", async () => {
    testing.post = (async () => {
      throw new Error(`fetch failed with Bearer ${KEY}`);
    }) as Post;
    testing.openPage = tab(scripted([scan([box])]));
    const r = await new CaptchaTool(config()).run({});
    expect(r.ok).toBe(false);
    expect(r.text).not.toContain(KEY);
    expect(r.text).toMatch(/needs_human/);
  });

  it("gives one tab three tries, then sends it to a person", async () => {
    testing.post = fakeJev(() => ({ ...centreBox, confidence: 0.1 }));
    testing.openPage = tab(scripted([scan([box])]));
    const tool = new CaptchaTool(config());
    for (let i = 0; i < MAX_TRIES_PER_TAB; i++) expect((await tool.run({})).text).toMatch(/^unsolved/);
    expect((await tool.run({})).text).toMatch(/3 captcha tries.*needs_human/);
  });

  it("does nothing when it is off, has no key, or the tab is not https", async () => {
    testing.openPage = tab(scripted([scan([box])]));
    expect((await new CaptchaTool(config({ enabled: false })).run({})).text).toMatch(/solver is off/);
    const c = config();
    writeFileSync(c.keyFile as string, "unset\n");
    expect((await new CaptchaTool(c).run({})).text).toMatch(/no TypeSafe key/);
    testing.openPage = tab(scripted([scan([box])]), "http://example.org/");
    expect((await new CaptchaTool(config()).run({})).text).toMatch(/not on an https page/);
  });

  it("registers the tool for the listed agents only", () => {
    let factory: ((ctx: unknown) => unknown) | undefined;
    const api = { pluginConfig: config(), logger: { error: () => undefined }, registerTool: (f: (ctx: unknown) => unknown) => (factory = f) };
    (plugin as unknown as { register: (a: unknown) => void }).register(api);
    expect(factory?.({ agentId: "operator" })).toHaveLength(1);
    expect(factory?.({ agentId: "mind" })).toBeNull();
    expect(() => parseConfig({ agents: [], cdpUrl: "x", provider: "openai" })).toThrow(/provider/);
  });
});

describe("the core's captcha config", () => {
  let dir: string;
  beforeEach(() => {
    dir = mkdtempSync(join(tmpdir(), "captcha-cfg-"));
  });
  afterEach(() => rmSync(dir, { recursive: true, force: true }));
  const defs = loadAgentDefs(join(REPO, "brain"));

  it("only the browser operator holds the captcha tool", () => {
    expect(defs.filter((d) => d.tools.includes("captcha")).map((d) => d.id)).toEqual(["operator"]);
  });

  it("writes the key to a 0600 file, never into the config, and picks the provider whose key is stored", () => {
    const creds: Record<string, string> = { "provider:typesafe": KEY };
    const cfg = buildCaptchaPluginConfig({ defs, env: {}, openclawDir: dir, credential: (p) => creds[p] });
    expect(cfg).toMatchObject({ agents: ["operator"], cdpUrl: "http://127.0.0.1:18800", enabled: true, provider: "type_safe", model: "jev-preview", maxAttempts: 3 });
    expect(JSON.stringify(cfg)).not.toContain(KEY);
    expect(readFileSync(cfg.keyFile as string, "utf8").trim()).toBe(KEY);
    expect(statSync(cfg.keyFile as string).mode & 0o777).toBe(0o600);
    const off = buildCaptchaPluginConfig({ defs, env: { TEENY_CAPTCHA_SOLVER: "0", TEENY_CAPTCHA_ATTEMPTS: "99" }, openclawDir: dir, credential: () => undefined });
    expect(off).toMatchObject({ enabled: false, provider: "surplus", model: "jev-1.14", maxAttempts: 10 });
    expect(readFileSync(off.keyFile as string, "utf8").trim()).toBe("unset");
    expect(captchaProvider({ TEENY_CAPTCHA_PROVIDER: "TypeSafe" }, () => false)).toBe("type_safe");
  });

  it("a credential that will not open counts as no key", () => {
    const cfg = buildCaptchaPluginConfig({ defs, env: {}, openclawDir: dir, credential: () => { throw new Error("no master key"); } });
    expect(readFileSync(cfg.keyFile as string, "utf8").trim()).toBe("unset");
  });
});
