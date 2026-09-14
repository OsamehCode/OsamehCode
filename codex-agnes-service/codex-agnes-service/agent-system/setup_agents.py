#!/usr/bin/env python3
"""
Vision Vanguard — Open WebUI agent installer.

Registers the multi-agent competition system in a running Open WebUI:
- Creates 7 workspace Models (Supervisor + 6 sub-agents) from agent-system/prompts/*.md
- Registers the tools module (agent-system/tools/vision_vanguard_kit.py) with a global tools function
- Binds the tools to every agent model
- Uploads the 4 skill files as Knowledge collections, bound to the relevant agents

Usage:
  # 1) sign in as the admin and capture the JWT
  TOKEN=$(curl -s -X POST http://127.0.0.1:8080/api/v1/auths/signin \
    -H 'Content-Type: application/json' \
    -d '{"email":"you@example.com","password":"..."}' | python3 -c 'import json,sys;print(json.load(sys.stdin)["token"])')

  # 2) install everything
  python3 setup_agents.py --base-url http://127.0.0.1:8080 --token "$TOKEN"
"""
import argparse
import sys
import time
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
PROMPTS_DIR = HERE / "prompts"
SKILLS_DIR = HERE / "skills"
TOOLS_FILE = HERE / "tools" / "vision_vanguard_kit.py"

TOOLS_ID = "vision_vanguard_kit"

# id, name, base model, bound skill files
AGENTS = [
    ("vision-vanguard-supervisor", "Vision Vanguard Supervisor",
     "laguna-s-2.1", ["url_problem_protocol", "safety_check"]),
    ("vision-vanguard-kaggle", "Vision Vanguard Kaggle Agent",
     "laguna-s-2.1", ["kaggle_workflow", "safety_check"]),
    ("vision-vanguard-solver", "Vision Vanguard Solver",
     "laguna-s-2.1", ["url_problem_protocol", "coding_standards", "safety_check"]),
    ("vision-vanguard-solver-agnes", "Vision Vanguard Solver (Agnes)",
     "agnes-2.5-flash", ["url_problem_protocol", "coding_standards", "safety_check"]),
    ("vision-vanguard-eda", "Vision Vanguard EDA Agent",
     "laguna-s-2.1", ["coding_standards"]),
    ("vision-vanguard-fe", "Vision Vanguard Feature Engineering Agent",
     "laguna-s-2.1", ["coding_standards", "safety_check"]),
    ("vision-vanguard-coder", "Vision Vanguard Coder Agent",
     "laguna-s-2.1", ["coding_standards", "safety_check"]),
    ("vision-vanguard-evaluator", "Vision Vanguard Evaluator Agent",
     "laguna-s-2.1", ["coding_standards", "safety_check"]),
]

# Built-in Open WebUI tools are a DISTRACTION for our agents (they make the model
# search old chats / memories / calendar instead of acting). Disable every category
# except "files" (needed so user uploads reach the model).
BUILTIN_TOOLS_OFF = {
    "time": False,
    "user_input": False,      # never ask the user A/B/C questions mid-task
    "knowledge": False,       # skill content is injected into the system prompt anyway
    "chats": False,
    "subagents": False,
    "memory": False,
    "web_search": False,
    "image_generation": False,
    "code_interpreter": False,
    "notes": False,
    "channels": False,
    "tasks": False,
    "automations": False,
    "calendar": False,
    "notifications": False,
}


