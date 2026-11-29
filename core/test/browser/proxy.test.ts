import { mkdtempSync, mkdirSync, rmSync, writeFileSync } from "node:fs";
import { createServer, type Server } from "node:net";
import { connect } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { runInNewContext } from "node:vm";
import { afterEach, describe, expect, it } from "vitest";
import { connectTarget, envFileValue, onList, pacArg, pacScript, parseUpstream, proxyDomains, spineSecret, startBrowserProxy, type BrowserProxy } from "../../src/browser/proxy.js";
import { buildGatewayConfig } from "../../src/gateway/config.js";
import { REPO } from "../helpers.js";

const findProxy = (pac: string, host: string): string =>
  runInNewContext(`${pac}; FindProxyForURL("https://" + h + "/", h)`, {
    h: host,
    dnsDomainIs: (a: string, d: string) => a.endsWith(d),
  }) as string;

describe("which pages go through the proxy", () => {
  it("reads the shipped list, and sends only its hosts and their subdomains to the loopback port", () => {
    const domains = proxyDomains(REPO);
    expect(domains).toContain("reddit.com");
    const pac = pacScript(["reddit.com", "redditmedia.com"], 41234);
    expect(findProxy(pac, "reddit.com")).toBe("PROXY 127.0.0.1:41234");
    expect(findProxy(pac, "old.REDDIT.com")).toBe("PROXY 127.0.0.1:41234");
    expect(findProxy(pac, "notreddit.com")).toBe("DIRECT");
    expect(findProxy(pac, "huggingface.co")).toBe("DIRECT");
    expect(findProxy(pacScript([], 1), "reddit.com")).toBe("DIRECT");
    expect(pacArg(["reddit.com"], 1)).toMatch(/^--proxy-pac-url=data:application\/x-ns-proxy-autoconfig;base64,/);
    expect(onList("www.reddit.com.", ["reddit.com"])).toBe(true);
    expect(onList("reddit.com.evil.test", ["reddit.com"])).toBe(false);
  });

  it("reads BROWSER_PROXY_URL as bin/spine does, and never shows it in an error", () => {
    expect(envFileValue('A=1\nexport BROWSER_PROXY_URL="http://u:p@h:8080"\n# BROWSER_PROXY_URL=no\n', "BROWSER_PROXY_URL")).toBe("http://u:p@h:8080");
    const dir = mkdtempSync(join(tmpdir(), "spine-env-"));
    try {
      expect(spineSecret(dir, "BROWSER_PROXY_URL")).toBe("");
      writeFileSync(join(dir, "spine.env"), "BROWSER_PROXY_URL='http://a%40b:p%3Aw@proxy.test:3128'\n");
      const up = parseUpstream(spineSecret(dir, "BROWSER_PROXY_URL"));
      expect(up).toEqual({ host: "proxy.test", port: 3128, authorization: `Basic ${Buffer.from("a@b:p:w").toString("base64")}` });
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
    for (const bad of ["not a url secretpw", "socks5://u:secretpw@h:1"]) expect(() => parseUpstream(bad)).toThrow(/^(?!.*secretpw)/);
    expect(connectTarget("old.reddit.com:443")).toEqual({ host: "old.reddit.com", port: 443 });
    expect(connectTarget("[::1]:443")).toEqual({ host: "[::1]", port: 443 });
    expect(connectTarget("/path")).toBeUndefined();
  });

  it("is passed to Chrome as browser.extraArgs only when given", () => {
    const base = { port: 1, modelUrl: undefined, model: undefined, models: [], compactionTriggerTokens: 1, keepRecentTokens: 1, agentTimeoutSecs: 1, defaultWorkspace: "/w", agents: {} };
    expect((buildGatewayConfig(base) as { browser: Record<string, unknown> }).browser).not.toHaveProperty("extraArgs");
    const arg = pacArg(["reddit.com"], 4000);
    expect((buildGatewayConfig({ ...base, browserExtraArgs: [arg] }) as { browser: Record<string, unknown> }).browser.extraArgs).toEqual([arg]);
  });
});

describe("the loopback proxy", () => {
  const closers: (() => Promise<void> | void)[] = [];
  afterEach(async () => {
    for (const c of closers.splice(0)) await c();
  });

  /** An upstream proxy that answers CONNECT and then echoes; it records each CONNECT head. */
  async function upstream(status = 200): Promise<{ port: number; heads: string[] }> {
    const heads: string[] = [];
    const server: Server = createServer((sock) => {
      let buf = "";
      const onData = (c: Buffer): void => {
        buf += c.toString("latin1");
        const end = buf.indexOf("\r\n\r\n");
        if (end < 0) return;
        sock.off("data", onData);
        heads.push(buf.slice(0, end));
        sock.write(`HTTP/1.1 ${status} X\r\n\r\n`);
        if (status !== 200) return void sock.end();
        const rest = buf.slice(end + 4);
        if (rest) sock.write(`echo:${rest}`);
        sock.on("data", (d) => sock.write(`echo:${d.toString()}`));
      };
      sock.on("data", onData);
      sock.on("error", () => undefined);
    });
    await new Promise<void>((r) => server.listen(0, "127.0.0.1", r));
    closers.push(() => new Promise<void>((r) => server.close(() => r())));
    return { port: (server.address() as { port: number }).port, heads };
  }

  async function ask(proxy: BrowserProxy, target: string, then = ""): Promise<string> {
    return new Promise((resolve) => {
      const s = connect({ host: "127.0.0.1", port: proxy.port });
      let got = "";
      s.on("connect", () => s.write(`CONNECT ${target} HTTP/1.1\r\nHost: ${target}\r\n\r\n${then}`));
      s.on("data", (d) => {
        got += d.toString();
        if (!then || got.includes("echo:")) s.end();
      });
      s.on("close", () => resolve(got));
      s.on("error", () => resolve(got));
    });
  }

  it("tunnels a listed host on 443 through the upstream with its credentials, and refuses anything else", async () => {
    const up = await upstream();
    const proxy = await startBrowserProxy({ upstream: { host: "127.0.0.1", port: up.port, authorization: "Basic dTpw" }, domains: ["reddit.com"] });
    closers.push(proxy.close);
    const ok = await ask(proxy, "old.reddit.com:443", "hello");
    expect(ok).toMatch(/^HTTP\/1.1 200/);
    expect(ok).toContain("echo:hello");
    expect(up.heads[0]).toMatch(/^CONNECT old.reddit.com:443 HTTP\/1.1/);
    expect(up.heads[0]).toContain("Proxy-Authorization: Basic dTpw");
    for (const t of ["huggingface.co:443", "reddit.com:80", "reddit.com.evil.test:443"]) expect(await ask(proxy, t), t).toMatch(/^HTTP\/1.1 403/);
    expect(up.heads).toHaveLength(1);
  });

  it("answers 502 when the upstream refuses, and logs the host only", async () => {
    const up = await upstream(407);
    const logs: string[] = [];
    const proxy = await startBrowserProxy({ upstream: { host: "127.0.0.1", port: up.port, authorization: "Basic c2VjcmV0" }, domains: ["reddit.com"], log: (_l, m, f) => logs.push(`${m} ${JSON.stringify(f)}`) });
    closers.push(proxy.close);
    expect(await ask(proxy, "reddit.com:443")).toMatch(/^HTTP\/1.1 502/);
    expect(logs.join()).toContain("407");
    expect(logs.join()).not.toContain("c2VjcmV0");
  });
});

describe("the shipped proxy list", () => {
  it("is read without comments or blanks, and is empty when missing", () => {
    const dir = mkdtempSync(join(tmpdir(), "pxlist-"));
    try {
      expect(proxyDomains(dir)).toEqual([]);
      mkdirSync(join(dir, "deploy"));
      writeFileSync(join(dir, "deploy", "browser-proxy-domains.txt"), "# sites\n.Reddit.com.\n\nredd.it # short links\nbad host\nreddit.com\n");
      expect(proxyDomains(dir)).toEqual(["reddit.com", "redd.it"]);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  });
});
