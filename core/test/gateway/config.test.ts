import { execFileSync } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { AgentCatalog } from "../../src/agents/provision.js";
import { buildGatewayConfig, guardedEntries, type GatewayConfigInput } from "../../src/gateway/config.js";
import { openclawCommand } from "../../src/gateway/cli.js";
import { REPO } from "../helpers.js";

function input(over: Partial<GatewayConfigInput> = {}): GatewayConfigInput {
  const dir = mkdtempSync(join(tmpdir(), "oc-cfg-"));
  return {
    port: 18789,
    modelUrl: "http://127.0.0.1:18080/v1",
    model: "glm-5.3-flash",
    models: [{ id: "glm-5.3-flash", contextWindow: 128000 }, { id: "studio-writer", contextWindow: 32000 }],
    compactionTriggerTokens: 100_000,
    keepRecentTokens: 40_000,
    agentTimeoutSecs: 1800,
    defaultWorkspace: join(dir, "workspaces"),
    agents: new AgentCatalog(join(REPO, "brain"), dir).entries(),
    ...over,
  };
}

type Cfg = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any

describe("generated OpenClaw config: the lockdown", () => {
  const cfg = buildGatewayConfig(input()) as Cfg;

  it("binds loopback behind a token, in local mode", () => {
    expect(cfg.gateway).toMatchObject({ mode: "local", bind: "loopback", port: 18789, auth: { mode: "token" } });
  });

  it("turns off hooks, both OpenAI-style HTTP endpoints, the control UI, update checks and mDNS", () => {
    expect(cfg.hooks).toEqual({ enabled: false });
    // "hybrid", or the core's one live write (exec opening once the plugin is proven) never applies and every
    // shell agent stays on "deny" (lab boot, 2026-11-27: "config reload disabled (gateway.reload.mode=off)").
    expect(cfg.gateway.reload).toEqual({ mode: "hybrid" });
    expect(cfg.gateway.http.endpoints.chatCompletions.enabled).toBe(false);
    expect(cfg.gateway.http.endpoints.responses.enabled).toBe(false);
    expect(cfg.gateway.controlUi.enabled).toBe(false);
    expect(cfg.update.checkOnStart).toBe(false);
    expect(cfg.discovery.mdns.mode).toBe("off");
    expect(cfg.telemetry.enabled).toBe(false);
  });

  it("configures no channel and no binding, and skips missed cron slots", () => {
    expect(cfg).not.toHaveProperty("channels");
    expect(cfg).not.toHaveProperty("bindings");
    expect(cfg.cron).toEqual({ skipMissedJobs: true });
  });

  it("allows only the browser plugin without the guardrails, and denies the channel plugins", () => {
    expect(cfg.plugins.allow).toEqual(["browser"]);
    expect(cfg.plugins.deny).toEqual(expect.arrayContaining(["telegram", "x"]));
    expect(cfg.plugins).not.toHaveProperty("load");
  });

  it("adds teeny-guardrails as a local path when the plugin exists, and nothing else", () => {
    const withPlugin = buildGatewayConfig(input({ guardrailsPath: "/srv/core/plugins/teeny-guardrails" })) as Cfg;
    expect(withPlugin.plugins.allow).toEqual(["browser", "teeny-guardrails"]);
    expect(withPlugin.plugins.load.paths).toEqual(["/srv/core/plugins/teeny-guardrails"]);
    expect(withPlugin.plugins.entries["teeny-guardrails"].enabled).toBe(true);
  });

  it("lets teeny-guardrails register before_prompt_build and agent_end: the Gateway blocks both typed hooks of a non-bundled plugin without allowConversationAccess, so the mind's inbox block was never injected (2026-11-28)", () => {
    const withPlugin = buildGatewayConfig(input({ guardrailsPath: "/srv/core/plugins/teeny-guardrails" })) as Cfg;
    expect(withPlugin.plugins.entries["teeny-guardrails"].hooks).toEqual({ allowConversationAccess: true });
  });

  it("names the model key's environment variable and never carries a secret", () => {
    const text = JSON.stringify(cfg);
    expect(cfg.models.providers["local-openai"].apiKey).toEqual({ source: "env", provider: "default", id: "LOCAL_OPENAI_API_KEY" });
    expect(text).not.toMatch(/OPENCLAW_GATEWAY_TOKEN\s*"\s*:\s*"/);
    expect(cfg.gateway.auth).not.toHaveProperty("token");
  });
});

