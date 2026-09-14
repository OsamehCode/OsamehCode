# Vision Vanguard — Complete Setup Guide

**Vision Vanguard** is a self-hosted AI agent platform (a heavily customized Open WebUI) that turns free LLM APIs into a **Codex-strength agent team** — with full system access, a real terminal, PowerShell, Chromium browsing, and a multi-agent competition pipeline.

Everything runs in Docker inside a GitHub Codespace and is reachable from any browser (your Windows PC included).

---

## 1. What is running

| Service | Port | What it does |
|---|---|---|
| **Vision Vanguard UI** (Open WebUI) | **8080** | The web app you use. Custom-branded, with the agent toolkit |
| **LiteLLM gateway** | 4000 | One OpenAI-compatible endpoint for all models; holds all provider keys |
| **Agnes shim** | 4001 | Bridges `agnes-2.5-flash` (chat/completions) into LiteLLM |
| **Codex bridge** | 4010 | Responses-API ↔ Chat bridge so **Codex CLI** works with laguna |
| **Postgres** | — | LiteLLM keys/spend storage |

All services live in `deploy/compose.local.yaml`. All are `network_mode: host`, healthy, and restart automatically.

**Open the app:** `https://<your-codespace-name>-8080.app.github.dev`

### Models available (via the gateway)
- `laguna-s-2.1` — **default & strongest** (Poolside, free, streams, native tool calls)
- `laguna-xs-2.1` — fast version
- `agnes-2.5-flash` — via the shim (512K context)

There are **two Solvers**: `Vision Vanguard Solver` (laguna-s-2.1) and `Vision Vanguard Solver (Agnes)` (agnes-2.5-flash, 512K context) — pick either from the model selector.

### Where keys live
- Provider keys (Poolside, Agnes, OpenRouter) → `deploy/.env` + inside the LiteLLM container. **Never hardcode them anywhere else.**
- LiteLLM master key → `deploy/.env` (`LITELLM_MASTER_KEY`)

---

## 2. The agent team (installed in the UI)

Seven workspace **Models** (Admin Panel → Models), all backed by `laguna-s-2.1`:

| Agent | Role |
|---|---|
| **Vision Vanguard Supervisor** | Orchestrator — routes tasks, tracks state, final gatekeeper |
| **Vision Vanguard Solver** | The workhorse — data+question in, tested solution out |
| Vision Vanguard Kaggle Agent | Kaggle platform ops (metadata, download, leaderboard, submit) |
| Vision Vanguard EDA Agent | Dataset profiling → structured summary |
| Vision Vanguard FE Agent | Feature engineering (validated code) |
| Vision Vanguard Coder Agent | Full ML solution with cross-validation |
| Vision Vanguard Evaluator Agent | Reproduces results, checks overfitting, approves submissions |

Each agent has:
- **System prompt** from `agent-system/prompts/*.md` (Iron Rules: nothing is done until it has run; always show real output; never narrate; never ask A/B/C questions; tool-failure fallback chain)
- **Knowledge bindings** (skills) from `agent-system/skills/*.md`
- **All 24 tools** bound via the `vision_vanguard_kit` tool module
- **Built-in Open WebUI tools disabled** (`meta.builtinTools`) — no chat-search/memory/calendar distractions; only our toolkit

---

## 3. The toolkit — 24 tools, FULL SYSTEM ACCESS

`agent-system/tools/vision_vanguard_kit.py` → installed as the Open WebUI tool `vision_vanguard_kit`.

### Terminal & programs
| Tool | Description |
|---|---|
| `execute_shell` | Real bash, any path, no command restrictions (default cwd = the real repo). 600 s timeout |
| `system_exec` | Run **any program** with precise argv (`git`, `pwsh`, anything). Real output + **exit code + elapsed time** |
| `run_powershell` | **PowerShell 7.4.6** (installed in the image). Multi-line scripts, real exit codes |
| `search_files` | Regex/glob content search **anywhere on the system** (ripgrep, file:line results) |
| `pip_install` | Install any Python package |

