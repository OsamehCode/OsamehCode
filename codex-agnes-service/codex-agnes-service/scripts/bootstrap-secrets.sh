#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
  echo "run as root" >&2
  exit 1
fi
if [[ $# -ne 2 ]]; then
  echo "usage: $0 API_DOMAIN ACME_EMAIL" >&2
  exit 2
fi

install -d -m 0700 /etc/codex-service
umask 077
read -r -s -p "Agnes upstream API key: " agnes_key
printf '\n'
if [[ -z ${agnes_key} ]]; then
  echo "Agnes key cannot be empty" >&2
  exit 2
fi

litellm_key="sk-$(openssl rand -hex 32)"
postgres_password="$(openssl rand -hex 24)"
secrets_tmp="$(mktemp /etc/codex-service/secrets.env.XXXXXX)"
trap 'rm -f -- "${secrets_tmp}"' EXIT

{
  printf 'API_DOMAIN=%s\n' "$1"
  printf 'ACME_EMAIL=%s\n' "$2"
  printf 'AGNES_UPSTREAM_BASE_URL=https://apihub.agnes-ai.com/v1\n'
  printf 'AGNES_UPSTREAM_API_KEY=%s\n' "${agnes_key}"
  printf 'LITELLM_MASTER_KEY=%s\n' "${litellm_key}"
  printf 'POSTGRES_PASSWORD=%s\n' "${postgres_password}"
} >"${secrets_tmp}"

chmod 0600 "${secrets_tmp}"
chown root:root "${secrets_tmp}"
mv -f -- "${secrets_tmp}" /etc/codex-service/secrets.env
trap - EXIT
echo "wrote /etc/codex-service/secrets.env (root:root 0600)"

