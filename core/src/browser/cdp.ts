// A small Chrome DevTools Protocol client for the Gateway's own managed browser, used by the
// teeny-captcha plugin (to look at a captcha and press it) and by teeny-guardrails (to keep a
// picture of the page after the operator acts). Nothing here opens a page or picks a profile:
// it speaks only to a loopback CDP endpoint the core configured (gateway/config.ts, cdpPort),
// and only to a tab that is already open there.
//
// Node's own WebSocket (global since Node 22) carries it; no dependency.

import { execFile } from "node:child_process";

export interface CdpTarget {
  id: string;
  type: string;
  url: string;
  webSocketDebuggerUrl?: string;
}

const LOOPBACK = new Set(["127.0.0.1", "localhost", "[::1]", "::1"]);

/** Only a loopback endpoint: the managed browser listens on 127.0.0.1, and nothing else may be driven from here. */
export function loopbackOnly(raw: string): URL {
  const url = new URL(raw);
  if (!LOOPBACK.has(url.hostname)) throw new Error(`${url.hostname} is not a loopback CDP endpoint`);
  return url;
}

/** The tabs the browser has open (`/json/list`), pages only. */
export async function listTargets(cdpUrl: string, fetchImpl: typeof fetch = fetch, timeoutMs = 5000): Promise<CdpTarget[]> {
  const base = loopbackOnly(cdpUrl);
  const res = await fetchImpl(new URL("/json/list", base), { signal: AbortSignal.timeout(timeoutMs) });
  if (!res.ok) throw new Error(`the browser answered ${res.status} for its tab list`);
  const doc = (await res.json()) as unknown;
  if (!Array.isArray(doc)) throw new Error("the browser's tab list is not a list");
  return doc
    .filter((t): t is CdpTarget => !!t && typeof t === "object" && typeof (t as CdpTarget).id === "string" && typeof (t as CdpTarget).url === "string")
    .filter((t) => t.type === "page");
}

/**
 * The tab a call names, or the only tab when it names none. OpenClaw's targetId is the CDP target id; a prefix of
 * at least six characters is accepted, as the browser tool itself accepts one.
 */
export function pickTarget(targets: readonly CdpTarget[], targetId: string | undefined): CdpTarget {
  const found = targetId ? targets.filter((t) => t.id === targetId || (targetId.length >= 6 && t.id.startsWith(targetId))) : [...targets];
  if (found.length !== 1) throw new Error(found.length === 0 ? "the browser lists no such tab" : "more than one tab is open: name the tab (targetId)");
  return found[0] as CdpTarget;
}

/** One CDP connection to one tab. Every command has a deadline; a closed socket fails what is pending. */
export class CdpSession {
  private next = 1;
  private readonly pending = new Map<number, { resolve: (v: unknown) => void; reject: (e: Error) => void; timer: NodeJS.Timeout }>();

  private constructor(private readonly ws: WebSocket, private readonly timeoutMs: number) {
    ws.addEventListener("message", (ev) => {
      let msg: { id?: number; result?: unknown; error?: { message?: string } };
      try {
        msg = JSON.parse(typeof ev.data === "string" ? ev.data : Buffer.from(ev.data as ArrayBuffer).toString("utf8")) as typeof msg;
      } catch {
        return;
      }
      if (typeof msg.id !== "number") return; // an event; nothing here listens to events
      const p = this.pending.get(msg.id);
      if (!p) return;
      this.pending.delete(msg.id);
      clearTimeout(p.timer);
      if (msg.error) p.reject(new Error(msg.error.message ?? "CDP error"));
      else p.resolve(msg.result);
    });
    ws.addEventListener("close", () => this.failAll(new Error("the browser closed the connection")));
  }

  static async open(wsUrl: string, timeoutMs = 10_000): Promise<CdpSession> {
    loopbackOnly(wsUrl);
    const ws = new WebSocket(wsUrl);
    await new Promise<void>((resolve, reject) => {
      const timer = setTimeout(() => {
        reject(new Error("the browser did not accept a connection in time"));
        try {
          ws.close();
        } catch {
          /* already closed */
        }
      }, timeoutMs);
      ws.addEventListener("open", () => {
        clearTimeout(timer);
        resolve();
      });
      ws.addEventListener("error", () => {
        clearTimeout(timer);
        reject(new Error("the browser refused the connection"));
      });
    });
    return new CdpSession(ws, timeoutMs);
  }

  /** Opens a session on the tab `targetId` names (or the only tab) of the browser at `cdpUrl`. */
  static async forTab(cdpUrl: string, targetId: string | undefined, fetchImpl: typeof fetch = fetch): Promise<{ session: CdpSession; target: CdpTarget }> {
    const target = pickTarget(await listTargets(cdpUrl, fetchImpl), targetId);
    if (!target.webSocketDebuggerUrl) throw new Error("the tab has no debugger address (another client holds it)");
    return { session: await CdpSession.open(target.webSocketDebuggerUrl), target };
  }