def api(base: str, token: str, method: str, path: str, **kw) -> requests.Response:
    r = requests.request(method, f"{base}/api/v1{path}",
                         headers={"Authorization": f"Bearer {token}"}, timeout=60, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> {r.status_code}: {r.text[:300]}")
    return r


def upload_knowledge(base: str, token: str, name: str, md_path: Path) -> str:
    """Create a Knowledge collection and add the markdown file to it. Returns collection id."""
    existing = api(base, token, "GET", "/knowledge/").json()
    if isinstance(existing, dict):
        existing = existing.get("items", [])
    for k in existing:
        if isinstance(k, dict) and k.get("name") == name:
            return k["id"]
    col = api(base, token, "POST", "/knowledge/create",
              json={"name": name, "description": f"Vision Vanguard skill: {name}"}).json()
    # modern flow: upload file first, then attach by file_id (JSON body)
    up = api(base, token, "POST", "/files/",
             files={"file": (md_path.name, md_path.read_bytes(), "text/markdown")}).json()
    file_id = up.get("id")
    # content extraction can lag the upload; retry until the backend sees it
    for attempt in range(8):
        try:
            api(base, token, "POST", f"/knowledge/{col['id']}/file/add",
                json={"file_id": file_id})
            break
        except RuntimeError as e:
            if "content provided is empty" in str(e) and attempt < 7:
                time.sleep(2)
                continue
            raise
    return col["id"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://127.0.0.1:8080")
    ap.add_argument("--token", required=True, help="Open WebUI admin JWT")
    ap.add_argument("--skip-tools", action="store_true", help="skip tools registration")
    args = ap.parse_args()

    base, token = args.base_url.rstrip("/"), args.token

    # 1) Knowledge collections from skill files
    skill_ids: dict[str, str] = {}
    for md in sorted(SKILLS_DIR.glob("*.md")):
        kid = upload_knowledge(base, token, md.stem, md)
        skill_ids[md.stem] = kid
        print(f"knowledge: {md.stem} -> {kid}")

    # 2) Tools module (global tools function pointing at our kit)
    if not args.skip_tools:
        tools_payload = {
            "id": TOOLS_ID,
            "name": "Vision Vanguard Toolkit",
            "description": "Kaggle + Quera + sandboxed Python + file tools for the competition agents.",
            "meta": {},
            "content": TOOLS_FILE.read_text(),
            "specs": [{"name": "run_tool",
                       "description": "Run any tool from the Vision Vanguard toolkit by name with arguments.",
                       "parameters": {"type": "object",
                                       "properties": {"tool": {"type": "string"},
                                                       "args": {"type": "object"}},
                                       "required": ["tool"]}}],
        }
        # idempotent: update existing tool, create if missing
        try:
            api(base, token, "GET", f"/tools/id/{TOOLS_ID}")
            api(base, token, "POST", f"/tools/id/{TOOLS_ID}/update", json=tools_payload)
            print(f"tools: {TOOLS_ID} -> updated")
        except RuntimeError:
            r = api(base, token, "POST", "/tools/create", json=tools_payload)
            print(f"tools: {TOOLS_ID} -> created (HTTP {r.status_code})")

    # 3) Agent models — this Open WebUI build: system_prompt in params, knowledge/toolIds in meta
    for agent_id, name, model, skills in AGENTS:
        # map agent id -> prompt file name
        prompt_file = {
            "vision-vanguard-supervisor": "supervisor",
            "vision-vanguard-kaggle": "kaggle_agent",
            "vision-vanguard-solver": "solver_agent",
            "vision-vanguard-solver-agnes": "solver_agent",
            "vision-vanguard-eda": "eda_agent",
            "vision-vanguard-fe": "feature_engineering_agent",
            "vision-vanguard-coder": "coder_agent",
            "vision-vanguard-evaluator": "evaluator_agent",
        }[agent_id]
        payload = {
            "id": agent_id,
            "name": name,
            "base_model_id": model,
            "is_active": True,
            "meta": {
                "profile_image_url": "/static/favicon.png",
                "description": f"Vision Vanguard agent: {name}",
                "capabilities": {
                    "usage": False,
                    "citations": True,
                    "web_search": False,
                    "image_generation": False,
                    "code_interpreter": False,
                    "memory": False,
                },
                "builtinTools": dict(BUILTIN_TOOLS_OFF),
                "toolIds": [] if args.skip_tools else [TOOLS_ID],
                "knowledge": [{"id": skill_ids[s], "name": s} for s in skills if s in skill_ids],
            },
            "params": {
                "system_prompt": (PROMPTS_DIR / f"{prompt_file}.md").read_text(),
            },
        }

        # create or update (list route is /models/list in this build)
        existing = api(base, token, "GET", "/models/list").json()
        if isinstance(existing, dict):
            existing = existing.get("items", [])
        found = next((m for m in existing if isinstance(m, dict) and m.get("id") == agent_id), None)
        if found:
            api(base, token, "POST", "/models/model/update", json=payload)
            print(f"model: {agent_id} -> updated")
        else:
            api(base, token, "POST", "/models/create", json=payload)
            print(f"model: {agent_id} -> created")

    print("\nDone. Open Vision Vanguard -> the model selector now lists the 7 agents.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
