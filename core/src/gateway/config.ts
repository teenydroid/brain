// The OpenClaw config the core generates (OPENCLAW_CONFIG_PATH). Every key
// below was read from the installed package's own schema, `openclaw config
// schema` for openclaw@2026.11.10 (the JSON Schema it validates against), and
// its docs; the `// schema:` notes give the path. The config is written by the
// core, never by hand and never by the agents: the gateway tool that edits
// config is denied to every agent (agents/definitions.ts).
//
// What it locks down:
//  - no `channels` block at all (Telegram stays in Python);
//  - hooks.enabled=false, the chat-completions and responses HTTP endpoints
//    off, the control UI off, update.checkOnStart=false, mDNS off;
//  - plugins limited by allowlist to the browser plugin and Teeny's own local
//    `teeny-guardrails` plugin (when its directory exists) and `teeny-cortexdb`, which owns the
//    memory slot (when CortexDB is configured; otherwise the slot is "none" and memory-core stays off),
//    `teeny-lanes` (brain/lanes.toml: each session's model, and a token ledger per lane and thread),
//    `teeny-captcha` (the browser operator's step past a captcha),
//    `teeny-camoufox` (the operator's second browser, a hardened Firefox, when Camoufox is installed),
//    plus `diagnostics-otel` when turns are traced to the private collector (TEENY_OTEL_URL);
//  - gateway bound to loopback with a shared token that arrives in the
//    environment (OPENCLAW_GATEWAY_TOKEN), never in this file.
import { existsSync } from "node:fs";

/** The env var the Gateway reads its shared token from (docs/cli/gateway/running.md, --token). */
export const GATEWAY_TOKEN_ENV = "OPENCLAW_GATEWAY_TOKEN";
/** The env var the model endpoint key travels in; the config only names it. */
export const MODEL_KEY_ENV = "LOCAL_OPENAI_API_KEY";
export const PROVIDER_ID = "local-openai";
export const GUARDRAILS_PLUGIN_ID = "teeny-guardrails";
export const CORTEX_PLUGIN_ID = "teeny-cortexdb";
export const LANES_PLUGIN_ID = "teeny-lanes";
export const CAPTCHA_PLUGIN_ID = "teeny-captcha";
export const CAMOUFOX_PLUGIN_ID = "teeny-camoufox";
/** OpenClaw's OpenTelemetry exporter (`@openclaw/diagnostics-otel`), installed by the core as an official plugin (gateway/otel.ts). */
/** The Gateway's OTLP service name when the meter reports tokens and cost (deploy/langfuse/otel-collector.yaml matches it). */
export const METERED_SERVICE_NAME = "teeny-metered";

export const OTEL_PLUGIN_ID = "diagnostics-otel";

/** Plugins nothing of Teeny's needs; belt and braces over the allowlist. */
/** How long after a model call OpenClaw may prune again: short enough that every call in a tool loop can. */
export const CONTEXT_PRUNING_TTL = "1s";
/** What a cleared tool result reads as, so the agent knows the output is gone, not empty. */
export const CONTEXT_PRUNING_PLACEHOLDER = "[Old tool result cleared to save room. Run the command again if you still need it.]";
const DENIED_PLUGINS = ["telegram", "x", "imap", "a2a", "bonjour", "admin-http-rpc", "session-share", "openclaw-id-access", "device-pair"];

