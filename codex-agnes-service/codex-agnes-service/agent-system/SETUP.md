# Vision Vanguard — Multi-Agent Competition System

Setup guide for the Supervisor + 6 sub-agents that solve Quera and Kaggle competitions.

## Architecture

```
User request
     │
     ▼
Vision Vanguard Supervisor          (routes work, tracks state)
 ├─ Kaggle Agent                    (platform: metadata/data/leaderboard/submit)
 ├─ Quera Agent                     (CTF missions: input JSON → solve → flag)
 ├─ EDA Agent                       (dataset profile → eda_summary.md)
 ├─ Feature Engineering Agent       (hypotheses → validated features.py)
 ├─ Coder Agent                     (full solution.py with CV → submission.csv)
 └─ Evaluator Agent                 (reproduce, metric/overfit/artifact checks → verdict)
```

## What was created

| File | Purpose |
|---|---|
| `agent-system/prompts/*.md` | System prompts for the Supervisor + 6 agents |
| `agent-system/tools/vision_vanguard_kit.py` | All tools (Kaggle API, Quera API, sandboxed Python, file I/O) |
| `agent-system/skills/*.md` | `kaggle_workflow`, `quera_ctf_workflow`, `coding_standards`, `safety_check` |
| `agent-system/setup_agents.py` | One-shot installer (registers everything via Open WebUI API) |

## Install (one time)

1. **Deploy the custom image** (if not already running it):
   ```bash
   cd deploy && docker compose -f compose.local.yaml up -d --build open-webui
   ```
2. **Create your admin account** in the browser (first signup becomes admin).
3. **Sign in via API and capture the JWT:**
   ```bash
   TOKEN=$(curl -s -X POST http://127.0.0.1:8080/api/v1/auths/signin \
     -H 'Content-Type: application/json' \
     -d '{"email":"you@example.com","password":"YOURPASS"}' | python3 -c 'import json,sys;print(json.load(sys.stdin)["token"])')
   ```
4. **Run the installer:**
   ```bash
   python3 agent-system/setup_agents.py --base-url http://127.0.0.1:8080 --token "$TOKEN"
   ```
5. **Verify:** reload Vision Vanguard — the model selector now lists **Vision Vanguard Supervisor** plus the 6 agents. Sub-agents also appear so you can chat with them directly for debugging.

## Environment variables the tools need

Set in Admin Panel → Settings → Environment (or compose `environment:`):

| Var | Used by |
|---|---|
| `KAGGLE_API_TOKEN` (or classic `KAGGLE_USERNAME` + `KAGGLE_KEY`) | Kaggle tools (get at kaggle.com → Settings → API) |
| `QURA_TOKEN` | Quera tools fallback (per-mission token can also be passed in-chat) |
| `QURA_API_BASE` | Optional override (default `https://quera.org/api`) |
| `VV_WORKDIR` | Where downloads/submissions live (default `/data`) |

## Using the system

- Chat with **Vision Vanguard Supervisor** and state the task:
  - *"Solve the titanic Kaggle competition end-to-end"* — Supervisor plans, delegates, gates, reports.
  - *"Mission 1234, token ABC: read input and solve"* — Quera flow.
- Direct-chat an agent anytime for debugging (e.g. EDA Agent with a dataset path).
- The `safety_check` skill is bound to submission-capable agents and is **mandatory** before any submission.

## Model choice per agent

All agents default to `laguna-s-2.1` (free, tool-calling, streams). Recommended overrides:
- **Supervisor**: `laguna-s-2.1` or `nemotron-ultra` (strong reasoning)
- **Coder Agent**: `laguna-s-21` (best free coding model)
- **Evaluator**: `nemotron-super` (skeptical reviewer)
- **Quera Agent**: `agnes-2.5-flash` works too (slower — no streaming upstream)

## Security notes

- API keys/tokens only via environment or tool arguments — never in prompts or chat.
- `execute_python` runs sandboxed with CPU/RAM limits; in production, run the UI container unprivileged with network egress restricted.
- Submissions are gated by the Evaluator verdict + `safety_check` — do not bypass.
