// X's webhook on Teeny's own Cloudflare account: the Worker `teeny-xhook`
// on workers.dev, which hands each delivery to xhook through the Cloudflare
// Tunnel (deploy/cloudflared/config.yml) by a Workers VPC binding. No domain:
// the Worker's workers.dev address is the public name, and the tunnel has
// none of its own.
//
// It forwards X's webhook path and nothing else. The VPC service (`XHOOK`)
// is fixed to xhook's address on the `edge` network and port 3110, so the
// URL fetched below only sets the Host header; the path is the one xhook
// answers (hands/lib/teeny_hands/x/webhook.py, PATHS). The body goes through
// byte for byte, because xhook checks X's signature over exactly those bytes.
//
// deploy/cloudflared/deploy.sh uploads it.

const PATH = "/api/webhooks/x"

export default {
  async fetch(request, env) {
    const url = new URL(request.url)
    if (url.pathname !== PATH) return new Response("not found\n", { status: 404 })
    if (request.method !== "GET" && request.method !== "POST") {
      return new Response("method not allowed\n", { status: 405, headers: { allow: "GET, POST" } })
    }
    const headers = new Headers()
    for (const name of ["content-type", "x-twitter-webhooks-signature", "user-agent"]) {
      const value = request.headers.get(name)
      if (value !== null) headers.set(name, value)
    }
    const body = request.method === "POST" ? await request.arrayBuffer() : undefined
    try {
      return await env.XHOOK.fetch(`http://xhook${PATH}${url.search}`, { method: request.method, headers, body })
    } catch {
      // The tunnel or xhook is down: X retries what it does not see acknowledged.
      return new Response("unavailable\n", { status: 503 })
    }
  },
}
