#!/usr/bin/env bash
set -euo pipefail

if [[ $# -ne 2 ]]; then
  echo "usage: $0 https://API-DOMAIN TENANT_VIRTUAL_KEY" >&2
  exit 2
fi

base_url="${1%/}"
response="$(curl --fail-with-body --silent --show-error \
  --connect-timeout 10 --max-time 180 \
  -H "Authorization: Bearer $2" \
  -H 'Content-Type: application/json' \
  -d '{"model":"agnes-2.5-flash","input":"Reply with exactly: AGNES_OK","stream":false,"max_output_tokens":32}' \
  "${base_url}/v1/responses")"

jq -e '.object == "response" and (.output | type == "array")' <<<"${response}" >/dev/null
echo "Responses adapter is healthy."

