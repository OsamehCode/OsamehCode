#!/usr/bin/env bash
# Restart the local LiteLLM gateway (run this after a Codespace restart).
set -euo pipefail
cd "$(dirname "$0")"
docker compose -f compose.local.yaml up -d
echo "Gateway starting on http://127.0.0.1:4000 (wait ~20s, then run: codex)"
