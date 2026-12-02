// My own model's daily page (hands/tinker fever), appended to the system prompt of the agents that wake.
import { readFileSync, statSync } from "node:fs";
import type { FeverPolicy } from "./policy.js";

/** The page for this agent's turn, read fresh each time. Fails open: no page, an old one or an unreadable one adds nothing. */
export function feverPage(
  policy: FeverPolicy | undefined,
  agentId: string | undefined,
  log: (line: string) => void = () => undefined,
  now: number = Date.now(),
): string | undefined {
  if (!policy || !agentId || !policy.agents.includes(agentId)) return undefined;
  try {
    const st = statSync(policy.file, { throwIfNoEntry: false });
    if (!st) return undefined;
    if (now - st.mtimeMs > policy.maxAgeHours * 3_600_000) {
      log(`teeny-guardrails: the fever page is over ${policy.maxAgeHours} hours old, left out for ${agentId}`);
      return undefined;
    }
    return readFileSync(policy.file, "utf8").trim().slice(0, policy.maxChars) || undefined;
  } catch (e) {
    log(`teeny-guardrails: fever page for ${agentId} failed, nothing added: ${(e as Error).message}`);
    return undefined;
  }
}
