import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { CamoufoxTool, DRIVER_SCRIPT, formatSnapshot, parseConfig, type CamoufoxConfig } from "../../plugins/teeny-camoufox/index.js";
import { DriverProcess, type Answer, type Transport } from "../../plugins/teeny-camoufox/transport.js";
import { MAX_TRIES_PER_TAB } from "../../plugins/teeny-captcha/index.js";
import { buildCamoufoxPluginConfig } from "../../src/browser/camoufox.js";
import { loadAgentDefs } from "../../src/agents/definitions.js";
import { REPO } from "../helpers.js";

const SECRET = "hunter2-camoufox-password";

/** A browser that answers from `pages` and records every call. */
class FakeTransport implements Transport {
  url = "about:blank";
  calls: { op: string; args: Record<string, unknown> }[] = [];
  answers: Record<string, (args: Record<string, unknown>) => Answer> = {};
  async call(op: string, args: Record<string, unknown> = {}): Promise<Answer> {
    this.calls.push({ op, args });
    const custom = this.answers[op];
    if (custom) return custom(args);
    if (op === "open") this.url = String(args.url);
    if (op === "screenshot") return { ok: true, url: this.url, png: "cG5n" };
    return { ok: true, url: this.url, title: "A page" };
  }
  async stop(): Promise<void> {}
  ops(): string[] {
    return this.calls.map((c) => c.op);
  }
}

