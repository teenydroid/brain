#!/usr/bin/env bash
# The Cloudflare Tunnel is a way in from the internet to X's webhook
# (deploy/cloudflared/config.yml, worker.js, the `tunnel` service in
# deploy/compose.yaml). Its whole safety is in a few facts, and any of them
# can drift in a harmless-looking edit: the tunnel routes no public hostname,
# the Worker forwards X's webhook path alone, xhook sits at the address the
# VPC service names, and the tunnel shares a network with xhook alone, so the
# spine, cortexdb and the Gateway are out of its reach.
#
#   bin/test/tunnel_test.sh
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"

python3 -I - "$repo" <<'PY'
import os, re, sys

import yaml

repo = sys.argv[1]
failures = []


def fail(msg):
    failures.append(msg)


config = yaml.safe_load(open(os.path.join(repo, "deploy/cloudflared/config.yml")))
compose = yaml.safe_load(open(os.path.join(repo, "deploy/compose.yaml")))
services = compose["services"]
rules = config.get("ingress") or []

# No public hostname: X reaches xhook through the Worker and the VPC service
# (private routing), so ingress is the catch-all 404 alone. A rule routing
# anything (a hostname, a path, a service) would be a second way in.
if rules != [{"service": "http_status:404"}]:
    fail(f"ingress must be the catch-all `service: http_status:404` alone, not {rules}")
if (config.get("warp-routing") or {}).get("enabled") is not True:
    fail("warp-routing must be enabled: the Workers VPC service reaches xhook through it")

# The address the VPC service names: xhook's, fixed on `edge`.
XHOOK_IP = "10.231.42.10"
nets = (services.get("xhook") or {}).get("networks") or {}
if not isinstance(nets, dict) or (nets.get("edge") or {}).get("ipv4_address") != XHOOK_IP:
    fail(f"xhook must sit at {XHOOK_IP} on `edge`, the address the VPC service names")
edge = (compose.get("networks") or {}).get("edge") or {}
subnets = [c.get("subnet") for c in ((edge.get("ipam") or {}).get("config") or [])]
if subnets != ["10.231.42.0/28"]:
    fail(f"`edge` must be the fixed subnet 10.231.42.0/28, not {subnets}")

# The Worker forwards X's webhook path alone.
worker = open(os.path.join(repo, "deploy/cloudflared/worker.js")).read()
if 'const PATH = "/api/webhooks/x"' not in worker or "url.pathname !== PATH" not in worker:
    fail("worker.js must refuse every path but /api/webhooks/x")

# Networks: the tunnel is on `edge` only, and `edge` holds tunnel, xhook and web alone.
def networks(name):
    svc = services.get(name) or {}
    nets = svc.get("networks")
    if nets is None:
        return ["default"] if "network_mode" not in svc else [svc["network_mode"]]
    return list(nets)  # a list, or the keys of a mapping

if "tunnel" not in services:
    fail("compose has no `tunnel` service")
else:
    if networks("tunnel") != ["edge"]:
        fail(f"the tunnel must be on `edge` only, not {networks('tunnel')}")
    if services["tunnel"].get("ports"):
        fail("the tunnel publishes a port: it only dials out")
on_edge = sorted(n for n in services if "edge" in networks(n))
if on_edge != ["tunnel", "xhook"]:
    fail(f"`edge` must hold tunnel and xhook alone, not {on_edge}")
if "default" in networks("xhook"):
    fail("xhook is on `default`, where cortexdb and the spine are")

if failures:
    for f in failures:
        print(f"FAIL: {f}")
    sys.exit(1)
print("ok: the tunnel carries X's webhook path to xhook, nothing else")
PY
