// The browser's residential proxy, for the sites that block the box's datacenter address (Reddit
// answers every page with "You've been blocked by network security"). OpenHuman routed them with
// `[browser] upstream_proxies` (bin/lib/core_sections/automation.py); OpenClaw's managed Chrome
// launches with no proxy at all. Chrome cannot carry a proxy's user and password in a flag, so:
//
//  - the core listens on loopback (startBrowserProxy) and, for each CONNECT to a listed host on 443,
//    opens the same CONNECT through BROWSER_PROXY_URL with its credentials (Proxy-Authorization);
//    any other host, port or method is refused, so the loopback port proxies nothing else;
//  - Chrome gets a PAC (`--proxy-pac-url=data:...`, browser.extraArgs) that sends only the hosts on
//    deploy/browser-proxy-domains.txt (and their subdomains) to that port, and every other page DIRECT.
//
// BROWSER_PROXY_URL is read from secrets/spine.env the way bin/spine reads it, never put in an
// environment, a config file or a log. Without it, or without a listed host, nothing is routed.
import { readFileSync } from "node:fs";
import { createServer, type IncomingMessage, type Server } from "node:http";
import { connect, type Socket } from "node:net";
import type { AddressInfo } from "node:net";
import { join } from "node:path";

/** One value from an env file (`KEY=value`, `export KEY=value`, quotes stripped); automation.py `spine_secret`. */
export function envFileValue(text: string, name: string): string {
  let value = "";
  for (const raw of text.split("\n")) {
    let line = raw.trim();
    if (line.startsWith("export ")) line = line.slice("export ".length).trimStart();
    const eq = line.indexOf("=");
    if (eq < 0 || line.startsWith("#") || line.slice(0, eq).trim() !== name) continue;
    let rest = line.slice(eq + 1).trim();
    if (rest.length >= 2 && rest[0] === rest[rest.length - 1] && (rest[0] === '"' || rest[0] === "'")) rest = rest.slice(1, -1);
    value = rest;
  }
  return value;
}

export function spineSecret(secretsDir: string, name: string): string {
  try {
    return envFileValue(readFileSync(join(secretsDir, "spine.env"), "utf8"), name);
  } catch {
    return "";
  }
}

/** Hosts of deploy/browser-proxy-domains.txt: one per line, `#` comments, lowercased; none when unreadable. */
export function proxyDomains(root: string): string[] {
  let text: string;
  try {
    text = readFileSync(join(root, "deploy", "browser-proxy-domains.txt"), "utf8");
  } catch {
    return [];
  }
  const out: string[] = [];
  for (const raw of text.split("\n")) {
    const host = (raw.split("#", 1)[0] ?? "").trim().toLowerCase().replace(/^\.+|\.+$/g, "");
    if (host && /^[a-z0-9.-]+$/.test(host) && !out.includes(host)) out.push(host);
  }
  return out;
}

export function onList(host: string, domains: readonly string[]): boolean {
  const h = host.toLowerCase().replace(/\.$/, "");
  return domains.some((d) => h === d || h.endsWith(`.${d}`));
}

/** The PAC Chrome gets: the listed hosts to the loopback port, everything else direct. */
export function pacScript(domains: readonly string[], port: number): string {
  const tests = domains.map((d) => `host == ${JSON.stringify(d)} || dnsDomainIs(host, ${JSON.stringify(`.${d}`)})`).join(" || ");
  return `function FindProxyForURL(url, host) {\n  host = host.toLowerCase();\n  if (${tests || "false"}) return "PROXY 127.0.0.1:${port}";\n  return "DIRECT";\n}\n`;
}

export function pacArg(domains: readonly string[], port: number): string {
  return `--proxy-pac-url=data:application/x-ns-proxy-autoconfig;base64,${Buffer.from(pacScript(domains, port)).toString("base64")}`;
}

export interface Upstream {
  host: string;
  port: number;
  /** `Basic …`, or undefined for a proxy without credentials. */
  authorization?: string;
}

/** BROWSER_PROXY_URL as an upstream: http:// only (it must allow CONNECT), percent-encoded user and password. */
export function parseUpstream(raw: string): Upstream {
  let url: URL;
  try {
    url = new URL(raw);
  } catch {
    throw new Error("BROWSER_PROXY_URL is not a URL"); // never the value: it carries a password
  }
  if (url.protocol !== "http:") throw new Error("BROWSER_PROXY_URL must be an http:// proxy URL");
  if (!url.hostname) throw new Error("BROWSER_PROXY_URL has no host");
  const user = decodeURIComponent(url.username);
  const pass = decodeURIComponent(url.password);
  return {
    host: url.hostname.replace(/^\[|\]$/g, ""),
    port: url.port ? Number(url.port) : 80,
    ...(user || pass ? { authorization: `Basic ${Buffer.from(`${user}:${pass}`).toString("base64")}` } : {}),
  };
}

