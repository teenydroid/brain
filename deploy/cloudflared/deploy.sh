#!/usr/bin/env bash
# Uploads deploy/cloudflared/worker.js as the Worker `teeny-xhook` on Teeny's
# own Cloudflare account, bound to the VPC service that reaches xhook through
# the tunnel, and serves it on the account's workers.dev subdomain. Safe to
# run again: each run replaces the script with this checkout's copy.
#
#   deploy/cloudflared/deploy.sh          # needs secrets/cloudflared/api.env
#
# secrets/cloudflared/api.env: CF_API_EMAIL, CF_API_KEY, CF_ACCOUNT_ID, and
# CF_XHOOK_SERVICE_ID (the VPC service, deploy/README.md "The tunnel").
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
env_file="${CF_ENV_FILE:-$repo/secrets/cloudflared/api.env}"
script=teeny-xhook

set -a
# shellcheck disable=SC1090
. "$env_file"
set +a
: "${CF_API_EMAIL:?}" "${CF_API_KEY:?}" "${CF_ACCOUNT_ID:?}" "${CF_XHOOK_SERVICE_ID:?}"

api="https://api.cloudflare.com/client/v4/accounts/$CF_ACCOUNT_ID/workers"
cf() {
  curl -fsS -H "X-Auth-Email: $CF_API_EMAIL" -H "X-Auth-Key: $CF_API_KEY" "$@"
}

metadata="$(jq -nc --arg sid "$CF_XHOOK_SERVICE_ID" '{
  main_module: "worker.js",
  compatibility_date: "2025-11-01",
  bindings: [{type: "vpc_service", name: "XHOOK", service_id: $sid}],
  observability: {enabled: true}
}')"

cf -X PUT "$api/scripts/$script" \
  -F "metadata=$metadata;type=application/json" \
  -F "worker.js=@$here/worker.js;type=application/javascript+module" \
  | jq -e '.success' >/dev/null
cf -X POST "$api/scripts/$script/subdomain" -H "Content-Type: application/json" \
  -d '{"enabled": true, "previews_enabled": false}' | jq -e '.success' >/dev/null

sub="$(cf "$api/subdomain" | jq -r '.result.subdomain')"
echo "https://$script.$sub.workers.dev/api/webhooks/x"
