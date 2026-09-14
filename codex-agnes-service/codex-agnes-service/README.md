# Codex + Agnes multi-tenant service

Production-oriented reference implementation for selling isolated SSH access to
Codex CLI backed exclusively by `agnes-2.5-flash`.

The Persian deployment and operations guide is in [docs/README.fa.md](docs/README.fa.md).

> Important: Agnes exposes `agnes-2.5-flash` through Chat Completions, while
> current Codex uses the Responses API. This project puts LiteLLM between Codex
> and Agnes and explicitly enables its Responses-to-Chat-Completions bridge.

## Repository layout

- `deploy/compose.yaml`: private LiteLLM/PostgreSQL network plus public Caddy edge
- `deploy/litellm-config.yaml`: one-model allow-list and protocol adapter
- `scripts/install-host.sh`: Ubuntu 24.04 host bootstrap
- `scripts/bootstrap-secrets.sh`: root-only secret file generator
- `scripts/tenantctl.py`: subscription and Linux-account lifecycle CLI
- `scripts/smoke-test.sh`: end-to-end Responses API check
- `templates/config.toml`: concrete Codex provider template
- `tests/`: offline unit tests for validation and config rendering

No real secret is committed to this repository.
