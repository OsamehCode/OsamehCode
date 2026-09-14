#!/usr/bin/env python3
"""
Agnes streaming shim (v2).

Facts established by testing:
  - The upstream Agnes API does NOT stream: with stream:true it accepts the
    connection and sends nothing until the full generation finishes.
  - Without a max-token cap, a reasoning model can take minutes to finish,
    which made Codex CLI hang at "Working...".

This adapter therefore:
  - rewrites stream:true requests to non-streaming
  - injects a default token cap when the client sent none
  - runs the upstream call in a background thread and emits SSE heartbeat
    comments (": keepalive") every few seconds so intermediaries stay alive
  - when the upstream reply arrives, emits a proper OpenAI SSE stream
    (chat.completions or Responses format)

Secrets come from env only; client-supplied keys are ignored upstream.
"""
from __future__ import annotations

import json
import os
import queue
import threading
import time
import uuid

import httpx
from flask import Flask, Response, request

UPSTREAM_BASE = os.environ["AGNES_UPSTREAM_BASE_URL"].rstrip("/")
UPSTREAM_KEY = os.environ["AGNES_UPSTREAM_API_KEY"]
LISTEN_PORT = int(os.environ.get("SHIM_PORT", "4001"))
TIMEOUT = float(os.environ.get("SHIM_UPSTREAM_TIMEOUT", "420"))
HEARTBEAT_SECS = float(os.environ.get("SHIM_HEARTBEAT_SECS", "5"))
DEFAULT_MAX_TOKENS = int(os.environ.get("SHIM_DEFAULT_MAX_TOKENS", "4096"))

app = Flask(__name__)

HOP_HEADERS = {
    "content-length", "transfer-encoding", "connection", "keep-alive",
    "host", "accept-encoding",
}