export interface AgentEntry {
  name: string;
  description: string;
  workspace: string;
  model?: string | { primary: string };
  tools: Record<string, unknown>;
  params?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface GatewayConfigInput {
  port: number;
  /** Endpoint of the OpenAI-compatible model server ($LOCAL_OPENAI_URL). */
  modelUrl: string | undefined;
  /** $SPINE_MODEL; the model every workload uses. */
  model: string | undefined;
  /** Every model the endpoint serves that a turn may ask for (the default plus the registry's), with its window when known. */
  models: { id: string; contextWindow?: number }[];
  /** Tokens at which a thread folds (bin/lib/core_sections/context.py: 100000). */
  compactionTriggerTokens: number;
  /** Recent tokens kept verbatim across a fold (context.py: 40000). */
  keepRecentTokens: number;
  agentTimeoutSecs: number;
  defaultWorkspace: string;
  agents: Record<string, AgentEntry>;
  /**
   * Files that hold the Gateway's two secrets (each a single value, 0600, in a private
   * directory). With them the config names SecretRefs of source "file" and the Gateway
   * process has neither secret in its environment. That matters because OpenClaw's exec
   * tool merges the Gateway's environment into every command an agent runs: a hand
   * started through it would otherwise inherit the Gateway token (which can reconfigure
   * the Gateway and call tools around the guardrails) and the model key. Without them
   * the config falls back to SecretRefs of source "env" (tests, and nothing else).
   */
  secretFiles?: { gatewayToken: string; modelKey: string };
  /**
   * The agent that owns jobs and traffic no agent claims: `agents.defaults.systemAgent.agentId`.
   * OpenClaw refuses to add a shell (command) cron job without an owner, and a multi-agent
   * roster has none by default. Teeny's shell jobs run no model, so this is the tool-less
   * `simple` agent, never one with hands.
   */
  systemAgentId?: string;
  /** core/plugins/teeny-guardrails when it exists (P3 writes it). */
  guardrailsPath?: string;
  /**
   * True once teeny-guardrails has shown it loaded in the running Gateway. Until then a shell agent's exec is
   * "deny" even with the plugin in the config, so a Gateway whose plugin failed to load (and whose own cron
   * can start agent turns the moment it is up) has no exec to abuse. Default: false.
   */
  guardrailsProven?: boolean;
  /** The policy the plugin enforces (agents/guardrails.ts buildGuardrailsPolicy). */
  guardrailsPolicy?: Record<string, unknown>;
  /**
   * Teeny's memory plugin, which then owns `plugins.slots.memory`: core/plugins/teeny-cortexdb with its config
   * (memory/plugin.ts buildCortexPluginConfig). Left out when CortexDB is not configured (no engine stored, no
   * CORTEX_API_URL): the slot stays "none" and the Gateway has no memory, as in the lab.
   */
  cortex?: { path: string; config: Record<string, unknown> };
  /**
   * core/plugins/teeny-lanes with brain/lanes.toml as its config (agents/lanes.ts): each session's lane picks its
   * model, and every model call's tokens are logged against the lane's daily caps. Left out when the plugin's
   * directory or the file is absent: every session runs on its agent's own model.
   */
  lanes?: { path: string; config: Record<string, unknown> };
  /**
   * core/plugins/teeny-captcha with its config (browser/captcha.ts buildCaptchaPluginConfig): the operator's `captcha`
   * tool. Nothing secret: the Jev key is a 0600 file the config names. Left out when the plugin's directory is absent.
   */
  captcha?: { path: string; config: Record<string, unknown> };
  /**
   * core/plugins/teeny-camoufox with its config (browser/camoufox.ts buildCamoufoxPluginConfig): the operator's second
   * browser, a hardened Firefox for sites that refuse Chromium as a bot. Nothing secret: the proxy URL, when there is
   * one, is a 0600 file the config names. Left out when the plugin's directory or the Camoufox install is absent.
   */
  camoufox?: { path: string; config: Record<string, unknown> };
  /**
   * `browser.extraArgs`: Chrome flags for both managed profiles. The core passes the proxy's PAC here
   * (browser/proxy.ts), so only the hosts on deploy/browser-proxy-domains.txt go through it.
   */
  browserExtraArgs?: string[];
  /** Extra skill directories (`skills.load.extraDirs`): brain/skills/hands, which the agents' workspaces do not contain. */
  skillDirs?: string[];
  /** Chrome for the browser tool; unset lets OpenClaw find one. */
  chromePath?: string;
  /**
   * `logging.file`: the day's log, in a directory the core made private. Left unset OpenClaw resolves
   * a "secure temp root" for its log and refuses every ancestor that is group-writable, then drops
   * every record with "log file append failed". An explicit file skips that resolution.
   */
  logFile?: string;
  /**
   * Trace every turn to an OTLP/HTTP collector (deploy/compose.yaml's otel-collector, which forwards to the
   * private Langfuse). `endpoint` is the collector's base URL. The plugin is the official install in the Gateway's
   * own state (gateway/otel.ts ensureOtelPlugin), never a load path: only that one gets the diagnostic events. No
   * headers: the collector holds Langfuse's key, so nothing secret is in this file or the Gateway's environment.
   * Left out, no exporter loads and no span leaves the Gateway.
   */
  otel?: {
    endpoint: string;
    captureContent: boolean;
    /**
     * The model meter is in front of the model endpoint and writes its own `surplus.charge` generation per call. The
     * collector then drops the Gateway's token counts so Langfuse does not count them twice, and it tells the two
     * cases apart by this service name. Left out, the Gateway's counts are the only ones and stay.
     */
    metered?: boolean;
  };
}

/** The two browser profiles the guardrails plugin pins agents to: Teeny's own (signed in) and a shared one for readers. */
export const BROWSER_PROFILES = { operator: "teeny", view: "view" } as const;
/** Their CDP ports on loopback (browser.profiles.<name>.cdpPort). */
export const BROWSER_CDP_PORTS = { [BROWSER_PROFILES.operator]: 18800, [BROWSER_PROFILES.view]: 18801 } as const;

export const SECRET_PROVIDER_TOKEN = "teeny_gateway_token";
export const SECRET_PROVIDER_MODEL_KEY = "teeny_model_key";
/** A SecretRef into a `singleValue` file provider (docs/gateway/config-secrets-env.md). */
const fileRef = (provider: string): { source: "file"; provider: string; id: "value" } => ({ source: "file", provider, id: "value" });

/**
 * The agents' entries as written to the config. A shell agent's exec runs with OpenClaw's own check
 * off because teeny-guardrails is the gate (agents/definitions.ts); with no plugin in the config, or one
 * not yet proven loaded, there is no gate, so exec is "deny" and a shell agent can run nothing.
 */
export function guardedEntries(agents: Record<string, AgentEntry>, guarded: boolean): Record<string, AgentEntry> {
  if (guarded) return agents;
  const out: Record<string, AgentEntry> = {};
  for (const [id, entry] of Object.entries(agents)) {
    const exec = entry.tools.exec;
    out[id] = exec && typeof exec === "object" ? { ...entry, tools: { ...entry.tools, exec: { ...(exec as Record<string, unknown>), security: "deny" } } } : entry;
  }
  return out;
}

export function guardrailsIfPresent(path: string): string | undefined {
  return existsSync(path) ? path : undefined;
}

export function buildGatewayConfig(input: GatewayConfigInput): Record<string, unknown> {
  const modelRef = input.model ? `${PROVIDER_ID}/${input.model}` : undefined;
  const loadPaths = [
    ...(input.guardrailsPath ? [input.guardrailsPath] : []),
    ...(input.cortex ? [input.cortex.path] : []),
    ...(input.lanes ? [input.lanes.path] : []),
    ...(input.captcha ? [input.captcha.path] : []),
    ...(input.camoufox ? [input.camoufox.path] : []),
  ];
  const plugins: Record<string, unknown> = {
    // schema: plugins.slots.memory "none" turns every memory plugin off (docs/tools/plugin.md). memory-core
    // would otherwise create its own agent cron job, "Memory Dreaming Promotion" (0 3 * * *), outside
    // brain/cron.toml; Teeny's memory is CortexDB, so the slot is teeny-cortexdb's when it is configured.
    slots: { memory: input.cortex ? CORTEX_PLUGIN_ID : "none" },
    // schema: plugins.allow (non-empty allowlist restricts loading), plugins.deny, plugins.load.paths
    allow: ["browser", ...(input.guardrailsPath ? [GUARDRAILS_PLUGIN_ID] : []), ...(input.cortex ? [CORTEX_PLUGIN_ID] : []), ...(input.lanes ? [LANES_PLUGIN_ID] : []), ...(input.captcha ? [CAPTCHA_PLUGIN_ID] : []), ...(input.camoufox ? [CAMOUFOX_PLUGIN_ID] : []), ...(input.otel ? [OTEL_PLUGIN_ID] : [])],
    deny: DENIED_PLUGINS,
    ...(loadPaths.length > 0 ? { load: { paths: loadPaths } } : {}),
    entries: {
      // schema: plugins.entries.<id>.enabled; plugins.entries.memory-core.config.dreaming.enabled
      // (docs/reference/memory-config.md): belt and braces over the slot.
      "memory-core": { enabled: false, config: { dreaming: { enabled: false } } },
      ...(input.guardrailsPath
        ? {
            [GUARDRAILS_PLUGIN_ID]: {
              enabled: true,
              // before_prompt_build (the mind's inbox-pass block) and agent_end (a run's record and lock) are typed
              // hooks that a non-bundled plugin may only register with this flag: without it the Gateway logs
              // "typed hook ... blocked" and never calls them, so the mind's wakes never saw the block (2026-11-28).
              // The plugin reads only the agent id from them, never the conversation.
              hooks: { allowConversationAccess: true },
              // schema: plugins.entries.<id>.config (validated by the plugin's own configSchema)
              config: { policy: input.guardrailsPolicy ?? {} },
            },
          }
        : {}),
      ...(input.cortex
        ? {
            [CORTEX_PLUGIN_ID]: {
              enabled: true,
              // before_prompt_build (recall) and agent_end (capture) read the conversation, which a non-bundled
              // plugin may only do with this flag (docs/plugins/hooks.md; `openclaw plugins inspect` diagnostics).
              hooks: { allowConversationAccess: true },
              // Nothing secret: the CortexDB key stays sealed in state/memory-engine.json.
              config: input.cortex.config,
            },
          }
        : {}),
      ...(input.lanes
        ? {
            [LANES_PLUGIN_ID]: {
              enabled: true,
              // before_model_resolve and llm_output are typed hooks a non-bundled plugin may only register with
              // this flag (see teeny-guardrails above). The plugin reads the session key and the usage counts,
              // never the prompt or the reply.
              hooks: { allowConversationAccess: true },
              config: input.lanes.config,
            },
          }
        : {}),
      // Registers one tool and no hooks, so it needs no conversation access.
      ...(input.captcha ? { [CAPTCHA_PLUGIN_ID]: { enabled: true, config: input.captcha.config } } : {}),
      // One tool and no hooks, like teeny-captcha.
      ...(input.camoufox ? { [CAMOUFOX_PLUGIN_ID]: { enabled: true, config: input.camoufox.config } } : {}),
      // schema: plugins.entries.<id>.enabled. Its own configSchema takes no keys; it reads `diagnostics.otel`.
      ...(input.otel ? { [OTEL_PLUGIN_ID]: { enabled: true } } : {}),
    },
  };

  return {
    // schema: gateway.mode / port / bind / auth.mode. The Gateway refuses to
    // start unless gateway.mode=local (docs/cli/gateway/running.md).
    gateway: {
      mode: "local",
      port: input.port,
      bind: "loopback",
      // schema: gateway.auth.token is a SecretRef surface (reference/secretref-credential-surface.md).
      auth: { mode: "token", ...(input.secretFiles ? { token: fileRef(SECRET_PROVIDER_TOKEN) } : {}) },
      controlUi: { enabled: false },
      // schema: gateway.http.endpoints.{chatCompletions,responses}.enabled
      http: { endpoints: { chatCompletions: { enabled: false }, responses: { enabled: false } } },
      // schema: gateway.reload.mode (gateway/configuration/hot-reload.md: "off" | "hybrid"). "hybrid", so the
      // running Gateway applies the core's one live write, exec opening once teeny-guardrails is proven loaded.
      // With "off" that write never applied and every shell agent stayed on "deny". The core writes exec open
      // only when nothing else changed (main.ts writeConfig), so a restart the Gateway makes itself starts on "deny".
      reload: { mode: "hybrid" },
    },
    // schema: hooks.enabled
    hooks: { enabled: false },
    // schema: update.checkOnStart
    update: { checkOnStart: false },
    // schema: discovery.mdns.mode
    discovery: { mdns: { mode: "off" } },
    // schema: telemetry.enabled
    telemetry: { enabled: false },
    // schema: diagnostics.{enabled,otel.*} (docs/gateway/opentelemetry/configuration.md). Traces only: Langfuse
    // takes no OTLP metrics or logs. Every turn is sampled (sampleRate 1), since the point is to see all of them.
    // captureContent puts prompts, replies, tool input and output, and the session id on the spans; the collector
    // and Langfuse behind it sit on a private compose network on this box, so that content never leaves it.
    ...(input.otel
      ? {
          diagnostics: {
            enabled: true,
            otel: {
              enabled: true,
              endpoint: input.otel.endpoint,
              protocol: "http/protobuf",
              serviceName: input.otel.metered ? METERED_SERVICE_NAME : "teeny",
              traces: true,
              metrics: false,
              logs: false,
              sampleRate: 1,
              captureContent: input.otel.captureContent,
            },
          },
        }
      : {}),
    plugins,
    ...(input.secretFiles
      ? {
          // schema: secrets.providers.<id> {source: "file", path, mode: "singleValue"}
          secrets: {
            providers: {
              [SECRET_PROVIDER_TOKEN]: { source: "file", path: input.secretFiles.gatewayToken, mode: "singleValue" },
              [SECRET_PROVIDER_MODEL_KEY]: { source: "file", path: input.secretFiles.modelKey, mode: "singleValue" },
            },
          },
        }
      : {}),
    // schema: browser.{enabled,headless,defaultProfile,executablePath,profiles.<name>.cdpPort}
    // (docs/tools/browser/configuration.md). The plugin pins each agent to one of these profiles.
    // The user-data dir of a managed profile cannot be set: `userDataDir` exists only for `existing-session`
    // profiles (configuration.md, "Set browser.profiles.<name>.userDataDir when an existing-session profile
    // should attach to a non-default Chromium user profile"), which attach to a running Chrome and need an
    // approval prompt. A managed profile keeps its cookies in $OPENCLAW_STATE_DIR/browser/<profile>/user-data
    // (docs/tools/browser-linux-troubleshooting.md), which is state/openclaw/browser/teeny/user-data here and
    // persists across restarts. P5 MIGRATION: with the browser stopped, copy state/browser/profile/ to
    // state/openclaw/browser/teeny/user-data/ (mode 0700, same owner) so the sign-ins OpenHuman kept carry over.
    browser: {
      enabled: true,
      headless: true,
      // schema: browser.noSandbox (docs/tools/browser-linux-troubleshooting.md). Chromium's own sandbox needs user
      // namespaces, which Docker's default seccomp profile refuses, so in the spine container every launch died with
      // "No usable sandbox!" and the browser never started. The container is the fence here, as it was for OpenHuman's
      // browser, which launched Chromium with --no-sandbox too; the guard, the deny list and the profile pin still hold.
      noSandbox: true,
      defaultProfile: BROWSER_PROFILES.operator,
      ...(input.chromePath ? { executablePath: input.chromePath } : {}),
      // schema: browser.extraArgs. OpenClaw adds --no-proxy-server only when no proxy flag is given.
      ...(input.browserExtraArgs && input.browserExtraArgs.length > 0 ? { extraArgs: input.browserExtraArgs } : {}),
      profiles: { [BROWSER_PROFILES.operator]: { cdpPort: BROWSER_CDP_PORTS.teeny }, [BROWSER_PROFILES.view]: { cdpPort: BROWSER_CDP_PORTS.view } },
    },
    // schema: models.providers.<id> {baseUrl, api, apiKey (SecretRef env), models[]}
    ...(input.modelUrl && input.model
      ? {
          models: {
            mode: "merge",
            providers: {
              [PROVIDER_ID]: {
                baseUrl: input.modelUrl,
                api: "openai-completions",
                apiKey: input.secretFiles ? fileRef(SECRET_PROVIDER_MODEL_KEY) : { source: "env", provider: "default", id: MODEL_KEY_ENV },
                models: input.models.map((m) => ({
                  id: m.id,
                  name: m.id,
                  // schema: models.providers.*.models[].contextWindow / contextTokens ("session's per-model
                  // cap"): contextTokens folds a thread at the trigger instead of at the window.
                  ...(m.contextWindow ? { contextWindow: m.contextWindow } : {}),
                  contextTokens: m.contextWindow ? Math.min(m.contextWindow, input.compactionTriggerTokens) : input.compactionTriggerTokens,
                  // schema: models.providers.*.models[].compat.supportsPromptCacheKey. It is what makes an
                  // openai-completions model eligible for contextPruning below (docs/concepts/session-pruning.md,
                  // "For a custom OpenAI-compatible provider"). The key it adds costs nothing: the meter
                  // (gateway/meter.ts) already replaces every request's prompt_cache_key with its own.
                  compat: { supportsPromptCacheKey: true },
                })),
              },
            },
          },
        }
      : {}),
    agents: {
      // schema: agents.ownership; `openclaw config validate` demands it of a multi-agent roster.
      ownership: "explicit",
      defaults: {
        ...(modelRef ? { model: { primary: modelRef } } : {}),
        workspace: input.defaultWorkspace,
        // schema: agents.defaults.systemAgent.agentId (docs/concepts/multi-agent.md)
        ...(input.systemAgentId ? { systemAgent: { agentId: input.systemAgentId } } : {}),
        // The core writes each workspace's AGENTS.md itself.
        skipBootstrap: true,
        // The built prompts run to tens of thousands of characters.
        bootstrapMaxChars: 400_000,
        bootstrapTotalMaxChars: 800_000,
        timeoutSeconds: input.agentTimeoutSecs,
        // schema: agents.defaults.compaction.{enabled,mode,keepRecentTokens}
        compaction: { enabled: true, mode: "default", keepRecentTokens: input.keepRecentTokens },
        // schema: agents.defaults.contextPruning.{mode,ttl,hardClear} (docs/concepts/session-pruning.md).
        // Old tool output is what fills a long wake: on 2026-12-03, 27 of 42 mind wakes passed the 75k
        // budget and folded, up to four times each, almost all of it file and command output read once.
        // Pruning works inside a turn, before every model call: past 30% of the window it trims each tool
        // result older than the last three assistant turns to its first and last 1,500 characters, and
        // past 50% it clears the oldest to the placeholder. The 1s ttl opens a round before every call
        // (the gate counts from the last call's start); the transcript keeps every original.
        contextPruning: {
          mode: "cache-ttl",
          ttl: CONTEXT_PRUNING_TTL,
          hardClear: { enabled: true, placeholder: CONTEXT_PRUNING_PLACEHOLDER },
        },
      },
      // schema: agents.entries.<id>
      entries: guardedEntries(input.agents, input.guardrailsPath !== undefined && input.guardrailsProven === true),
    },
    ...(input.skillDirs && input.skillDirs.length > 0 ? { skills: { load: { extraDirs: input.skillDirs } } } : {}),
    // schema: cron.skipMissedJobs (docs/gateway/config-automation.md, docs/automation/cron-jobs/managing-jobs.md):
    // recurring slots missed while the Gateway was down advance to the next
    // future one instead of replaying; late runs belong to bin/lib/catch_up.py.
    // The cron module sets the same key through the CLI at boot; the file says it first.
    cron: { skipMissedJobs: true },
    // schema: logging.file (docs/gateway/logging.md): the rolling name `openclaw-YYYY-MM-DD.log` is dated per day.
    ...(input.logFile ? { logging: { file: input.logFile } } : {}),
    // No `channels`, no `bindings` here.
  };
}