  send<T = unknown>(method: string, params: Record<string, unknown> = {}): Promise<T> {
    const id = this.next++;
    return new Promise<T>((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        reject(new Error(`${method} timed out`));
      }, this.timeoutMs);
      this.pending.set(id, { resolve: resolve as (v: unknown) => void, reject, timer });
      try {
        this.ws.send(JSON.stringify({ id, method, params }));
      } catch (e) {
        this.pending.delete(id);
        clearTimeout(timer);
        reject(e instanceof Error ? e : new Error(String(e)));
      }
    });
  }

  close(): void {
    this.failAll(new Error("closed"));
    try {
      this.ws.close();
    } catch {
      /* already closed */
    }
  }

  private failAll(e: Error): void {
    for (const [id, p] of this.pending) {
      clearTimeout(p.timer);
      p.reject(e);
      this.pending.delete(id);
    }
  }
}

/** A box in viewport CSS pixels. */
export interface Rect {
  x: number;
  y: number;
  width: number;
  height: number;
}

/** A PNG of one part of the viewport (base64, no `data:` prefix). */
export async function capturePng(session: CdpSession, clip?: Rect & { scale?: number }): Promise<string> {
  const r = await session.send<{ data?: string }>("Page.captureScreenshot", {
    format: "png",
    captureBeyondViewport: false,
    ...(clip ? { clip: { x: clip.x, y: clip.y, width: clip.width, height: clip.height, scale: clip.scale ?? 1 } } : {}),
  });
  if (typeof r?.data !== "string" || r.data === "") throw new Error("the browser returned no picture");
  return r.data;
}

/** A trusted press at a viewport point: move there, press, release (what a person's click is). */
export async function pressPoint(session: CdpSession, x: number, y: number): Promise<void> {
  await session.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y });
  await session.send("Input.dispatchMouseEvent", { type: "mousePressed", x, y, button: "left", clickCount: 1 });
  await session.send("Input.dispatchMouseEvent", { type: "mouseReleased", x, y, button: "left", clickCount: 1 });
}

/** Evaluates a fixed script in the tab's top document and returns its value. */
export async function evaluate<T = unknown>(session: CdpSession, expression: string): Promise<T> {
  const r = await session.send<{ result?: { value?: T }; exceptionDetails?: { text?: string } }>("Runtime.evaluate", { expression, returnByValue: true, awaitPromise: false });
  if (r?.exceptionDetails) throw new Error(`the page script failed: ${r.exceptionDetails.text ?? "exception"}`);
  return r?.result?.value as T;
}

/** The CDP id of the tab `ref` names in `openclaw browser --json tabs` output (its tabId, label or id), if one does. */
export function aliasTarget(doc: unknown, ref: string): string | undefined {
  if (Array.isArray(doc)) {
    for (const v of doc) {
      const id = aliasTarget(v, ref);
      if (id) return id;
    }
  } else if (doc && typeof doc === "object") {
    const o = doc as Record<string, unknown>;
    if (typeof o.targetId === "string" && o.targetId && ["targetId", "tabId", "label", "suggestedTargetId", "id"].some((k) => o[k] === ref)) return o.targetId;
    for (const v of Object.values(o)) {
      const id = aliasTarget(v, ref);
      if (id) return id;
    }
  }
  return undefined;
}

/** How to ask the Gateway's browser for its tab list: `openclaw browser --json --browser-profile <profile> tabs`. */
export interface TabLister {
  cmd: string;
  args: string[];
  profile: string;
}

/**
 * A tab reference as its CDP id: as given when the browser's CDP list knows it, else through the Gateway's own alias
 * (`t1`, a label), which is what an agent is shown. Unresolved, it comes back as given, and pickTarget refuses it.
 */
export async function resolveTabRef(cdpUrl: string, ref: string | undefined, tabs: TabLister | undefined): Promise<string | undefined> {
  if (!ref || !tabs) return ref;
  const known = await listTargets(cdpUrl).catch(() => []);
  if (known.some((t) => t.id === ref || (ref.length >= 6 && t.id.startsWith(ref)))) return ref;
  return new Promise((resolve) => {
    execFile(tabs.cmd, [...tabs.args, "browser", "--json", "--browser-profile", tabs.profile, "tabs"], { timeout: 10_000, maxBuffer: 1024 * 1024, env: process.env }, (err, stdout) => {
      if (err) return resolve(ref);
      try {
        resolve(aliasTarget(JSON.parse(stdout), ref) ?? ref);
      } catch {
        resolve(ref);
      }
    });
  });
}