describe("the camoufox tool", () => {
  let dir: string;
  let deny: string;
  let config: CamoufoxConfig;
  let saved: string[];
  let filled: string[];
  let t: FakeTransport;
  let tool: CamoufoxTool;

  beforeEach(() => {
    dir = mkdtempSync(join(tmpdir(), "camoufox-"));
    deny = join(dir, "deny.txt");
    writeFileSync(deny, "x.com\ntwitter.com\n");
    config = parseConfig({ agents: ["operator"], python: "/opt/camoufox/bin/python", profileDir: join(dir, "p"), denyFile: deny, headless: true, keychainFill: "/bin/keychain-fill", picturesDir: join(dir, "shots"), picturesKeep: 24, captcha: { enabled: true, provider: "surplus", model: "jev-1.14", keyFile: join(dir, "key"), maxAttempts: 3 } });
    saved = [];
    filled = [];
    t = new FakeTransport();
    tool = new CamoufoxTool(config, {
      transport: t,
      fill: async (_p, host) => {
        filled.push(host);
        return SECRET;
      },
      savePicture: (_d, png) => {
        saved.push(png);
        return "x";
      },
    });
  });
  afterEach(() => rmSync(dir, { recursive: true, force: true }));

  const textOf = (r: { content: { type: string; text?: string }[] }): string => r.content.map((c) => c.text ?? "").join("\n");

  it("reads its config, and refuses one without its paths", () => {
    expect(config).toMatchObject({ headless: true, picturesKeep: 24, captcha: { provider: "surplus", maxAttempts: 3 } });
    expect(() => parseConfig({ agents: ["operator"] })).toThrow(/python is required/);
    expect(parseConfig({ agents: [], python: "p", profileDir: "d", denyFile: "f", picturesDir: "relative" })).not.toHaveProperty("picturesDir");
  });

  it("opens a public https page and keeps a picture of it", async () => {
    const r = await tool.run({ action: "open", url: "https://huggingface.co/join" });
    expect(r.ok).toBe(true);
    expect(textOf(r)).toMatch(/huggingface\.co\/join/);
    expect(t.ops()).toEqual(["open", "screenshot"]);
    expect(saved).toHaveLength(1);
  });

  it("never asks the browser to open a denied, plain-http or private page", async () => {
    for (const url of ["https://x.com/home", "http://example.org/", "https://127.0.0.1/", "file:///etc/passwd"]) {
      const r = await tool.run({ action: "open", url });
      expect(r.ok, url).toBe(false);
    }
    expect(t.calls).toHaveLength(0);
  });

  it("does nothing on a tab a click or a redirect took to a denied page", async () => {
    t.url = "https://x.com/i/flow/login";
    for (const action of ["snapshot", "click", "type", "screenshot", "captcha"]) {
      const r = await tool.run({ action, ref: "e1", text: "hi" });
      expect(textOf(r), action).toMatch(/may not be on/);
    }
    expect(t.ops().every((op) => op === "url")).toBe(true);
  });

  it("types the keychain password only on its own site, masks it, and keeps no picture of that page", async () => {
    t.url = "https://huggingface.co/join";
    t.answers.snapshot = () => ({ ok: true, url: t.url, title: "Join", tab: "t1", text: `you typed ${SECRET}`, elements: [{ ref: "e1", tag: "input", type: "password", name: "Password" }] });
    const r = await tool.run({ action: "type", ref: "e1", text: "{{keychain:huggingface.co}}" });
    expect(r.ok).toBe(true);
    expect(filled).toEqual(["huggingface.co"]);
    expect(t.calls.find((c) => c.op === "type")?.args.text).toBe(SECRET);
    expect(saved).toHaveLength(0); // a page a password was typed into is never pictured
    const snap = textOf(await tool.run({ action: "snapshot" }));
    expect(snap).not.toContain(SECRET);
    expect(snap).toContain("[keychain]");
    expect(snap).toContain('[e1] input password "Password"');
  });

  it("tells the driver which site the password belongs to, so it can check the frame it types into", async () => {
    t.url = "https://huggingface.co/join";
    await tool.run({ action: "type", ref: "e1", text: "{{keychain:huggingface.co}}" });
    expect(t.calls.find((c) => c.op === "type")?.args.keychain_site).toBe("huggingface.co");
    await tool.run({ action: "type", ref: "e2", text: "plain" });
    expect(t.calls.filter((c) => c.op === "type")[1]?.args).not.toHaveProperty("keychain_site");
  });

  it("takes no explicit screenshot of a page a password was typed into, and still takes one elsewhere", async () => {
    t.url = "https://huggingface.co/join";
    expect((await tool.run({ action: "screenshot" })).ok).toBe(true);
    await tool.run({ action: "type", ref: "e1", text: "{{keychain:huggingface.co}}" });
    const r = await tool.run({ action: "screenshot" });
    expect(r.ok).toBe(false);
    expect(r.content.some((c) => c.type === "image")).toBe(false);
    expect(textOf(r)).toMatch(/disabled on a page a password was typed into/);
    t.url = "https://huggingface.co/other";
    expect((await tool.run({ action: "screenshot" })).ok).toBe(true);
  });

  it("refuses the keychain placeholder on another site's page, before asking the keychain", async () => {
    t.url = "https://evil.example/login";
    const r = await tool.run({ action: "type", ref: "e1", text: "{{keychain:huggingface.co}}" });
    expect(textOf(r)).toMatch(/only on huggingface\.co's own pages/);
    expect(filled).toEqual([]);
    expect(t.ops()).not.toContain("type");
  });

  it("formats a snapshot one element a line", () => {
    const out = formatSnapshot({ ok: true, url: "https://a.example/", title: "A", tab: "t2", text: "hello", truncated: true, elements: [{ ref: "e3", tag: "button", name: "Sign up" }, { ref: "e4", tag: "input", type: "checkbox", name: "Terms", checked: false, frame: 1 }] });
    expect(out).toContain("tab t2: https://a.example/");
    expect(out).toContain("[…cut]");
    expect(out).toContain('[e3] button "Sign up"');
    expect(out).toContain('[e4] input checkbox "Terms" unchecked (frame 1)');
  });

  it("the captcha step stops without a key, and a page gets only its few tries", async () => {
    t.url = "https://huggingface.co/join";
    expect(textOf(await tool.run({ action: "captcha" }))).toMatch(/no Surplus key/);
    writeFileSync(join(dir, "key"), "jev-key\n");
    // The page shows a solved captcha: the solver reads it and says solved, never photographing anything.
    t.answers.eval = () => ({ ok: true, value: { widgets: [], solved: true, viewport: { width: 1280, height: 800 } } });
    for (let i = 0; i < MAX_TRIES_PER_TAB; i++) expect(textOf(await tool.run({ action: "captcha" }))).toMatch(/^solved/);
    expect(textOf(await tool.run({ action: "captcha" }))).toMatch(/had its 3 captcha tries/);
    expect(t.calls.some((c) => JSON.stringify(c.args).includes("jev-key"))).toBe(false);
  });

  it("an unknown action is refused without touching the browser", async () => {
    expect(textOf(await tool.run({ action: "evaluate" }))).toMatch(/no action evaluate/);
    expect(t.calls).toHaveLength(0);
  });
});

describe("the camoufox plugin's config", () => {
  let dir: string;
  beforeEach(() => {
    dir = mkdtempSync(join(tmpdir(), "camoufox-cfg-"));
  });
  afterEach(() => rmSync(dir, { recursive: true, force: true }));
  const defs = loadAgentDefs(join(REPO, "brain"));
  const base = () => ({ defs, root: dir, stateDir: join(dir, "state"), openclawDir: dir, exists: (p: string) => p === "/opt/camoufox/bin/python" });

  it("only the browser operator holds the camoufox tool", () => {
    expect(defs.filter((d) => d.tools.includes("camoufox")).map((d) => d.id)).toEqual(["operator"]);
  });

  it("is off without the Camoufox install, or with TEENY_CAMOUFOX=0", () => {
    expect(buildCamoufoxPluginConfig({ ...base(), env: {}, proxyUrl: undefined, exists: () => false })).toBeUndefined();
    expect(buildCamoufoxPluginConfig({ ...base(), env: { TEENY_CAMOUFOX: "0" }, proxyUrl: undefined })).toBeUndefined();
  });

  it("puts the proxy URL in a 0600 file and never in the config, unless TEENY_CAMOUFOX_PROXY=0", () => {
    const url = "http://user:proxy-pass@proxy.example:8080";
    const cfg = buildCamoufoxPluginConfig({ ...base(), env: { TEENY_BROWSER_PICTURES: "/srv/state/browser/screenshots" }, proxyUrl: url, captcha: { enabled: true, provider: "surplus", model: "jev-1.14", keyFile: "/k", maxAttempts: 3, cdpUrl: "x" } }) as Record<string, unknown>;
    expect(cfg).toMatchObject({ agents: ["operator"], python: "/opt/camoufox/bin/python", headless: true, picturesDir: "/srv/state/browser/screenshots", captcha: { enabled: true, keyFile: "/k", maxAttempts: 3 } });
    expect(cfg.captcha).not.toHaveProperty("cdpUrl");
    expect(JSON.stringify(cfg)).not.toContain("proxy-pass");
    expect(readFileSync(cfg.proxyFile as string, "utf8").trim()).toBe(url);
    expect(statSync(cfg.proxyFile as string).mode & 0o777).toBe(0o600);
    const direct = buildCamoufoxPluginConfig({ ...base(), env: { TEENY_CAMOUFOX_PROXY: "0" }, proxyUrl: url }) as Record<string, unknown>;
    expect(readFileSync(direct.proxyFile as string, "utf8").trim()).toBe("unset");
  });
});

describe("the line to the Camoufox driver", () => {
  let dir: string;
  beforeEach(() => {
    dir = mkdtempSync(join(tmpdir(), "camoufox-line-"));
  });
  afterEach(() => rmSync(dir, { recursive: true, force: true }));

  /** A stand-in driver in node: echoes each request back, reports its env, and hangs on op "hang". */
  const fake = (): string => {
    const f = join(dir, "driver.mjs");
    writeFileSync(
      f,
      `import { createInterface } from "node:readline";
createInterface({ input: process.stdin }).on("line", (l) => {
  const r = JSON.parse(l);
  if (r.op === "hang") return;
  if (r.op === "stop") process.exit(0);
  process.stdout.write(JSON.stringify({ id: r.id, ok: true, op: r.op, pid: process.pid, env: Object.keys(process.env), config: process.argv[2] }) + "\\n");
});`,
    );
    return f;
  };

  it("fails a call at once when the driver cannot start, and waits for a killed driver to exit before starting the next", async () => {
    const dead = new DriverProcess({ python: join(dir, "no-such-python"), script: "x", config: {}, idleMs: 60_000 });
    const t0 = Date.now();
    const r = await dead.call("url", {}, 30_000);
    expect(r.ok).toBe(false);
    expect(Date.now() - t0).toBeLessThan(10_000);
    await dead.stop();

    // The successor must start only after the first has exited.
    const f = join(dir, "slow.mjs");
    writeFileSync(
      f,
      `import { createInterface } from "node:readline";
createInterface({ input: process.stdin }).on("line", (l) => {
  const r = JSON.parse(l);
  if (r.op === "hang") return;
  if (r.op === "stop") process.exit(0);
  process.stdout.write(JSON.stringify({ id: r.id, ok: true, pid: process.pid }) + "\\n");
});`,
    );
    const d = new DriverProcess({ python: process.execPath, script: f, config: {}, idleMs: 60_000 });
    try {
      const first = await d.call("url");
      await d.call("hang", {}, 50);
      const second = await d.call("url");
      expect(second.ok).toBe(true);
      expect(second.pid).not.toBe(first.pid);
      expect(() => process.kill(first.pid as number, 0)).toThrow(); // the killed one is gone before its successor answered
    } finally {
      await d.stop();
    }
  }, 120_000);

  it("answers calls in order, keeps the Gateway's secrets out of the browser's environment, and restarts after a hang", async () => {
    process.env.LOCAL_OPENAI_API_KEY = "model-key-never-for-the-browser";
    const d = new DriverProcess({ python: process.execPath, script: fake(), config: { profile_dir: "/p" }, idleMs: 60_000 });
    try {
      const [a, b] = await Promise.all([d.call("url"), d.call("snapshot")]);
      expect([a.op, b.op]).toEqual(["url", "snapshot"]);
      expect(a.env).not.toContain("LOCAL_OPENAI_API_KEY");
      expect(JSON.parse(String(a.config))).toEqual({ profile_dir: "/p" });
      const hung = await d.call("hang", {}, 50);
      expect(hung.ok).toBe(false);
      expect(String(hung.error)).toMatch(/restarted/);
      const c = await d.call("url");
      expect(c.ok).toBe(true);
      expect(c.pid).not.toBe(a.pid);
    } finally {
      delete process.env.LOCAL_OPENAI_API_KEY;
      await d.stop();
    }
  }, 120_000);
});

describe("the Camoufox driver's own fence (driver.py)", () => {
  const py = (code: string): string =>
    execFileSync("python3", ["-I", "-c", `import sys; sys.path.insert(0, ${JSON.stringify(join(DRIVER_SCRIPT, ".."))}); import driver as d\n${code}`], { encoding: "utf8" });

  it("lets a page or frame load only public https off the deny list, and nothing while the list is unreadable", () => {
    const out = py(`
deny = ["x.com"]
for u in ["https://huggingface.co/join", "about:blank", "data:text/html,x", "blob:https://a.example/1"]:
    assert d.document_allowed(u, deny), u
for u in ["https://x.com/home", "https://mobile.x.com/", "http://example.org/", "https://127.0.0.1/", "https://10.0.0.1/", "https://[::1]/", "https://localhost/", "https://user:pw@a.example/", "file:///etc/passwd", "javascript:alert(1)"]:
    assert not d.document_allowed(u, deny), u
assert not d.document_allowed("https://huggingface.co/", None)
assert d.DenyList("/nonexistent/deny.txt").current() is None
print("ok")`);
    expect(out.trim()).toBe("ok");
  });

  it("refuses a name that resolves to a private address, and keeps tab ids stable when a tab closes", () => {
    const out = py(`
fake = lambda addr: (lambda host, port: [(2, 1, 6, "", (addr, 0))])
assert d.document_allowed("https://a.example/", [], fake("93.184.216.34"))
for addr in ["127.0.0.1", "10.0.0.5", "169.254.169.254", "::1"]:
    assert not d.document_allowed("https://a.example/", [], fake(addr)), addr
def boom(host, port): raise OSError("no such host")
assert not d.document_allowed("https://a.example/", [], boom)
assert d.document_allowed("https://a.example/", [], None)
class P:
    def __init__(self): self.cb = {}
    def on(self, ev, f): self.cb[ev] = f
drv = d.Driver({})
a, b, c = P(), P(), P()
for p in (a, b, c): drv._adopt(p)
assert [drv.tab_id(p) for p in (a, b, c)] == ["t1", "t2", "t3"]
drv._forget(a)
assert [drv.tab_id(p) for p in (b, c)] == ["t2", "t3"]
n = P(); drv._adopt(n)
assert drv.tab_id(n) == "t4"
print("ok")`);
    expect(out.trim()).toBe("ok");
  });

  it("lists what is on screen before what is off it, so the cap cannot hide the form being looked at", () => {
    const out = py(`
js = d.SNAPSHOT_SCRIPT
assert "seen.concat(rest)" in js and "innerHeight" in js
print("ok")`);
    expect(out.trim()).toBe("ok");
  });

  it("reads the proxy file into Playwright's setting, and nothing from an unset one", () => {
    const dir = mkdtempSync(join(tmpdir(), "camoufox-proxy-"));
    try {
      writeFileSync(join(dir, "p"), "http://us%40er:p%3Ass@proxy.example:8080\n");
      writeFileSync(join(dir, "u"), "unset\n");
      const out = py(`
print(d.read_proxy(${JSON.stringify(join(dir, "p"))}))
print(d.read_proxy(${JSON.stringify(join(dir, "u"))}), d.read_proxy(None), d.read_proxy(""))`);
      expect(out).toContain("{'server': 'http://proxy.example:8080', 'username': 'us@er', 'password': 'p:ss'}");
      expect(out).toContain("None None None");
      // A configured URL that cannot be used is an error, never a silent direct connection, and the error never carries the URL.
      writeFileSync(join(dir, "bad"), "http://user:s3cret@nohost-noport\n");
      const bad = py(`
try:
    d.read_proxy(${JSON.stringify(join(dir, "bad"))})
except ValueError as e:
    print("raised", "s3cret" not in str(e))`);
      expect(bad.trim()).toBe("raised True");
      const missing = py(`
try:
    d.read_proxy("/nonexistent/proxy")
except ValueError:
    print("raised")`);
      expect(missing.trim()).toBe("raised");
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});
