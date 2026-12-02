// The teeny-camoufox plugin's config: the operator's second browser, Camoufox (a hardened Firefox), for sites that
// refuse OpenClaw's Chromium as a bot. The image installs it (Dockerfile: /opt/camoufox, TEENY_CAMOUFOX_PYTHON and
// TEENY_CAMOUFOX_PATH, and TEENY_CAMOUFOX_GEOIP for its GeoIP database); without that install there is no plugin
// and no tool.
//   TEENY_CAMOUFOX=0          turns it off;
//   TEENY_CAMOUFOX_PROXY=0    keeps it off the residential proxy even when BROWSER_PROXY_URL is set.
// With BROWSER_PROXY_URL in secrets/spine.env, every page Camoufox opens goes through that proxy (not only the hosts
// on deploy/browser-proxy-domains.txt, as Chromium's do): Camoufox is the browser for the sites that block this box.
// The URL carries the proxy's password, so it reaches the driver only as a 0600 file, never the config or argv.
// The fences (deny list, keychain, pictures) and the captcha settings are the same as the operator's Chromium.
import { chmodSync, existsSync, mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { AgentDef } from "../agents/definitions.js";

type Env = Readonly<Record<string, string | undefined>>;

export const CAMOUFOX_PYTHON = "/opt/camoufox/bin/python";
export const CAMOUFOX_TOOL = "camoufox";

export interface CamoufoxInput {
  defs: readonly AgentDef[];
  env: Env;
  root: string;
  stateDir: string;
  openclawDir: string;
  /** BROWSER_PROXY_URL from secrets/spine.env, or undefined. */
  proxyUrl: string | undefined;
  /** teeny-captcha's config (browser/captcha.ts), whose solver settings Camoufox's captcha step shares. */
  captcha?: Record<string, unknown>;
  /** Tests: whether a path exists. */
  exists?: (path: string) => boolean;
}

const off = (v: string | undefined): boolean => /^(0|false|no|off)$/i.test((v ?? "").trim());

export function camoufoxProxyFile(openclawDir: string): string {
  return join(openclawDir, "camoufox-proxy");
}

/** The plugin's config, or undefined when Camoufox is off or not installed. Writes the proxy file either way it runs. */
export function buildCamoufoxPluginConfig(input: CamoufoxInput): Record<string, unknown> | undefined {
  const { env } = input;
  const exists = input.exists ?? existsSync;
  if (off(env.TEENY_CAMOUFOX)) return undefined;
  const python = (env.TEENY_CAMOUFOX_PYTHON ?? "").trim() || CAMOUFOX_PYTHON;
  if (!exists(python)) return undefined;
  const proxyFile = camoufoxProxyFile(input.openclawDir);
  const proxy = !off(env.TEENY_CAMOUFOX_PROXY) && input.proxyUrl ? input.proxyUrl : "unset";
  writeFileSync(proxyFile, `${proxy}\n`, { mode: 0o600 });
  chmodSync(proxyFile, 0o600);
  const profileDir = join(input.stateDir, "camoufox", "profile");
  mkdirSync(profileDir, { recursive: true, mode: 0o700 });
  const executablePath = (env.TEENY_CAMOUFOX_PATH ?? "").trim();
  const geoipDb = (env.TEENY_CAMOUFOX_GEOIP ?? "").trim();
  const keychainFill = join(input.root, "bin", "keychain-fill");
  const pictures = env.TEENY_BROWSER_PICTURES;
  const c = input.captcha;
  return {
    agents: input.defs.filter((d) => d.tools.includes(CAMOUFOX_TOOL)).map((d) => d.id),
    python,
    profileDir,
    // The same lists as teeny-guardrails (agents/guardrails.ts buildGuardrailsPolicy).
    denyFile: env.OPENHUMAN_BROWSER_DENY_FILE || join(input.root, "deploy", "browser-deny.txt"),
    headless: true,
    ...(executablePath && exists(executablePath) ? { executablePath } : {}),
    ...(geoipDb && exists(geoipDb) ? { geoipDb } : {}),
    proxyFile,
    ...(exists(keychainFill) ? { keychainFill } : {}),
    ...(pictures && pictures.startsWith("/") ? { picturesDir: pictures } : {}),
    picturesKeep: 24,
    ...(c ? { captcha: { enabled: c.enabled === true, provider: c.provider, model: c.model, ...(typeof c.keyFile === "string" ? { keyFile: c.keyFile } : {}), maxAttempts: c.maxAttempts } } : {}),
  };
}
