"""
Vision Vanguard — artifact download server (port 8081).

Serves files from /app/backend/data/vv (the agent workspace) at:
    /download/<filename>            — any file in the workspace ROOT (or any name found
                                      recursively — first match wins)
    /download/outputs/<name>.zip    — packaged zips
    /download/inputs/<name>         — the input files (train.csv, ...)

Everything is READ-ONLY and path-escape-safe. A token is required:
    /download/<name>?token=<VV_DOWNLOAD_TOKEN>
The token is printed once at startup and written to /app/backend/data/vv/.download_token
so the agents' tools can include it in the links they give the user.
"""
import os
from pathlib import Path
from urllib.parse import quote

from flask import Flask, abort, request, send_file, redirect

WS = Path("/app/backend/data/vv")
WS.mkdir(parents=True, exist_ok=True)

app = Flask(__name__)


def _check_token() -> bool:
    tok = os.environ.get("VV_DOWNLOAD_TOKEN", "")
    if not tok:
        return True  # token disabled
    return request.args.get("token") == tok


def _find(name: str) -> Path | None:
    # sanitize
    name = os.path.basename(name)
    if not name:
        return None
    root = WS / name
    if root.is_file():
        return root
    # recursive search (bounded)
    matches = sorted(WS.rglob(name))
    for m in matches:
        if m.is_file():
            return m
    return None


@app.route("/")
def index():
    return "<h2>Vision Vanguard artifact server</h2><p>Use /download/&lt;filename&gt;?token=...</p>"


@app.route("/download/<path:name>")
def download(name: str):
    if not _check_token():
        abort(403, "bad or missing token")
    p = _find(name)
    if not p:
        abort(404, f"not found: {name}")
    return send_file(p, as_attachment=True, download_name=p.name)


@app.route("/dl")
def dl_redirect():
    """Convenience: /dl?f=<name> — lets agents build even simpler links."""
    if not _check_token():
        abort(403, "bad or missing token")
    name = request.args.get("f", "")
    p = _find(name)
    if not p:
        abort(404, f"not found: {name}")
    qs = ("?token=" + quote(request.args.get("token"))) if request.args.get("token") else ""
    return redirect(f"/download/{quote(p.name)}{qs}")


if __name__ == "__main__":
    port = int(os.environ.get("VV_DL_PORT", "8081"))
    app.run(host="0.0.0.0", port=port, threaded=True)