### Python & files
| Tool | Description |
|---|---|
| `execute_python` | Run scripts with **no RAM/CPU caps** (full-access mode). Any cwd |
| `read_file` / `write_file` | **Any path on the machine**; parent dirs auto-created |
| `list_files` | Any path, depth-limited walk (won't explode on `/`) |

### Web & browser (Chromium)
| Tool | Description |
|---|---|
| `web_fetch` | Plain HTTP fetch, readable text/JSON |
| `download_file` | Any file from any URL → workspace `downloads/` |
| `browser_visit` | Chromium (JS rendered): title + text + **every clickable link** (download-flagged) |
| `browser_click_text` | Click by **visible text**; auto-captures file downloads |
| `browser_task` | Full URL missions in one session: goto/click/fill/press/download/wait/scroll |
| `browser_screenshot`, `browser_navigate`, `browser_click`, `browser_fill_and_submit`, `browser_extract_links` | The rest of the browser arsenal |

### Kaggle
`kaggle_list_competitions`, `kaggle_get_competition_metadata`, `kaggle_download_competition_data`, `kaggle_get_leaderboard`, `kaggle_upload_submission` (needs `KAGGLE_API_TOKEN` or `KAGGLE_USERNAME`+`KAGGLE_KEY` in env).

### Deliverables & downloads (one-click)
| Tool | Description |
|---|---|
| `package_outputs` | Zips the run's results into `workspace/outputs/<name>.zip`, publishes it, returns a ready **download link** (agents paste it as the last line of their reply) |
| `download_link` | Same for a **single file** |

Links work from any browser at `https://<codespace>-8080.app.github.dev/downloads/<file>` (files are published into the UI's static dir). Every agent is instructed to end artifact-producing runs with `⬇️ Download: /downloads/<name>`.

### System reach (mouned into the container)
- `/host` → **the entire Codespace filesystem** (rw)
- `/var/run/docker.sock` + `docker` CLI → agents can **manage containers/images**
- `/workspaces/OsamehCode` → your real repo, Codex-style

### Why it never freezes the site (important architecture note)
Open WebUI awaits tool callables **directly on its asyncio event loop**. A naive sync tool blocks the whole server (this froze the site once). Therefore:
- every slow tool is **`async def` + `asyncio.to_thread`** → heavy jobs never block the UI
- all Playwright work runs in a **subprocess** via a **fully self-contained runner** (`_BROWSER_RUNNER_SRC`) — because Open WebUI loads tools with `exec()` **without `__file__`**, and Playwright's Sync API refuses to run inside an asyncio loop
- web/download/browser tools auto-**retry** and return model-readable fallback instructions instead of raising

### Files & workspace
- Agent workspace: `/app/backend/data/vv/` (container) = `/var/lib/docker/volumes/deploy_open-webui-data/_data/vv/` (Codespace)
  - `downloads/` — browser + Kaggle downloads land here
  - `screenshots/` — browser screenshots
- Everything persists in the `open-webui-data` Docker volume across restarts.

---

## 4. Skills (procedures agents follow)

| Skill | Bound to | Purpose |
|---|---|---|
| `url_problem_protocol` | Supervisor, Solver | **URL missions**: visit → read → solve → **test against samples** (EXPECTED/ACTUAL/MATCH) → deliver evidence. Includes the tool-failure fallback chain (browser → web_fetch → curl) |
| `coding_standards` | most agents | PEP8, type hints, docstrings |
| `safety_check` | most agents | Verify before submitting (format checks, no leakage) |
| `kaggle_workflow` | Kaggle | End-to-end Kaggle competition procedure |

*(The old Quera API skill/agent was removed by design — you paste data + question, agents solve.)*

---

## 5. Daily usage

### From the browser (any PC)
1. Open the app URL → sign in (`osamehdev@gmail.com`)
2. Pick **Vision Vanguard Supervisor** (or **Solver**)
3. Give it a mission. Examples:
   - *"Solve https://quera.org/problemset/356506 — visit, read, write solution, test against the sample, show output"*
   - *"Here's train.csv and test.csv (upload them). Train the best model, show the CV score and create submission.csv"*
   - *"Read /etc/os-release, then run_powershell to list the top 5 processes"*
4. Watch it call tools live (terminal, browser, python...). Final answers always include **real executed output**.

### From your Windows terminal (Codex CLI, Codex-strength)
```
gh cs ssh -c super-duper-space-system-69p7444wv77jh475v     # then run `codex`
```
Codex is configured (`~/.codex/config.toml`) to use `laguna-s-2.1` through the **codex-bridge** (`http://127.0.0.1:4010/v1`) — the Responses-API ↔ Chat shim that fixes laguna tool-call streaming. Verified: codex creates files, runs them, verifies, and reports real token usage.

### File transfers
- **UI → your PC**: files the agents create in `/app/backend/data/vv/` can be copied to the repo:
  `docker cp deploy-open-webui-1:/app/backend/data/vv/<file> /workspaces/OsamehCode/` then right-click → Download in VS Code.
- **Your PC → app**: upload in chat (all formats allowed, no size cap in-app; the Codespaces port proxy caps ~50–100 MB — for bigger files use a URL + `download_file`).

---

## 6. Maintenance

### After a Codespace restart
```bash
cd /workspaces/OsamehCode/codex-agnes-service/codex-agnes-service/deploy
docker compose -f compose.local.yaml up -d
# wait ~30 s — everything comes back healthy (data persists in volumes)
```

### Re-install / update the agents or tools (idempotent)
```bash
# get a fresh admin token
PW=$(cat /tmp/vv-admin-pw.txt)
TOKEN=$(curl -sS -X POST http://127.0.0.1:8080/api/v1/auths/signin \
  -H 'Content-Type: application/json' \
  -d "{\"email\":\"installer@visionvanguard.local\",\"password\":\"$PW\"}" | python3 -c 'import json,sys;print(json.load(sys.stdin)["token"])')

cd /workspaces/OsamehCode/codex-agnes-service/codex-agnes-service/agent-system
python3 setup_agents.py --base-url http://127.0.0.1:8080 --token "$TOKEN"
```
This uploads: 4 skills (knowledge), the 24-tool kit, and creates/updates all 7 agents (system prompt in `params.system_prompt`, tools/knowledge in `meta`, built-in tools disabled via `meta.builtinTools`).

### Rebuild the UI image (after Dockerfile changes)
```bash
cd /workspaces/OsamehCode/codex-agnes-service/codex-agnes-service/deploy
docker compose -f compose.local.yaml up -d --build open-webui
```
The image (`vision-vanguard/Dockerfile`) adds: branding scrub (Open WebUI → Vision Vanguard), git, **docker CLI**, **PowerShell 7.4.6**, kaggle + pandas/sklearn, **Playwright + Chromium** (`PLAYWRIGHT_BROWSERS_PATH=/ms-playwright` set *before* install).

### Free disk space (Codespace is 32 GB)
```bash
docker builder prune -f     # reclaims GBs of build cache
docker image prune -f
```

### Debug logging
`GLOBAL_LOG_LEVEL=DEBUG` is currently on in compose (useful, verbose). Flip to `INFO` in `deploy/compose.local.yaml` when you want quiet logs.

---

## 7. Gotchas learned the hard way (so you don't relearn them)

1. **Tool loop only engages for saved chats** — the browser always saves chats; raw curl API tests bypass it. If a curl test shows no tool execution, it's the test, not the agents.
2. **Sync tools freeze the server** — Open WebUI runs tools on the event loop. Every slow tool must be async + `to_thread` (the kit already is).
3. **Playwright sync API + asyncio loop = error** — browser work must run in a subprocess (the kit already does, via the self-contained runner).
4. **Open WebUI `exec()`s tool modules without `__file__`** — tool code must not use `__file__` (the kit doesn't).
5. **This build's routes**: models list `/models/list`, update `/models/model/update`; system prompt lives in `params.system_prompt`; knowledge/tools in `meta.toolIds`/`meta.knowledge`; built-ins gated by `meta.builtinTools`.
6. **`Auth.id` must equal `User.id`** in this Open WebUI version (learned while creating the installer admin).
7. **Codespace disk is 32 GB** — `docker builder prune -f` is your friend.
8. **Rotate the provider keys** (Agnes, Poolside, OpenRouter) — they were pasted in chat once. They live only in `deploy/.env` and the LiteLLM container.
9. **Full access is real** — agents can touch the whole filesystem and Docker. The prompts tell them to be careful, but nothing technical blocks them.

---

## 8. Repository layout

```
codex-agnes-service/codex-agnes-service/
├── deploy/
│   ├── compose.local.yaml      # the 5-service stack (single source of truth)
│   ├── litellm-config.yaml     # 3 models, provider keys referenced from .env
│   ├── .env                    # SECRETS: provider keys + master key (never commit)
│   └── start-gateway.sh        # quick restart helper
├── vision-vanguard/Dockerfile  # the de-branded, tool-powered UI image
├── codex-bridge/               # Responses↔Chat bridge for Codex CLI
│   ├── bridge.py
│   └── Dockerfile
├── agnes-shim/                 # agnes-2.5-flash chat/completions shim
└── agent-system/
    ├── setup_agents.py         # idempotent installer (skills + tools + 7 agents)
    ├── SETUP.md                # original (shorter) setup notes
    ├── prompts/                # supervisor, solver, kaggle, eda, fe, coder, evaluator (+legacy quera)
    ├── skills/                 # url_problem_protocol, coding_standards, safety_check, kaggle_workflow
    └── tools/vision_vanguard_kit.py   # THE 24-tool full-access toolkit
```

---

## 9. Quick reference

```bash
# URLs
UI:      https://<codespace>-8080.app.github.dev
Gateway: http://127.0.0.1:4000/v1   (LiteLLM, OpenAI-compatible)
Codex:   http://127.0.0.1:4010/v1   (bridge for codex CLI)

# Status
docker ps --format "{{.Names}}: {{.Status}}"
curl -s http://127.0.0.1:8080/health

# Restart everything
cd .../deploy && docker compose -f compose.local.yaml up -d

# Reinstall agents/tools
python3 agent-system/setup_agents.py --base-url http://127.0.0.1:8080 --token "$TOKEN"

# Copy agent artifacts out of the app
docker cp deploy-open-webui-1:/app/backend/data/vv/<file> /workspaces/OsamehCode/
```