describe("generated OpenClaw config: model, compaction, agents", () => {
  const cfg = buildGatewayConfig(input()) as Cfg;

  it("makes local-openai an OpenAI-compatible provider at $LOCAL_OPENAI_URL and the default model", () => {
    const p = cfg.models.providers["local-openai"];
    expect(p).toMatchObject({ baseUrl: "http://127.0.0.1:18080/v1", api: "openai-completions" });
    expect(p.models.map((m: { id: string }) => m.id)).toEqual(["glm-5.3-flash", "studio-writer"]);
    expect(cfg.agents.defaults.model.primary).toBe("local-openai/glm-5.3-flash");
  });

  it("carries the 100k fold and the 40k kept tail, capped by a small window", () => {
    expect(cfg.agents.defaults.compaction).toMatchObject({ enabled: true, keepRecentTokens: 40_000 });
    const [big, small] = cfg.models.providers["local-openai"].models;
    expect(big.contextTokens).toBe(100_000);
    expect(small.contextTokens).toBe(32_000);
  });

  it("prunes old tool output inside a turn, before every model call, on every model it serves", () => {
    // 2026-12-03: 27 of 42 mind wakes passed the 75k budget on old file and command output and folded, up to
    // four times a wake. OpenClaw prunes only an openai-completions model that says it takes a prompt cache key.
    expect(cfg.agents.defaults.contextPruning).toEqual({
      mode: "cache-ttl",
      ttl: "1s",
      hardClear: { enabled: true, placeholder: expect.stringMatching(/^\[Old tool result cleared.*Run the command again/) },
    });
    for (const m of cfg.models.providers["local-openai"].models) expect(m.compat).toEqual({ supportsPromptCacheKey: true });
  });

  it("gives every agent an entry and the turn budget", () => {
    expect(cfg.agents.ownership).toBe("explicit");
    expect(cfg.agents.defaults.timeoutSeconds).toBe(1800);
    expect(Object.keys(cfg.agents.entries)).toEqual(expect.arrayContaining(["teeny", "act", "judge", "mind", "simple"]));
    expect(cfg.agents.entries.judge.tools).toEqual({ allow: [], deny: ["*"] });
  });

  it("omits the provider when no endpoint or model is known yet", () => {
    const bare = buildGatewayConfig(input({ modelUrl: undefined, model: undefined, models: [] })) as Cfg;
    expect(bare).not.toHaveProperty("models");
    expect(bare.agents.defaults).not.toHaveProperty("model");
  });
});

// The strongest check there is: the installed openclaw's own validator, on the config we generate.
describe("generated OpenClaw config is valid for the pinned openclaw", () => {
  it("passes `openclaw config validate`", { timeout: 90_000 }, () => {
    const dir = mkdtempSync(join(tmpdir(), "oc-validate-"));
    const file = join(dir, "openclaw.json");
    writeFileSync(file, JSON.stringify(buildGatewayConfig(input({ guardrailsPath: undefined }))));
    const { cmd, args } = openclawCommand({});
    const out = execFileSync(cmd, [...args, "config", "validate"], {
      env: { PATH: process.env.PATH ?? "", HOME: dir, OPENCLAW_STATE_DIR: dir, OPENCLAW_CONFIG_PATH: file },
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
    });
    expect(out).toMatch(/Config valid/);
  });

  it("names the system agent that owns shell cron jobs, only when asked", () => {
    const withOwner = buildGatewayConfig(input({ systemAgentId: "simple" })) as { agents: { defaults: { systemAgent?: { agentId: string } } } };
    expect(withOwner.agents.defaults.systemAgent).toEqual({ agentId: "simple" });
    const without = buildGatewayConfig(input()) as { agents: { defaults: { systemAgent?: unknown } } };
    expect(without.agents.defaults.systemAgent).toBeUndefined();
  });

  it("names the token and the model key as file SecretRefs, never as values or environment variables", () => {
    const cfg = buildGatewayConfig(input({ secretFiles: { gatewayToken: "/s/gateway.token", modelKey: "/s/model.key" } })) as {
      gateway: { auth: { token: unknown } };
      secrets: { providers: Record<string, unknown> };
      models: { providers: { "local-openai": { apiKey: unknown } } };
    };
    expect(cfg.gateway.auth.token).toEqual({ source: "file", provider: "teeny_gateway_token", id: "value" });
    expect(cfg.models.providers["local-openai"].apiKey).toEqual({ source: "file", provider: "teeny_model_key", id: "value" });
    expect(cfg.secrets.providers.teeny_gateway_token).toEqual({ source: "file", path: "/s/gateway.token", mode: "singleValue" });
    expect(JSON.stringify(cfg)).not.toMatch(/OPENCLAW_GATEWAY_TOKEN|LOCAL_OPENAI_API_KEY/);
  });
});

describe("generated OpenClaw config: agent models and hand skills", () => {
  const cfg = buildGatewayConfig(input({ skillDirs: ["/srv/brain/skills/hands"] })) as Cfg;

  it("pins the mind to its own model, keeps a helper on the model it names, and leaves the scripts on the default", () => {
    expect(cfg.agents.entries.mind.model).toEqual({ primary: "local-openai/kimi-k3.1-pro" });
    expect(cfg.agents.entries.worker.model).toEqual({ primary: "local-openai/glm-5.3-flash" });
    expect(cfg.agents.entries.babysitter.model).toEqual({ primary: "local-openai/glm-5.3-flash" });
    expect(cfg.agents.entries.simple).not.toHaveProperty("model");
    expect(cfg.agents.defaults.model.primary).toBe("local-openai/glm-5.3-flash");
  });

  it("loads the generated hand skills from the directory it is given", () => {
    expect(cfg.skills).toEqual({ load: { extraDirs: ["/srv/brain/skills/hands"] } });
    expect(buildGatewayConfig(input()) as Cfg).not.toHaveProperty("skills");
  });
});

describe("generated OpenClaw config: exec and the guardrails plugin", () => {
  const execSecurity = (cfg: Cfg) =>
    Object.fromEntries(Object.entries(cfg.agents.entries as Cfg).filter(([, e]) => e.tools.exec).map(([id, e]) => [id, e.tools.exec.security]));

  it("runs a shell agent's exec with OpenClaw's own check off only when the plugin is in the config", () => {
    const withPlugin = buildGatewayConfig(input({ guardrailsPath: "/srv/teeny/core/plugins/teeny-guardrails", guardrailsPolicy: {}, guardrailsProven: true })) as Cfg;
    const security = execSecurity(withPlugin);
    expect(Object.keys(security)).toContain("worker");
    expect(Object.values(security).every((v) => v === "full")).toBe(true);
    expect(withPlugin.agents.entries.worker.tools.exec).toMatchObject({ host: "gateway", ask: "off" });
  });

  it("denies every shell agent's exec while the plugin is in the config but not yet proven loaded (fail closed)", () => {
    const cfg = buildGatewayConfig(input({ guardrailsPath: "/srv/teeny/core/plugins/teeny-guardrails", guardrailsPolicy: {} })) as Cfg;
    expect(Object.values(execSecurity(cfg)).every((v) => v === "deny")).toBe(true);
  });

  it("denies every shell agent's exec when there is no plugin to gate it (fail closed)", () => {
    const security = execSecurity(buildGatewayConfig(input()) as Cfg);
    expect(Object.keys(security)).toContain("worker");
    expect(Object.values(security).every((v) => v === "deny")).toBe(true);
  });

  it("leaves tool-less agents and the input untouched", () => {
    const agents = input().agents;
    const before = JSON.stringify(agents);
    guardedEntries(agents, false);
    expect(JSON.stringify(agents)).toBe(before);
  });
});

describe("generated OpenClaw config: no memory plugin, so no dreaming job", () => {
  const cfg = buildGatewayConfig(input({ guardrailsPath: "/srv/teeny/core/plugins/teeny-guardrails", guardrailsPolicy: {} })) as Cfg;

  it("turns the memory slot off and memory-core's dreaming with it", () => {
    expect(cfg.plugins.slots).toEqual({ memory: "none" });
    expect(cfg.plugins.entries["memory-core"]).toEqual({ enabled: false, config: { dreaming: { enabled: false } } });
    expect(cfg.plugins.entries["teeny-guardrails"].enabled).toBe(true);
  });

  it("does so with no guardrails plugin too", () => {
    const bare = buildGatewayConfig(input()) as Cfg;
    expect(bare.plugins.slots).toEqual({ memory: "none" });
    expect(bare.plugins.entries["memory-core"].enabled).toBe(false);
  });

  it("names no memory_search or memory_get in any agent's tool allowlist", () => {
    for (const [id, entry] of Object.entries(cfg.agents.entries as Cfg)) {
      expect(entry.tools.allow, id).not.toContain("memory_search");
      expect(entry.tools.allow, id).not.toContain("memory_get");
    }
  });
});

describe("the Gateway's log file", () => {
  it("is pinned to a rolling file under the core's own directory when one is given, and absent otherwise", () => {
    const withLog = buildGatewayConfig(input({ logFile: "/srv/teeny/state/openclaw/logs/openclaw-YYYY-MM-DD.log" })) as Record<string, unknown>;
    expect(withLog.logging).toEqual({ file: "/srv/teeny/state/openclaw/logs/openclaw-YYYY-MM-DD.log" });
    expect(buildGatewayConfig(input()) as Record<string, unknown>).not.toHaveProperty("logging");
  });
});

describe("tracing turns to the private Langfuse", () => {
  const otel = { endpoint: "http://otel-collector:4318", captureContent: true };

  it("is off unless asked: no diagnostics block, no exporter plugin", () => {
    const cfg = buildGatewayConfig(input()) as Cfg;
    expect(cfg).not.toHaveProperty("diagnostics");
    expect(cfg.plugins.allow).not.toContain("diagnostics-otel");
    expect(cfg.plugins.entries).not.toHaveProperty("diagnostics-otel");
  });

  it("allows the official diagnostics-otel (never a load path: only the official install gets the diagnostic events) and sends every turn's spans, traces only, with no headers", () => {
    const cfg = buildGatewayConfig(input({ guardrailsPath: "/srv/core/plugins/teeny-guardrails", otel })) as Cfg;
    expect(cfg.plugins.allow).toEqual(["browser", "teeny-guardrails", "diagnostics-otel"]);
    expect(cfg.plugins.load.paths).toEqual(["/srv/core/plugins/teeny-guardrails"]);
    expect(cfg.plugins.entries["diagnostics-otel"]).toEqual({ enabled: true });
    expect(cfg.diagnostics).toEqual({
      enabled: true,
      otel: {
        enabled: true,
        endpoint: "http://otel-collector:4318",
        protocol: "http/protobuf",
        serviceName: "teeny",
        traces: true,
        metrics: false,
        logs: false,
        sampleRate: 1,
        captureContent: true,
      },
    });
    expect(cfg.diagnostics.otel).not.toHaveProperty("headers");
  });

  it("reports as teeny-metered only while the meter is in front of the model, so the collector strips the Gateway's token counts only then", () => {
    const name = (o: object) => (buildGatewayConfig(input({ otel: o as typeof otel })) as Cfg).diagnostics.otel.serviceName;
    expect(name(otel)).toBe("teeny");
    expect(name({ ...otel, metered: true })).toBe("teeny-metered");
  });

  it("passes `openclaw config validate` with the exporter in", { timeout: 90_000 }, () => {
    const dir = mkdtempSync(join(tmpdir(), "oc-validate-otel-"));
    const file = join(dir, "openclaw.json");
    writeFileSync(file, JSON.stringify(buildGatewayConfig(input({ otel }))));
    const { cmd, args } = openclawCommand({});
    const out = execFileSync(cmd, [...args, "config", "validate"], {
      env: { PATH: process.env.PATH ?? "", HOME: dir, OPENCLAW_STATE_DIR: dir, OPENCLAW_CONFIG_PATH: file },
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
    });
    expect(out).toMatch(/Config valid/);
  });
});

// teeny-lanes (agents/lanes.ts, brain/lanes.toml): each session's model, and the token ledger.
describe("generated OpenClaw config: the lanes plugin", () => {
  const lanes = {
    path: join(REPO, "core", "plugins", "teeny-lanes"),
    config: { provider: "local-openai", ledgerDir: "/srv/state/lanes", lanes: [{ id: "free", model: "kimi-k3", fallbacks: ["glm-5.3-flash"], match: ["agent:mind:*"] }] },
  };

  it("is absent unless asked", () => {
    const cfg = buildGatewayConfig(input()) as Cfg;
    expect(cfg.plugins.allow).not.toContain("teeny-lanes");
    expect(cfg.plugins.entries).not.toHaveProperty("teeny-lanes");
  });

  it("is allowed, loaded from its path, and given brain/lanes.toml and conversation access for its typed hooks", () => {
    const cfg = buildGatewayConfig(input({ lanes })) as Cfg;
    expect(cfg.plugins.allow).toContain("teeny-lanes");
    expect(cfg.plugins.load.paths).toEqual([lanes.path]);
    expect(cfg.plugins.entries["teeny-lanes"]).toEqual({ enabled: true, hooks: { allowConversationAccess: true }, config: lanes.config });
  });

  it("passes `openclaw config validate` with the real plugin's manifest", { timeout: 90_000 }, () => {
    const dir = mkdtempSync(join(tmpdir(), "oc-validate-lanes-"));
    const file = join(dir, "openclaw.json");
    writeFileSync(file, JSON.stringify(buildGatewayConfig(input({ lanes }))));
    const { cmd, args } = openclawCommand({});
    const out = execFileSync(cmd, [...args, "config", "validate"], {
      env: { PATH: process.env.PATH ?? "", HOME: dir, OPENCLAW_STATE_DIR: dir, OPENCLAW_CONFIG_PATH: file },
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
    });
    expect(out).toMatch(/Config valid/);
  });
});

describe("generated OpenClaw config: the captcha plugin and the browser proxy", () => {
  const captcha = {
    path: join(REPO, "core", "plugins", "teeny-captcha"),
    config: { agents: ["operator"], cdpUrl: "http://127.0.0.1:18800", enabled: true, provider: "surplus", model: "jev-1.14", keyFile: "/srv/state/openclaw/captcha.key", maxAttempts: 3, tabs: { cmd: "/usr/bin/node", args: ["/srv/openclaw.mjs"], profile: "teeny" } },
  };
  const extra = ["--proxy-pac-url=data:application/x-ns-proxy-autoconfig;base64,ZnVuY3Rpb24gRmluZFByb3h5Rm9yVVJMKCl7cmV0dXJuICJESVJFQ1QiO30="];

  it("is allowed and loaded from its path, with no conversation access, and is absent unless asked", () => {
    expect(buildGatewayConfig(input()).plugins).not.toHaveProperty("entries.teeny-captcha");
    const cfg = buildGatewayConfig(input({ captcha, browserExtraArgs: extra })) as Cfg;
    expect(cfg.plugins.allow).toContain("teeny-captcha");
    expect(cfg.plugins.load.paths).toEqual([captcha.path]);
    expect(cfg.plugins.entries["teeny-captcha"]).toEqual({ enabled: true, config: captcha.config });
    expect(cfg.browser.extraArgs).toEqual(extra);
  });

  it("passes `openclaw config validate` with the real plugin's manifest", { timeout: 90_000 }, () => {
    const dir = mkdtempSync(join(tmpdir(), "oc-validate-captcha-"));
    const file = join(dir, "openclaw.json");
    writeFileSync(file, JSON.stringify(buildGatewayConfig(input({ captcha, browserExtraArgs: extra }))));
    const { cmd, args } = openclawCommand({});
    const out = execFileSync(cmd, [...args, "config", "validate"], {
      env: { PATH: process.env.PATH ?? "", HOME: dir, OPENCLAW_STATE_DIR: dir, OPENCLAW_CONFIG_PATH: file },
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
    });
    expect(out).toMatch(/Config valid/);
  });
});

describe("generated OpenClaw config: the camoufox plugin", () => {
  const camoufox = {
    path: join(REPO, "core", "plugins", "teeny-camoufox"),
    config: { agents: ["operator"], python: "/opt/camoufox/bin/python", profileDir: "/srv/state/camoufox/profile", denyFile: "/srv/deploy/browser-deny.txt", headless: true, proxyFile: "/srv/state/openclaw/camoufox-proxy", picturesKeep: 24, captcha: { enabled: true, provider: "surplus", model: "jev-1.14", keyFile: "/srv/state/openclaw/captcha.key", maxAttempts: 3 } },
  };

  it("is allowed and loaded from its path, and is absent unless asked", () => {
    expect(buildGatewayConfig(input()).plugins).not.toHaveProperty("entries.teeny-camoufox");
    const cfg = buildGatewayConfig(input({ camoufox })) as Cfg;
    expect(cfg.plugins.allow).toContain("teeny-camoufox");
    expect(cfg.plugins.load.paths).toEqual([camoufox.path]);
    expect(cfg.plugins.entries["teeny-camoufox"]).toEqual({ enabled: true, config: camoufox.config });
  });

  it("passes `openclaw config validate` with the real plugin's manifest", { timeout: 90_000 }, () => {
    const dir = mkdtempSync(join(tmpdir(), "oc-validate-camoufox-"));
    const file = join(dir, "openclaw.json");
    writeFileSync(file, JSON.stringify(buildGatewayConfig(input({ camoufox }))));
    const { cmd, args } = openclawCommand({});
    const out = execFileSync(cmd, [...args, "config", "validate"], {
      env: { PATH: process.env.PATH ?? "", HOME: dir, OPENCLAW_STATE_DIR: dir, OPENCLAW_CONFIG_PATH: file },
      encoding: "utf8",
      stdio: ["ignore", "pipe", "pipe"],
    });
    expect(out).toMatch(/Config valid/);
  });
});

describe("generated OpenClaw config: the browser can start in the container", () => {
  it("launches Chromium without its own sandbox, which needs user namespaces Docker refuses", () => {
    // Regression: without noSandbox every launch in the spine container died with "No usable sandbox!".
    const cfg = buildGatewayConfig(input()) as Cfg;
    expect(cfg.browser.noSandbox).toBe(true);
    expect(cfg.browser.headless).toBe(true);
  });
});
