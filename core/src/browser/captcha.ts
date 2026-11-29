// The teeny-captcha plugin's config, and the Jev key file it reads. The posture is OpenHuman's
// (bin/lib/core_sections/automation.py `computer_section`):
//   TEENY_CAPTCHA_SOLVER=0          turns the solver off;
//   TEENY_CAPTCHA_PROVIDER          surplus (the default) or type_safe ("typesafe" is read as type_safe);
//   TEENY_CAPTCHA_MODEL             another Jev model (default jev-1.14 on Surplus, jev-preview on TypeSafe);
//   TEENY_CAPTCHA_ATTEMPTS          image challenges per try, 1 to 10 (default 3).
// The key is the core's sealed credential `provider:surplus` or `provider:typesafe`, which bin/spine
// stores from SURPLUS_API_KEY / TYPESAFE_API_KEY in secrets/spine.env at every boot. With no provider
// named, the one whose key is stored is used (Surplus first). The key reaches the Gateway only as a
// 0600 file in state/openclaw, like the model key: never its environment, never the config.
import { chmodSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { AgentDef } from "../agents/definitions.js";
import { openclawCommand } from "../gateway/cli.js";
import { BROWSER_CDP_PORTS, BROWSER_PROFILES } from "../gateway/config.js";

type Env = Readonly<Record<string, string | undefined>>;
export type CaptchaProvider = "surplus" | "type_safe";

export const CAPTCHA_MODELS: Record<CaptchaProvider, string> = { surplus: "jev-1.14", type_safe: "jev-preview" };
export const CAPTCHA_ATTEMPTS = 3;
const CREDENTIAL: Record<CaptchaProvider, string> = { surplus: "provider:surplus", type_safe: "provider:typesafe" };

export interface CaptchaInput {
  defs: readonly AgentDef[];
  env: Env;
  openclawDir: string;
  /** The core's sealed credential store: the plaintext token for a provider id, or undefined. */
  credential: (provider: string) => string | undefined;
}

const off = (v: string | undefined): boolean => /^(0|false|no|off)$/i.test((v ?? "").trim());

export function captchaProvider(env: Env, has: (p: CaptchaProvider) => boolean): CaptchaProvider {
  const named = (env.TEENY_CAPTCHA_PROVIDER ?? "").trim().toLowerCase().replace("typesafe", "type_safe");
  if (named === "surplus" || named === "type_safe") return named;
  if (!has("surplus") && has("type_safe")) return "type_safe";
  return "surplus";
}

export function captchaKeyFile(openclawDir: string): string {
  return join(openclawDir, "captcha.key");
}

/**
 * Writes the key file and returns the plugin's config. The agents are the ones whose definition names the
 * `captcha` tool; the guard still refuses it to any agent without the operator's browser.
 */
export function buildCaptchaPluginConfig(input: CaptchaInput): Record<string, unknown> {
  const safe = (p: CaptchaProvider): string | undefined => {
    try {
      return input.credential(CREDENTIAL[p]) || undefined;
    } catch {
      return undefined; // no master key, or a credential that will not open: no key
    }
  };
  const provider = captchaProvider(input.env, (p) => safe(p) !== undefined);
  const keyFile = captchaKeyFile(input.openclawDir);
  writeFileSync(keyFile, `${safe(provider) ?? "unset"}\n`, { mode: 0o600 });
  chmodSync(keyFile, 0o600);
  const attempts = Number.parseInt(input.env.TEENY_CAPTCHA_ATTEMPTS ?? "", 10);
  return {
    agents: input.defs.filter((d) => d.tools.includes("captcha")).map((d) => d.id),
    cdpUrl: `http://127.0.0.1:${BROWSER_CDP_PORTS[BROWSER_PROFILES.operator]}`,
    enabled: !off(input.env.TEENY_CAPTCHA_SOLVER),
    provider,
    model: (input.env.TEENY_CAPTCHA_MODEL ?? "").trim() || CAPTCHA_MODELS[provider],
    keyFile,
    maxAttempts: Number.isInteger(attempts) && attempts >= 1 ? Math.min(attempts, 10) : CAPTCHA_ATTEMPTS,
    // The agent names a tab by OpenClaw's alias (`t1`); the plugin reads it through the Gateway's own tab list.
    tabs: { ...openclawCommand(input.env), profile: BROWSER_PROFILES.operator },
  };
}
