#!/usr/bin/env bash
set -euo pipefail

if [[ ${EUID} -ne 0 ]]; then
  echo "run as root" >&2
  exit 1
fi

repo_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)"
codex_version="${CODEX_VERSION:-0.154.0}"

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends \
  ca-certificates curl docker.io docker-compose-v2 jq nodejs npm openssh-server openssl python3

systemctl enable --now docker
getent group codex-tenants >/dev/null || groupadd --system codex-tenants

install -d -m 0755 /opt/codex /opt/codex-service/deploy /opt/codex-service/scripts
npm install --global --prefix /opt/codex "@openai/codex@${codex_version}"
ln -sfn /opt/codex/bin/codex /usr/local/bin/codex

install -m 0644 "${repo_root}/deploy/compose.yaml" /opt/codex-service/deploy/compose.yaml
install -m 0644 "${repo_root}/deploy/litellm-config.yaml" /opt/codex-service/deploy/litellm-config.yaml
install -m 0644 "${repo_root}/deploy/Caddyfile" /opt/codex-service/deploy/Caddyfile
install -m 0755 "${repo_root}/scripts/tenantctl.py" /usr/local/sbin/tenantctl
install -m 0755 "${repo_root}/scripts/smoke-test.sh" /opt/codex-service/scripts/smoke-test.sh
install -m 0644 "${repo_root}/deploy/ssh-codex-tenants.conf" /etc/ssh/sshd_config.d/60-codex-tenants.conf
install -m 0644 "${repo_root}/deploy/systemd/codex-gateway.service" /etc/systemd/system/codex-gateway.service
install -m 0644 "${repo_root}/deploy/systemd/codex-subscription-sweeper.service" /etc/systemd/system/codex-subscription-sweeper.service
install -m 0644 "${repo_root}/deploy/systemd/codex-subscription-sweeper.timer" /etc/systemd/system/codex-subscription-sweeper.timer

install -d -m 0700 /etc/codex-service /var/lib/codex-service
if [[ ! -e /var/lib/codex-service/tenants.json ]]; then
  install -m 0600 /dev/null /var/lib/codex-service/tenants.json
  printf '{"version":1,"tenants":{}}\n' >/var/lib/codex-service/tenants.json
fi

sshd -t
systemctl reload ssh
systemctl daemon-reload
systemctl enable codex-gateway.service codex-subscription-sweeper.timer

echo "Installed Codex CLI ${codex_version}."
echo "Next: run bootstrap-secrets.sh from the repository, then start codex-gateway.service."
