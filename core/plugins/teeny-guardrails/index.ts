// teeny-guardrails: Teeny's fences on the OpenClaw Gateway, as one local plugin.
//
// Hooks used (docs/plugins/hooks/tool-policy.md, docs/plugins/hooks/reference.md,
// docs/plugins/hooks/prompt-and-session.md in the pinned openclaw package):
//   before_tool_call      block / rewrite `params` of every tool call. A thrown
//                         error or a timeout blocks the call (reference.md,
//                         "On thrown error or timeout: Block the run, tool call").
//   tool_result_persist   synchronous; masks a typed keychain password.
//   after_tool_call       observation only; feeds the screenshot sink. It is
//                         never used to enforce anything.
// Memory recall is not here: it is the teeny-cortexdb plugin's (plugins.slots.memory), so it
// happens once. The memory tools it registers are judged here like every other tool.
// A policy that fails to parse blocks every tool call: the plugin refuses when
// it cannot tell what it should allow.
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname } from "node:path";
import { definePluginEntry } from "openclaw/plugin-sdk/plugin-entry";
import { keepPagePicture, maskSecrets, PICTURED_ACTIONS, picturePaths, savePicture } from "./browser.js";
import { Guardrails, type TurnEnd } from "./guard.js";
import { parsePolicy } from "./policy.js";
import { threadContext, wakeContext } from "./wake.js";

export const PLUGIN_ID = "teeny-guardrails";

/**
 * Ask the Gateway to stop, and do not wait for it. `chat.abort` cancels the chat run
 * (docs/plugins/sdk-runtime/gateway-and-nodes.md: `{ sessionKey, runId? }`). `sessions.abort`
 * ends the session (`{ key, runId? }`). `api.runtime.gateway.request` is the plugin runtime's
 * dispatch. A promise that rejects, or a call that throws, means the host did not take the stop.
 */
function gatewayStop(
  api: { runtime?: { gateway?: { request?: (method: string, params?: Record<string, unknown>) => Promise<unknown> } }; logger: { warn: (line: string) => void } },
  method: "chat.abort" | "sessions.abort",
  turn: TurnEnd,
): boolean | Promise<boolean> {
  const gateway = api.runtime?.gateway;
  if (!gateway || typeof gateway.request !== "function") return false;
  const params: Record<string, unknown> = {};
  if (method === "chat.abort") {
    if (!turn.sessionKey) return turn.runId ? gatewayStop(api, "sessions.abort", turn) : false;
    params.sessionKey = turn.sessionKey;
    if (turn.runId) params.runId = turn.runId;
  } else if (turn.sessionKey) {
    params.key = turn.sessionKey;
    if (turn.runId) params.runId = turn.runId;
  } else if (turn.runId) {
    params.runId = turn.runId;
  } else {
    return false;
  }
  try {
    return gateway.request(method, params).then(
      () => true,
      (err: unknown) => {
        api.logger.warn(`teeny-guardrails: could not ${method}: ${err instanceof Error ? err.message : String(err)}`);
        return false;
      },
    );
  } catch (err) {
    api.logger.warn(`teeny-guardrails: could not ${method}: ${err instanceof Error ? err.message : String(err)}`);
    return false;
  }
}