/** host and port of a CONNECT target (`host:port`, `[v6]:port`), or undefined. */
export function connectTarget(raw: string | undefined): { host: string; port: number } | undefined {
  const m = /^(\[[^\]]+\]|[^:]+):(\d{1,5})$/.exec(raw ?? "");
  if (!m) return undefined;
  const port = Number(m[2]);
  return port > 0 && port < 65536 ? { host: (m[1] as string).toLowerCase(), port } : undefined;
}

export interface BrowserProxy {
  port: number;
  close: () => Promise<void>;
}

const HEAD_LIMIT = 16 * 1024;

/** Opens `CONNECT target` through the upstream; resolves with the socket once it answered 200, plus any bytes after its head. */
function tunnel(up: Upstream, host: string, port: number, connectTo: typeof connect): Promise<{ socket: Socket; rest: Buffer }> {
  return new Promise((resolve, reject) => {
    const socket = connectTo({ host: up.host, port: up.port });
    let head = Buffer.alloc(0);
    const fail = (why: string): void => {
      socket.destroy();
      reject(new Error(why));
    };
    socket.setTimeout(20_000, () => fail("the upstream proxy timed out"));
    socket.once("error", () => fail("the upstream proxy could not be reached"));
    socket.once("connect", () => {
      socket.write(`CONNECT ${host}:${port} HTTP/1.1\r\nHost: ${host}:${port}\r\n${up.authorization ? `Proxy-Authorization: ${up.authorization}\r\n` : ""}\r\n`);
    });
    const onData = (chunk: Buffer): void => {
      head = Buffer.concat([head, chunk]);
      const end = head.indexOf("\r\n\r\n");
      if (end < 0) {
        if (head.length > HEAD_LIMIT) fail("the upstream proxy sent an oversized answer");
        return;
      }
      socket.off("data", onData);
      socket.setTimeout(0);
      const status = /^HTTP\/1\.[01] (\d{3})/.exec(head.subarray(0, end).toString("latin1"));
      if (status?.[1] !== "200") return fail(`the upstream proxy answered ${status?.[1] ?? "something unreadable"}`);
      socket.removeAllListeners("error");
      resolve({ socket, rest: head.subarray(end + 4) });
    };
    socket.on("data", onData);
  });
}

/** Starts the loopback proxy; `port` 0 takes a free one. */
export async function startBrowserProxy(opts: {
  upstream: Upstream;
  domains: readonly string[];
  port?: number;
  log?: (level: "info" | "warn", msg: string, fields?: Record<string, unknown>) => void;
  connectTo?: typeof connect;
}): Promise<BrowserProxy> {
  const connectTo = opts.connectTo ?? connect;
  /** Tunnels outlive the HTTP server's own connection list once upgraded; close() ends them too. */
  const open = new Set<Socket>();
  const track = (s: Socket): void => {
    open.add(s);
    s.once("close", () => open.delete(s));
  };
  const server: Server = createServer((_req, res) => {
    // Only CONNECT: the routed sites are https, and a plain request would go out unencrypted.
    res.writeHead(405, { "content-type": "text/plain" });
    res.end("only CONNECT\n");
  });
  server.on("connect", (req: IncomingMessage, client: Socket, head: Buffer) => {
    const target = connectTarget(req.url);
    track(client);
    client.on("error", () => undefined);
    if (!target || target.port !== 443 || !onList(target.host, opts.domains)) {
      client.end("HTTP/1.1 403 Forbidden\r\n\r\n");
      return;
    }
    tunnel(opts.upstream, target.host, target.port, connectTo).then(
      ({ socket, rest }) => {
        track(socket);
        socket.on("error", () => client.destroy());
        client.on("error", () => socket.destroy());
        client.write("HTTP/1.1 200 Connection Established\r\n\r\n");
        if (rest.length > 0) client.write(rest);
        if (head.length > 0) socket.write(head);
        socket.pipe(client);
        client.pipe(socket);
      },
      (e: unknown) => {
        // The host only: the upstream's address carries its user in the URL, which never reaches a log.
        opts.log?.("warn", "the browser proxy could not open a tunnel", { host: target.host, why: e instanceof Error ? e.message : String(e) });
        client.end("HTTP/1.1 502 Bad Gateway\r\n\r\n");
      },
    );
  });
  server.listen(opts.port ?? 0, "127.0.0.1");
  await new Promise<void>((resolve, reject) => {
    server.once("listening", resolve);
    server.once("error", reject);
  });
  const port = (server.address() as AddressInfo).port;
  return {
    port,
    close: () =>
      new Promise<void>((resolve) => {
        server.closeAllConnections();
        for (const s of open) s.destroy();
        server.close(() => resolve());
      }),
  };
}
