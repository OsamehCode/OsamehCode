"""
Vision Vanguard — Codex Bridge
Speaks OpenAI *Responses API* to Codex CLI, calls upstream *Chat Completions*
(non-streaming, robust), converts the reply into proper Responses SSE events.

Env:
  UPSTREAM_BASE_URL  e.g. https://inference.poolside.ai/v1
  UPSTREAM_API_KEY   provider key
  BRIDGE_PORT        default 4010
  MODEL_NAME         model id to advertise/pass through (default laguna-s-2.1)
"""
import json
import os
import time
import uuid

import requests
from flask import Flask, Response, jsonify, request

UPSTREAM = os.environ.get("UPSTREAM_BASE_URL", "https://inference.poolside.ai/v1").rstrip("/")
UPSTREAM_KEY = os.environ.get("UPSTREAM_API_KEY", "")
PORT = int(os.environ.get("BRIDGE_PORT", "4010"))
MODEL_NAME = os.environ.get("MODEL_NAME", "laguna-s-2.1")          # name advertised to codex
UPSTREAM_MODEL = os.environ.get("UPSTREAM_MODEL", "poolside/laguna-s-2.1")  # provider's model id
DEFAULT_MAX_TOKENS = int(os.environ.get("BRIDGE_DEFAULT_MAX_TOKENS", "16384"))
UPSTREAM_TIMEOUT = int(os.environ.get("BRIDGE_UPSTREAM_TIMEOUT", "300"))

app = Flask(__name__)


def _text_of(content):
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    parts = []
    for p in content:
        if isinstance(p, str):
            parts.append(p)
        elif isinstance(p, dict):
            parts.append(p.get("text") or p.get("content") or "")
    return "".join(parts)


def to_chat_payload(body: dict) -> dict:
    messages = []
    instructions = body.get("instructions")
    if instructions:
        messages.append({"role": "system", "content": instructions})

    for item in body.get("input") or []:
        if isinstance(item, str):
            messages.append({"role": "user", "content": item})
            continue
        t = item.get("type", "message")
        if t == "message":
            messages.append({"role": item.get("role", "user"), "content": _text_of(item.get("content"))})
        elif t == "function_call":
            messages.append({
                "role": "assistant",
                "content": None,
                "tool_calls": [{
                    "id": item.get("call_id") or item.get("id") or f"call_{uuid.uuid4().hex[:12]}",
                    "type": "function",
                    "function": {"name": item.get("name", ""), "arguments": item.get("arguments") or "{}"},
                }],
            })
        elif t == "function_call_output":
            out = item.get("output")
            if not isinstance(out, str):
                out = json.dumps(out)
            messages.append({"role": "tool", "tool_call_id": item.get("call_id") or "", "content": out})
        # reasoning / other types are skipped

    tools = []
    for t in body.get("tools") or []:
        if t.get("type") == "function":
            fn = {"name": t.get("name"), "description": t.get("description", ""),
                  "parameters": t.get("parameters") or {"type": "object", "properties": {}}}
            tools.append({"type": "function", "function": fn})

    payload = {
        "model": UPSTREAM_MODEL,  # codex sends the gateway name; upstream needs the provider id
        "messages": messages,
        "stream": False,
        "max_tokens": int(body.get("max_output_tokens") or DEFAULT_MAX_TOKENS),
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    for k in ("temperature", "top_p"):
        if body.get(k) is not None:
            payload[k] = body[k]
    return payload


def call_upstream(chat_payload: dict) -> dict:
    r = requests.post(
        f"{UPSTREAM}/chat/completions",
        headers={"Authorization": f"Bearer {UPSTREAM_KEY}", "Content-Type": "application/json"},
        json=chat_payload,
        timeout=UPSTREAM_TIMEOUT,
    )
    r.raise_for_status()
    return r.json()


class Sse:
    def __init__(self, usage=None):
        self.seq = 0
        self.rid = f"resp_{uuid.uuid4().hex}"
        self.output = []
        self.usage = usage

    def ev(self, etype: str, **fields):
        self.seq += 1
        return f"event: {etype}\ndata: {json.dumps({'type': etype, 'sequence_number': self.seq, **fields})}\n\n"

    def emit(self):
        created = int(time.time())
        usage_up = self.usage or {}
        response_obj = {
            "id": self.rid, "object": "response", "created_at": created,
            "status": "completed", "model": MODEL_NAME, "output": self.output,
            "usage": {
                "input_tokens": usage_up.get("prompt_tokens", 0),
                "output_tokens": usage_up.get("completion_tokens", 0),
                "total_tokens": usage_up.get("total_tokens", 0),
            },
            "parallel_tool_calls": True, "tool_choice": "auto", "tools": [],
        }
        yield self.ev("response.created", response={**response_obj, "status": "in_progress", "output": []})
        yield self.ev("response.in_progress", response={**response_obj, "status": "in_progress", "output": []})
        for item in self.output:
            yield self.ev("response.output_item.added", output_index=self.output.index(item), item={**item, "status": "in_progress"})
            if item["type"] == "message":
                for ci, part in enumerate(item["content"]):
                    yield self.ev("response.content_part.added", item_id=item["id"], output_index=self.output.index(item), content_index=ci, part=part)
                    yield self.ev("response.output_text.delta", item_id=item["id"], output_index=self.output.index(item), content_index=ci, delta=part["text"])
                    yield self.ev("response.output_text.done", item_id=item["id"], output_index=self.output.index(item), content_index=ci, text=part["text"])
                    yield self.ev("response.content_part.done", item_id=item["id"], output_index=self.output.index(item), content_index=ci, part=part)
            elif item["type"] == "function_call":
                yield self.ev("response.function_call_arguments.delta", item_id=item["id"], output_index=self.output.index(item), delta=item["arguments"])
                yield self.ev("response.function_call_arguments.done", item_id=item["id"], output_index=self.output.index(item), arguments=item["arguments"])
            yield self.ev("response.output_item.done", output_index=self.output.index(item), item=item)
        yield self.ev("response.completed", response=response_obj)


@app.post("/v1/responses")
def responses():
    body = request.get_json(force=True) or {}
    chat_payload = to_chat_payload(body)
    try:
        up = call_upstream(chat_payload)
    except Exception as e:
        return jsonify({"error": {"message": f"upstream failed: {e}"}}), 502

    choice = (up.get("choices") or [{}])[0]
    msg = choice.get("message") or {}
    usage = up.get("usage") or {}

    sse = Sse(usage=usage)
    if msg.get("content"):
        sse.output.append({
            "type": "message", "id": f"msg_{uuid.uuid4().hex}", "status": "completed",
            "role": "assistant", "content": [{"type": "output_text", "text": msg["content"], "annotations": []}],
        })
    for tc in msg.get("tool_calls") or []:
        fn = tc.get("function") or {}
        sse.output.append({
            "type": "function_call", "id": f"fc_{uuid.uuid4().hex}", "status": "completed",
            "call_id": tc.get("id") or f"call_{uuid.uuid4().hex[:12]}",
            "name": fn.get("name", ""), "arguments": fn.get("arguments") or "{}",
        })

    def gen():
        out = sse.emit()
        for chunk in out:
            yield chunk
        yield "data: [DONE]\n\n"

    return Response(gen(), mimetype="text/event-stream")


@app.get("/v1/models")
def models():
    return jsonify({"object": "list", "data": [{"id": MODEL_NAME, "object": "model", "owned_by": "vision-vanguard"}]})


@app.get("/healthz")
def healthz():
    return jsonify({"ok": True})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=PORT, threaded=True)