def upstream_headers() -> dict:
    return {
        "Authorization": f"Bearer {UPSTREAM_KEY}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }


def sse(event: str, payload: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()


def emit_chat_completions_sse(result: dict) -> list[bytes]:
    """Convert a non-streaming chat.completion into OpenAI SSE chunks.

    Preserves tool_calls (essential for agent loops like Codex) and sets
    finish_reason=tool_calls when the model requested tools.
    """
    out: list[bytes] = []
    chunk_base = {
        "id": result.get("id", f"chatcmpl-shim-{uuid.uuid4().hex}"),
        "object": "chat.completion.chunk",
        "created": result.get("created", int(time.time())),
        "model": result.get("model", "agnes-2.5-flash"),
    }
    finish_reason = "stop"
    for choice in result.get("choices", []):
        msg = choice.get("message", {})
        delta: dict = {}
        if msg.get("role"):
            delta["role"] = msg["role"]
        if msg.get("content") is not None:
            delta["content"] = msg["content"]
        if msg.get("reasoning_content"):
            delta["reasoning_content"] = msg["reasoning_content"]
        tool_calls = msg.get("tool_calls") or []
        if tool_calls:
            # Re-index as streaming-style tool_call deltas.
            delta["tool_calls"] = [
                {
                    "index": idx,
                    "id": tc.get("id", f"call_shim_{idx}"),
                    "type": "function",
                    "function": {
                        "name": (tc.get("function") or {}).get("name", ""),
                        "arguments": (tc.get("function") or {}).get("arguments", ""),
                    },
                }
                for idx, tc in enumerate(tool_calls)
            ]
            finish_reason = "tool_calls"
        chunk = dict(chunk_base)
        chunk["choices"] = [{
            "index": choice.get("index", 0),
            "delta": delta,
            "finish_reason": None,
        }]
        out.append(sse("message", chunk))
    final = dict(chunk_base)
    final["choices"] = [{
        "index": 0, "delta": {}, "finish_reason": finish_reason,
    }]
    if result.get("usage"):
        final["usage"] = result["usage"]
    out.append(sse("message", final))
    out.append(b"data: [DONE]\n\n")
    return out


def emit_responses_sse(result: dict) -> list[bytes]:
    """Convert a non-streaming Responses object into Responses-API SSE."""
    out: list[bytes] = [sse("response.created", {"response": result})]
    out.append(sse("response.in_progress", {"response": result}))
    seq = 0

    for out_idx, item in enumerate(result.get("output", [])):
        for c_idx, content in enumerate(item.get("content", [])):
            if content.get("type") == "output_text":
                seq += 1
                out.append(sse("response.output_text.delta", {
                    "type": "response.output_text.delta",
                    "item_id": item.get("id"),
                    "output_index": out_idx,
                    "content_index": c_idx,
                    "sequence_number": seq,
                    "delta": content.get("text", ""),
                }))
        out.append(sse("response.output_item.done", {
            "type": "response.output_item.done", "item": item,
        }))

    done = dict(result)
    done["status"] = "completed"
    out.append(sse("response.completed", {"response": done}))
    return out


def call_upstream(subpath: str, body: dict, headers: dict, q: "queue.Queue") -> None:
    try:
        with httpx.Client(timeout=TIMEOUT) as client:
            up = client.post(f"{UPSTREAM_BASE}/{subpath}", json=body,
                             headers=headers)
        if up.status_code >= 400:
            q.put(("error", f"upstream {up.status_code}: {up.text[:2000]}"))
        else:
            q.put(("ok", up.json()))
    except Exception as exc:  # noqa: BLE001
        q.put(("error", f"shim upstream error: {exc}"))


@app.route("/v1/<path:subpath>", methods=["POST"])
def proxy(subpath: str) -> Response:
    body = request.get_json(silent=True) or {}
    wants_stream = bool(body.get("stream"))

    headers = {k: v for k, v in request.headers.items()
               if k.lower() not in HOP_HEADERS}
    headers.update(upstream_headers())

    if not wants_stream:
        # Pass through unchanged (upstream handles non-streaming fine,
        # provided the caller set a sane max-token cap).
        with httpx.Client(timeout=TIMEOUT) as client:
            up = client.post(f"{UPSTREAM_BASE}/{subpath}",
                             json=body, headers=headers)
        excluded = {"content-encoding", "content-length", "transfer-encoding",
                    "connection"}
        resp_headers = [(k, v) for k, v in up.headers.items()
                        if k.lower() not in excluded]
        return Response(up.content, status=up.status_code,
                        headers=dict(resp_headers))

    # --- streaming path: buffer, then re-emit as SSE ---
    upstream_body = dict(body)
    upstream_body["stream"] = False

    # Inject a token cap so buffered generations finish in bounded time.
    if subpath.startswith("chat/completions") and not upstream_body.get("max_tokens"):
        upstream_body["max_tokens"] = DEFAULT_MAX_TOKENS
    if subpath.startswith("responses") and not upstream_body.get("max_output_tokens"):
        upstream_body["max_output_tokens"] = DEFAULT_MAX_TOKENS

    q: "queue.Queue" = queue.Queue()
    threading.Thread(target=call_upstream,
                     args=(subpath, upstream_body, headers, q),
                     daemon=True).start()

    def generate():
        # heartbeat immediately so headers flush to the client
        yield b": keepalive\n\n"
        while True:
            try:
                kind, payload = q.get(timeout=HEARTBEAT_SECS)
                break
            except queue.Empty:
                yield b": keepalive\n\n"
                continue

        if kind == "error":
            yield sse("error", {"message": payload, "code": "shim_error"})
            return

        result = payload
        if subpath.startswith("chat/completions"):
            chunks = emit_chat_completions_sse(result)
        elif subpath.startswith("responses"):
            chunks = emit_responses_sse(result)
        else:
            chunks = [sse("data", result), b"data: [DONE]\n\n"]
        for chunk in chunks:
            yield chunk

    return Response(generate(), status=200, mimetype="text/event-stream",
                    headers={"Cache-Control": "no-cache",
                             "X-Accel-Buffering": "no"})


@app.route("/v1/models", methods=["GET"])
def models() -> Response:
    with httpx.Client(timeout=TIMEOUT) as client:
        up = client.get(f"{UPSTREAM_BASE}/models", headers=upstream_headers())
    return Response(up.content, status=up.status_code,
                    mimetype="application/json")


@app.route("/healthz", methods=["GET"])
def healthz() -> Response:
    return {"ok": True}, 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=LISTEN_PORT, threaded=True)