export default definePluginEntry({
  id: PLUGIN_ID,
  name: "Teeny guardrails",
  description: "Teeny's fences on every tool call: workspace jail, exec allowlist, browser deny list, keychain fill, screenshot sink, tool-call budget and the memory tools' gate.",
  register(api) {
    let guard: Guardrails | undefined;
    let problem: string | undefined;
    try {
      guard = new Guardrails(parsePolicy(api.pluginConfig), {
        // a loop aborts the chat run. when the host cannot take that, the next refusal ends the session.
        abortTurn: (turn) => gatewayStop(api, "chat.abort", turn),
        endSession: (turn) => gatewayStop(api, "sessions.abort", turn),
      });
    } catch (e) {
      problem = (e as Error).message;
      api.logger.error(`teeny-guardrails: ${problem}; every tool call will be blocked`);
    }

    // The highest priority runs first (hooks/reference.md): nothing may rewrite a call before the guard has judged it.
    api.on(
      "before_tool_call",
      async (event, ctx) => {
        if (!guard) return { block: true, blockReason: `teeny-guardrails: no usable policy (${problem})` };
        const decision = await guard.beforeToolCall(
          { toolName: event.toolName, params: (event.params ?? {}) as Record<string, unknown>, ...(event.runId ? { runId: event.runId } : {}) },
          { ...(ctx.agentId ? { agentId: ctx.agentId } : {}), ...(ctx.sessionKey ? { sessionKey: ctx.sessionKey } : {}), ...(ctx.runId ? { runId: ctx.runId } : {}) },
        );
        return decision;
      },
      { priority: 1000 },
    );

    api.on(
      "tool_result_persist",
      (event) => {
        const secrets = guard?.browserState.secrets;
        if (!secrets || secrets.size === 0) return undefined;
        return { message: maskSecrets(event.message, secrets) };
      },
      { priority: 1000 },
    );

    api.on(
      "after_tool_call",
      (event, ctx) => {
        const tool = event.toolName.toLowerCase();
        // A native playbook's hand that refused (exit 2) gives its day's reservation back (native.ts). Observation
        // only: the count and the lock are taken in before_tool_call, and a lost hook leaves the count where it was.
        if (tool === "exec") {
          const runId = event.runId ?? ctx.runId;
          guard?.observe({ toolName: event.toolName, params: (event.params ?? {}) as Record<string, unknown>, result: event.result }, { ...(ctx.agentId ? { agentId: ctx.agentId } : {}), ...(ctx.sessionKey ? { sessionKey: ctx.sessionKey } : {}), ...(runId ? { runId } : {}) });
          return;
        }
        const policy = guard?.policy;
        if (!policy?.picturesDir || tool !== "browser" || !guard) return;
        const params = (event.params ?? {}) as { action?: unknown; targetId?: unknown; request?: { targetId?: unknown } };
        // The operator's browser: a picture of the page after each open and each act, taken here, as OpenHuman's
        // browser did. Detached, so the agent's next step never waits for it; never of a page a password was typed into.
        const profile = ctx.agentId ? policy.agents[ctx.agentId]?.browser?.profile : undefined;
        const cdpUrl = profile ? policy.pictureCdp?.[profile] : undefined;
        if (cdpUrl) {
          if (typeof params.action !== "string" || !PICTURED_ACTIONS.includes(params.action)) return;
          const target = typeof params.targetId === "string" ? params.targetId : typeof params.request?.targetId === "string" ? params.request.targetId : undefined;
          const tabs = policy.openclaw && profile ? { ...policy.openclaw, profile } : undefined;
          void keepPagePicture({ cdpUrl, targetId: target, dir: policy.picturesDir, keep: policy.picturesKeep, state: guard.browserState, denyFile: policy.browserDenyFile, ...(tabs ? { tabs } : {}) }).catch((e: unknown) => {
            api.logger.debug?.(`teeny-guardrails: no picture of the page: ${e instanceof Error ? e.message : String(e)}`);
          });
          return;
        }
        if (params.action !== "screenshot") return;
        // Never keep a picture of a page a password was just typed into.
        if (guard.browserState.secrets.size > 0) return;
        for (const path of picturePaths(event.result)) {
          try {
            savePicture(policy.picturesDir, path, policy.picturesKeep);
          } catch (e) {
            api.logger.warn(`teeny-guardrails: could not keep a browser picture: ${(e as Error).message}`);
          }
        }
      },
      { matcher: ["browser", "exec"] },
    );

    api.on("before_prompt_build", async (_event, ctx) => {
      const queue = await wakeContext(guard?.policy.wakeContext, ctx.agentId, undefined, (line) => api.logger.info(line));
      if (queue) guard?.blockGiven({ ...(ctx.agentId ? { agentId: ctx.agentId } : {}), ...(ctx.sessionKey ? { sessionKey: ctx.sessionKey } : {}), ...(ctx.runId ? { runId: ctx.runId } : {}) });
      // An X reply turn: the thread it is in, from the ledgers (bin/x-thread), keyed on the session's conversation.
      const thread = queue ? undefined : await threadContext(guard?.policy.threadContext, ctx.agentId, ctx.sessionKey, undefined, (line) => api.logger.info(line));
      const block = queue ?? thread;
      return block ? { prependContext: block } : undefined;
    });

    // The run is over: its lock is released and its record written (native.ts).
    api.on("agent_end", (event, ctx) => {
      guard?.runEnded(event, { ...(ctx.agentId ? { agentId: ctx.agentId } : {}), ...(ctx.sessionKey ? { sessionKey: ctx.sessionKey } : {}), ...(ctx.runId ? { runId: ctx.runId } : {}) });
    });

    // Last: the hooks above are registered. The core's supervisor stops a Gateway that has not written this
    // (an agent's exec runs with OpenClaw's own check off, so a Gateway without the gate must not serve).
    // Not written when the policy is unusable: that Gateway blocks every call, and says so above.
    // Only in the Gateway's own "full" load (docs/plugins/sdk-entrypoints/registration-mode.md): the CLI
    // (cron_list, seed-cron, security audit) loads plugins in other modes and must not vouch for a Gateway.
    // The pid lets the supervisor check that the file is its own child's.
    const ready = api.registrationMode === "full" ? guard?.policy.readyFile : undefined;
    if (ready) {
      try {
        mkdirSync(dirname(ready), { recursive: true, mode: 0o700 });
        writeFileSync(ready, `${JSON.stringify({ pid: process.pid, at: new Date().toISOString() })}\n`, { mode: 0o600 });
      } catch (e) {
        api.logger.error(`teeny-guardrails: could not write ${ready}: ${(e as Error).message}`);
      }
    }
  },
});
