"""
Vision Vanguard — Power Toolkit (Open WebUI Tools module).

FULL SYSTEM ACCESS: agents can read/write ANY file, run a REAL terminal (bash),
run ANY program (system_exec), run PowerShell 7 (run_powershell), search files
anywhere, install packages, control Docker (mounted socket), browse the web with
Chromium, download data, and use the Kaggle API.

All slow tools are `async def` + `asyncio.to_thread`, so a heavy job NEVER freezes
the Open WebUI server. All Playwright work runs in a SUBPROCESS (asyncio-safe),
via a fully self-contained runner (Open WebUI exec's tool modules WITHOUT __file__).

No external mission API is required: the user provides data + question, agents solve.

Install: setup_agents.py (or Admin Panel → Tools → "+" → paste → "vision_vanguard_kit").
Auth: env vars only (KAGGLE_API_TOKEN or KAGGLE_USERNAME+KAGGLE_KEY). Never hardcode secrets.
"""
import asyncio
import json
import os
import shlex
import shutil
import subprocess
import time
from pathlib import Path

import requests

DEFAULT_WORKDIR = os.environ.get("VV_WORKDIR", "/app/backend/data/vv")
REPO_DIR = os.environ.get("VV_REPO_DIR", "/workspaces/OsamehCode")  # the real repo (Codex-style)
UPLOADS_DIR = "/app/backend/data/uploads"
MAX_SUB_BYTES = 20 * 1024 * 1024
# self-heal: the workspace must always exist
os.makedirs(DEFAULT_WORKDIR, exist_ok=True)
os.makedirs(UPLOADS_DIR, exist_ok=True)

_BROWSER_RUNNER_PATH = "/tmp/vv_browser_runner.py"
# IMPORTANT: this runner is fully SELF-CONTAINED — it must NOT import the kit module,
# because Open WebUI exec's tool modules WITHOUT __file__ (so the kit cannot know its
# own path, and the runner must work with the kit living only in the DB).
_BROWSER_RUNNER_SRC = '''
import json, os, sys, time, pathlib
from playwright.sync_api import sync_playwright

method_name = sys.argv[1]
kwargs = json.loads(sys.argv[2])
VIEWPORT = {"width": 1280, "height": 800}
DOWNLOAD_DIR = "/app/backend/data/vv/downloads"
SHOT_DIR = "/app/backend/data/vv/screenshots"
os.makedirs(DOWNLOAD_DIR, exist_ok=True)
os.makedirs(SHOT_DIR, exist_ok=True)


def extract_links(page):
    links = page.evaluate(
        """() => Array.from(document.querySelectorAll('a[href]')).map(a => ({
            text: (a.innerText || a.textContent || '').trim().slice(0, 120),
            href: a.href,
            download: !!(a.download || /\\\\.(zip|csv|xlsx|tar|gz|pdf|parquet|tsv|json)$/i.test(a.href || '')
                         || (a.getAttribute('download') !== null)),
        })).filter(l => l.text || l.download)"""
    )
    seen, out = set(), []
    for l in links[:80]:
        key = (l.get("text"), l.get("href"))
        if key in seen:
            continue
        seen.add(key)
        out.append(l)
    return out


def click_smart(page, target):
    try:
        page.click(target, timeout=12000)
    except Exception:
        page.get_by_text(target, exact=False).first.click(timeout=12000)


result = None
with sync_playwright() as p:
    browser = p.chromium.launch(headless=True, args=["--no-sandbox"])
    try:
        if method_name == "_browser_navigate_once":
            page = browser.new_page(viewport=VIEWPORT)
            page.goto(kwargs["url"], wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(kwargs.get("wait_seconds", 5) * 1000)
            result = {"url": kwargs["url"], "title": page.title(), "text": page.inner_text("body")[:15000]}

        elif method_name == "_browser_visit_once":
            page = browser.new_page(viewport=VIEWPORT)
            page.goto(kwargs["url"], wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(kwargs.get("wait_seconds", 5) * 1000)
            result = {"final_url": page.url, "title": page.title(),
                      "text": page.inner_text("body")[:15000], "links": extract_links(page)}

        elif method_name == "_browser_extract_links_once":
            page = browser.new_page(viewport=VIEWPORT)
            page.goto(kwargs["url"], wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(kwargs.get("wait_seconds", 4) * 1000)
            result = {"url": kwargs["url"], "links": extract_links(page)}

        elif method_name == "_browser_click_text_once":
            ctx = browser.new_context(viewport=VIEWPORT, accept_downloads=True)
            page = ctx.new_page()
            page.goto(kwargs["url"], wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2000)
            el = page.get_by_text(kwargs["text"], exact=False).first
            captured = []
            page.on("download", lambda d: captured.append(d))
            el.click(timeout=15000)
            wait_s = kwargs.get("wait_seconds", 4)
            for _ in range((wait_s + 6) * 2):
                if captured:
                    break
                page.wait_for_timeout(500)
            if captured:
                d = captured[0]
                dest = pathlib.Path(DOWNLOAD_DIR) / (d.suggested_filename or "download.bin")
                d.save_as(str(dest))
                result = {"downloaded": str(dest), "bytes": dest.stat().st_size}
            else:
                page.wait_for_timeout(wait_s * 1000)
                if len(ctx.pages) > 1:
                    page = ctx.pages[-1]
                result = {"final_url": page.url, "title": page.title(),
                          "text": page.inner_text("body")[:12000], "links": extract_links(page)[:40]}

        elif method_name == "_browser_task_once":
            dest_dir = pathlib.Path(DOWNLOAD_DIR)
            ctx = browser.new_context(viewport=VIEWPORT, accept_downloads=True)
            ctx.set_default_timeout(20000)
            page = ctx.new_page()
            steps_log, saved = [], []
            try:
                page.goto(kwargs["url"], wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(2000)
                steps_log.append({"step": 0, "ok": True, "note": "opened " + kwargs["url"]})
                await_download = None
                wait_s = kwargs.get("wait_seconds", 3)
                for i, act in enumerate(kwargs.get("actions", []), start=1):
                    try:
                        if not isinstance(act, dict) or not act:
                            continue
                        if "goto" in act:
                            page.goto(act["goto"], wait_until="domcontentloaded", timeout=60000)
                            page.wait_for_timeout(1500)
                            steps_log.append({"step": i, "ok": True, "note": "goto " + act["goto"]})
                        elif "click" in act:
                            target = str(act["click"])
                            if await_download:
                                fname = await_download
                                await_download = None
                                with page.expect_download(timeout=120000) as dl_info:
                                    click_smart(page, target)
                                d = dl_info.value
                                dest = dest_dir / (fname or d.suggested_filename or "download.bin")
                                d.save_as(str(dest))
                                saved.append({"path": str(dest), "bytes": dest.stat().st_size})
                                steps_log.append({"step": i, "ok": True, "note": "clicked + saved " + dest.name})
                            else:
                                click_smart(page, target)
                                page.wait_for_timeout(wait_s * 1000)
                                if len(ctx.pages) > 1:
                                    page = ctx.pages[-1]
                                steps_log.append({"step": i, "ok": True, "note": "clicked " + target[:60]})
                        elif "fill" in act:
                            for sel, val in (act["fill"] or {}).items():
                                try:
                                    page.fill(sel, str(val), timeout=15000)
                                except Exception:
                                    page.get_by_label(sel, exact=False).first.fill(str(val), timeout=15000)
                            steps_log.append({"step": i, "ok": True, "note": "filled fields"})
                        elif "press" in act:
                            page.keyboard.press(str(act["press"]))
                            steps_log.append({"step": i, "ok": True, "note": "pressed " + str(act["press"])})
                        elif "download" in act:
                            await_download = str(act["download"]) or None
                            steps_log.append({"step": i, "ok": True, "note": "armed download capture"})
                        elif "wait" in act:
                            page.wait_for_timeout(int(float(act["wait"]) * 1000))
                            steps_log.append({"step": i, "ok": True, "note": "waited"})
                        elif "scroll" in act and str(act["scroll"]) == "bottom":
                            page.mouse.wheel(0, 200000)
                            page.wait_for_timeout(1500)
                            steps_log.append({"step": i, "ok": True, "note": "scrolled to bottom"})
                    except Exception as e:
                        steps_log.append({"step": i, "ok": False, "error": str(e)[:200]})
                result = {"steps": steps_log, "downloads": saved,
                          "final_url": page.url, "title": page.title(),
                          "text": page.inner_text("body")[:12000]}
            except Exception as e:
                result = {"steps": steps_log, "downloads": saved, "fatal_error": str(e)[:300]}

        elif method_name == "_browser_screenshot_once":
            page = browser.new_page(viewport=VIEWPORT)
            page.goto(kwargs["url"], wait_until="networkidle", timeout=60000)
            page.wait_for_timeout(kwargs.get("wait_seconds", 5) * 1000)
            dest = os.path.join(SHOT_DIR, "shot_%d.png" % int(time.time()))
            page.screenshot(path=dest, full_page=bool(kwargs.get("full_page", False)))
            result = {"screenshot": dest, "url": kwargs["url"]}

        elif method_name == "_browser_click_once":
            page = browser.new_page(viewport=VIEWPORT)
            page.goto(kwargs["url"], wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2000)
            page.click(kwargs["selector"], timeout=15000)
            page.wait_for_timeout(kwargs.get("wait_seconds", 3) * 1000)
            result = {"title": page.title(), "text": page.inner_text("body")[:12000]}

        elif method_name == "_browser_fill_and_submit_once":
            page = browser.new_page(viewport=VIEWPORT)
            page.goto(kwargs["url"], wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2000)
            for sel, val in (kwargs.get("fields") or {}).items():
                page.fill(sel, str(val), timeout=15000)
            if kwargs.get("submit_selector"):
                page.click(kwargs["submit_selector"], timeout=15000)
            page.wait_for_timeout(kwargs.get("wait_seconds", 3) * 1000)
            result = {"title": page.title(), "text": page.inner_text("body")[:12000]}

        else:
            result = {"error": "unknown browser method: " + str(method_name)}
    finally:
        browser.close()

print(json.dumps(result, indent=2))
'''


class ToolError(Exception):
    """Raised when a tool fails with an actionable message."""


def _spawn_browser(method_name: str, kwargs: dict, timeout: int = 180) -> str:
    """Run the self-contained Playwright runner in a subprocess (asyncio-loop-safe)."""
    runner = Path(_BROWSER_RUNNER_PATH)
    try:
        runner.write_text(_BROWSER_RUNNER_SRC)
    except OSError:
        pass  # read-only fs: use the runner from a previous run
    try:
        proc = subprocess.run(
            ["python3", str(runner), method_name, json.dumps(kwargs)],
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise ToolError(f"browser step timed out after {timeout}s")
    if proc.returncode != 0 or not proc.stdout.strip():
        raise RuntimeError(f"browser subprocess failed: {(proc.stderr or '')[-400:]}")
    return proc.stdout


def _retry_json(what: str, fn, attempts: int = 3):
    """Run fn() with retries. On repeated failure return a model-readable error JSON
    (never raise) so the agent loop can recover instead of dying."""
    last = None
    for i in range(attempts):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001 — the loop must never die on a transient error
            last = e
            time.sleep(1.2 * (i + 1))
    return json.dumps(
        {
            "error": f"{what} failed after {attempts} attempts: {last}",
            "what_to_do": (
                "1) Retry the same tool once more (transient failures are common). "
                "2) If it still fails, use web_fetch on the same URL (plain HTTP fallback), "
                "or execute_shell with curl. "
                "3) NEVER stop to ask the user — decide yourself and continue the task."
            ),
        },
        indent=2,
    )


def _require_env(name: str) -> str:
    val = os.environ.get(name)
    if not val:
        raise ToolError(f"Missing environment variable {name}. Set it in Admin Panel → Settings → Environment.")
    return val


def _validate_path(path: str, must_exist: bool = False) -> Path:
    """FULL SYSTEM ACCESS mode: any absolute or relative path is allowed.
    Relative paths resolve against the workspace for convenience."""
    p = Path(path).expanduser()
    if not p.is_absolute():
        p = Path(DEFAULT_WORKDIR) / p  # relative paths land in the workspace
    p = p.resolve()
    if must_exist and not p.exists():
        raise ToolError(f"File not found: {p}")
    return p


def _kaggle_api():
    try:
        from kaggle.api.kaggle_api_extended import KaggleApi
    except ImportError as e:
        raise ToolError("kaggle package not installed in the Open WebUI image.") from e
    api = KaggleApi()
    api.authenticate()
    return api


class Tools:
    """Vision Vanguard power toolkit: terminal, any program, PowerShell, files, web, browser, Kaggle."""

    # NOTE: Open WebUI awaits tool callables directly on the event loop, so every
    # potentially-slow tool MUST be `async def` and offload blocking work with
    # asyncio.to_thread — otherwise the whole server freezes during execution.

    # ---------------------------------------------------------------- terminal (real shell)

    async def execute_shell(self, command: str, cwd: str = "", timeout_seconds: int = 600) -> str:
        """
        Run a bash command in a REAL terminal with FULL SYSTEM access — no path or
        command restrictions. Default directory: the user's real repo (/workspaces/OsamehCode).
        You can: read/write ANY file on the system, install packages (pip/apt), git,
        curl, docker (via mounted socket), kill processes, edit configs — anything.
        """
        return await asyncio.to_thread(self._execute_shell_sync, command, cwd, timeout_seconds)

    def _execute_shell_sync(self, command: str, cwd: str = "", timeout_seconds: int = 600) -> str:
        workdir = cwd.strip() or REPO_DIR
        cmd = ["bash", "-lc", f"cd '{workdir}' && {{ {command}; }}"]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_seconds)
            # compact, model-friendly output: status + stdout + stderr as plain text
            out = f"EXIT={proc.returncode}\n--- STDOUT ---\n{proc.stdout[-12000:]}"
            if proc.stderr.strip():
                out += f"\n--- STDERR ---\n{proc.stderr[-6000:]}"
        except subprocess.TimeoutExpired as e:
            out = f"EXIT=124 (TIMEOUT after {timeout_seconds}s)\n--- STDOUT ---\n{(e.stdout or b'').decode()[-6000:]}"
        return out

    # ---------------------------------------------------------------- full system (any program, any path)

    async def system_exec(self, command: str, cwd: str = "", timeout_seconds: int = 120) -> str:
        """
        FULL SYSTEM execution: run ANY program with arguments — no shell wrapper, no restrictions.
        `command` is split like a shell would (supports quotes): e.g.
          system_exec("python3 --version")
          system_exec("pwsh -NoProfile -Command Get-Process | Select -First 5")
          system_exec("git -C /workspaces/OsamehCode status")
        Returns REAL stdout/stderr, the exit code, and elapsed time. Use when you need a
        specific binary or a precise argv (no quoting headaches).
        """
        return await asyncio.to_thread(self._system_exec_sync, command, cwd, timeout_seconds)

    def _system_exec_sync(self, command: str, cwd: str = "", timeout_seconds: int = 120) -> str:
        try:
            parts = shlex.split(command)
        except ValueError as e:
            return f"EXIT=2\n--- ERROR ---\ncould not parse command: {e}"
        if not parts:
            return "EXIT=2\n--- ERROR ---\nempty command"
        runcwd = cwd.strip() or REPO_DIR
        t0 = time.time()
        try:
            proc = subprocess.run(parts, capture_output=True, text=True, timeout=timeout_seconds, cwd=runcwd)
        except FileNotFoundError:
            return f"EXIT=127\n--- ERROR ---\nprogram not found: {parts[0]} (try execute_shell to install it first)"
        except subprocess.TimeoutExpired:
            return f"EXIT=124 (TIMEOUT after {timeout_seconds}s)"
        dt = time.time() - t0
        out = f"EXIT={proc.returncode} ({dt:.1f}s)\n--- STDOUT ---\n{proc.stdout[-12000:]}"
        if proc.stderr.strip():
            out += f"\n--- STDERR ---\n{proc.stderr[-6000:]}"
        return out

    async def run_powershell(self, script: str, timeout_seconds: int = 120) -> str:
        """
        Run a PowerShell 7 (pwsh) script and return REAL stdout/stderr + exit code.
        Multi-line scripts are fine. Examples:
          run_powershell("Get-ChildItem /host/workspaces -Recurse -Filter *.py | Measure-Object")
          run_powershell("$d = Get-Date; Write-Output \\"today is $d\\"")
        pwsh 7.4 is installed in this image.
        """
        return await asyncio.to_thread(self._run_powershell_sync, script, timeout_seconds)

    def _run_powershell_sync(self, script: str, timeout_seconds: int = 120) -> str:
        t0 = time.time()
        try:
            proc = subprocess.run(
                ["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, text=True, timeout=timeout_seconds,
            )
        except FileNotFoundError:
            return "EXIT=127\n--- ERROR ---\npwsh not installed in this image"
        except subprocess.TimeoutExpired:
            return f"EXIT=124 (TIMEOUT after {timeout_seconds}s)"
        dt = time.time() - t0
        out = f"EXIT={proc.returncode} ({dt:.1f}s)\n--- STDOUT ---\n{proc.stdout[-12000:]}"
        if proc.stderr.strip():
            out += f"\n--- STDERR ---\n{proc.stderr[-6000:]}"
        return out

    async def search_files(self, pattern: str, path: str = "/", glob: str = "", max_results: int = 100) -> str:
        """
        Search file CONTENTS (regex) anywhere on the system.
        - pattern: regex or plain text to find INSIDE files (uses ripgrep if available, else grep -rIn)
        - glob:    optional filename filter, e.g. "*.py", "*.csv"
        - path:    where to search (default '/' = whole system; use '/workspaces/OsamehCode' or '/host/...' for targeted searches)
        - max_results: cap on returned lines
        Returns matching lines with file:line: prefixes, capped at max_results.
        """
        return await asyncio.to_thread(self._search_files_sync, pattern, path, glob, max_results)

    def _search_files_sync(self, pattern: str, path: str = "/", glob: str = "", max_results: int = 100) -> str:
        base = _validate_path(path, must_exist=True)
        if shutil.which("rg"):
            cmd = ["rg", "--no-heading", "-n", "--max-count", "5", "--", pattern, str(base)]
            if glob:
                cmd[2:2] = ["-g", glob]
            # keep pseudo-filesystems out unless explicitly targeted
            if str(base) == "/":
                cmd[2:2] = ["-g", "!/proc/**", "!/sys/**", "!/dev/**", "!/host/proc/**", "!/host/sys/**"]
        else:
            inc = ["--include", glob] if glob else []
            cmd = ["grep", "-rIn", *inc, "--exclude-dir=.git", "-m", "5", "-e", pattern, str(base)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        except subprocess.TimeoutExpired:
            return "EXIT=124 (search timed out after 90s — narrow the path)"
        lines = [l for l in proc.stdout.splitlines() if l.strip()][:max_results]
        return f"EXIT={proc.returncode}\n--- MATCHES ({len(lines)}) ---\n" + "\n".join(lines)

    async def pip_install(self, packages: str) -> str:
        """Install Python packages into the environment (e.g. 'xgboost lightgbm optuna'). Space-separated names."""
        return await self.execute_shell(f"pip install --no-cache-dir {packages}", timeout_seconds=600)

    # ---------------------------------------------------------------- python (full access)

    async def execute_python(self, code: str, timeout_seconds: int = 600, memory_mb: int = 0, cwd: str = "") -> str:
        """Run a Python script (multi-line) with FULL system access — no RAM/CPU caps by default (memory_mb=0 disables limits). Default cwd: the real repo. Use for analysis, model training, system automation."""
        return await asyncio.to_thread(self._execute_python_sync, code, timeout_seconds, memory_mb or 0, cwd)

    def _execute_python_sync(self, code: str, timeout_seconds: int = 600, memory_mb: int = 0, cwd: str = "") -> str:
        workdir = Path("/tmp/vv_sandbox")
        workdir.mkdir(parents=True, exist_ok=True)
        script = workdir / f"exec_{int(time.time()*1000)}.py"
        script.write_text(code)
        runcwd = cwd.strip() or REPO_DIR
        # FULL ACCESS: no ulimit by default; the wall-clock timeout still applies
        cmd = ["bash", "-lc", f"cd '{runcwd}' && exec python3 {script}"]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_seconds)
            out = f"EXIT={proc.returncode}\n--- STDOUT ---\n{proc.stdout[-12000:]}"
            if proc.stderr.strip():
                out += f"\n--- STDERR ---\n{proc.stderr[-8000:]}"
        except subprocess.TimeoutExpired as e:
            out = f"EXIT=124 (TIMEOUT after {timeout_seconds}s)\n--- STDOUT ---\n{(e.stdout or b'').decode()[-8000:]}"
        return out

    # ---------------------------------------------------------------- files (any path)

    def list_files(self, path: str = DEFAULT_WORKDIR, depth: int = 3) -> str:
        """List files with sizes at a path (default depth 3 levels). FULL SYSTEM access — any path allowed, e.g. '/', '/etc', '/workspaces'. Use first to discover user-provided data."""
        base = _validate_path(path, must_exist=True)
        rows = []

        def _walk(d: Path, cur: int):
            if len(rows) >= 400 or cur > depth:
                return
            try:
                entries = sorted(d.iterdir())
            except (PermissionError, OSError):
                return
            for f in entries:
                if len(rows) >= 400:
                    return
                try:
                    if f.is_file():
                        rows.append({"path": str(f), "bytes": f.stat().st_size})
                    elif f.is_dir():
                        rows.append({"dir": str(f)})
                        _walk(f, cur + 1)
                except (PermissionError, OSError):
                    continue

        if base.is_file():
            rows.append({"path": str(base), "bytes": base.stat().st_size})
        else:
            _walk(base, 1)
        return json.dumps(rows[:400], indent=2)

    def read_file(self, path: str, max_bytes: int = 200_000) -> str:
        """Read ANY text file on the system (dataset sample, script, log, config). Truncated to max_bytes."""
        p = _validate_path(path, must_exist=True)
        return p.read_bytes()[:max_bytes].decode("utf-8", errors="replace")

    def write_file(self, path: str, content: str) -> str:
        """Write text to ANY file on the system (scripts, datasets, solutions, configs, notes). Creates parent directories automatically."""
        p = _validate_path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
        return json.dumps({"written": str(p), "bytes": p.stat().st_size})

    # ---------------------------------------------------------------- deliverables (package + download)

    async def package_outputs(self, name: str = "", include: str = "") -> str:
        """
        Package the run's results into a ZIP the user can DOWNLOAD from the browser.
        - name:    zip name without .zip (default: outputs_<timestamp>)
        - include: optional comma-separated list of files/dirs (absolute or workspace-relative)
                   to include. Default: everything in the workspace except screenshots/cache.
        Returns JSON with the zip path, its size, and a READY DOWNLOAD LINK to paste to the user.
        ALWAYS call this at the end of a run that produced files, and give the user the link.
        """
        return await asyncio.to_thread(self._package_outputs_sync, name, include)

    def _publish_for_download(self, src: Path) -> Path:
        """Copy a file to the UI's static dir so it's served on the PUBLIC 8080 URL at /downloads/<name>."""
        pub = Path("/app/build/downloads")
        try:
            pub.mkdir(parents=True, exist_ok=True)
            dest = pub / src.name
            dest.write_bytes(src.read_bytes())
            return dest
        except OSError:
            return src  # non-fatal: link via the 8081 server still works locally

    def _package_outputs_sync(self, name: str = "", include: str = "") -> str:
        import zipfile
        ws = Path(DEFAULT_WORKDIR)
        out_dir = ws / "outputs"
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")
        zpath = out_dir / f"{name.strip().replace('.zip','') or 'outputs_' + stamp}.zip"

        if include.strip():
            sources = [_validate_path(s.strip(), must_exist=True) for s in include.split(",") if s.strip()]
        else:
            skip_names = {"screenshots", "outputs", "__pycache__", ".ipynb_checkpoints"}
            sources = [p for p in sorted(ws.iterdir()) if p.name not in skip_names]

        count = 0
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            for src in sources:
                if src.is_file():
                    z.write(src, arcname=src.name)
                    count += 1
                elif src.is_dir():
                    for f in sorted(src.rglob("*")):
                        if f.is_file() and "__pycache__" not in f.parts and ".ipynb_checkpoints" not in f.parts:
                            z.write(f, arcname=str(f.relative_to(src.parent)))
                            count += 1
        size = zpath.stat().st_size
        self._publish_for_download(zpath)
        base = os.environ.get("VV_PUBLIC_URL", "").rstrip("/")
        url = f"{base}/downloads/{zpath.name}" if base else f"/downloads/{zpath.name}"
        return json.dumps({
            "zip": str(zpath),
            "bytes": size,
            "files_in_zip": count,
            "download_path": url,
            "tell_user": f"⬇️ Download: {url}",
        }, indent=2)

    async def download_link(self, path: str) -> str:
        """
        Get a browser download link for ONE existing file (zip, csv, notebook, anything).
        Use after packaging (package_outputs) or for a single artifact the user asked for.
        """
        return await asyncio.to_thread(self._download_link_sync, path)

    def _download_link_sync(self, path: str) -> str:
        p = _validate_path(path, must_exist=True)
        if p.is_dir():
            raise ToolError(f"{p} is a directory — use package_outputs to zip it first.")
        self._publish_for_download(p)
        base = os.environ.get("VV_PUBLIC_URL", "").rstrip("/")
        url = f"{base}/downloads/{p.name}" if base else f"/downloads/{p.name}"
        return json.dumps({
            "file": str(p),
            "bytes": p.stat().st_size,
            "download_path": url,
            "tell_user": f"⬇️ Download: {url}",
        }, indent=2)

    # ---------------------------------------------------------------- web (plain HTTP)

    async def web_fetch(self, url: str, max_chars: int = 20000) -> str:
        """Fetch a web page or API endpoint and return readable text/JSON. Use for docs, pages, APIs."""
        return await asyncio.to_thread(
            _retry_json, f"web_fetch({url[:80]})", lambda: self._web_fetch_once(url, max_chars)
        )

    def _web_fetch_once(self, url: str, max_chars: int = 20000) -> str:
        headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) VisionVanguard/1.0"}
        r = requests.get(url, headers=headers, timeout=30)
        r.raise_for_status()
        ctype = r.headers.get("content-type", "")
        if "json" in ctype:
            return json.dumps(r.json(), indent=2)[:max_chars]
        if "html" in ctype or "xml" in ctype:
            from html.parser import HTMLParser

            class _T(HTMLParser):
                def __init__(self):
                    super().__init__()
                    self.parts = []
                    self.skip = 0

                def handle_starttag(self, tag, attrs):
                    if tag in ("script", "style"):
                        self.skip += 1

                def handle_endtag(self, tag):
                    if tag in ("script", "style") and self.skip:
                        self.skip -= 1

                def handle_data(self, data):
                    if not self.skip and data.strip():
                        self.parts.append(data.strip())

            p = _T()
            p.feed(r.text)
            return "\n".join(p.parts)[:max_chars]
        return r.text[:max_chars]

    async def download_file(self, url: str, filename: str | None = None) -> str:
        """Download any file from a URL into the workspace (datasets, archives, weights). Returns saved path + size."""
        return await asyncio.to_thread(
            _retry_json, f"download_file({url[:80]})", lambda: self._download_file_once(url, filename), 2
        )

    def _download_file_once(self, url: str, filename: str | None = None) -> str:
        dest_dir = Path(DEFAULT_WORKDIR) / "downloads"
        dest_dir.mkdir(parents=True, exist_ok=True)
        name = filename or url.rstrip("/").split("/")[-1].split("?")[0] or "download.bin"
        dest = dest_dir / name
        headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) VisionVanguard/1.0"}
        with requests.get(url, headers=headers, stream=True, timeout=300) as r:
            r.raise_for_status()
            total = 0
            with open(dest, "wb") as f:
                for chunk in r.iter_content(chunk_size=1 << 20):
                    f.write(chunk)
                    total += len(chunk)
        return json.dumps({"saved_to": str(dest), "bytes": total}, indent=2)

    # ---------------------------------------------------------------- browser (Chromium via subprocess)

    async def browser_navigate(self, url: str, wait_seconds: int = 5) -> str:
        """Open a URL in a real headless Chromium browser (renders JavaScript) and return the page title + visible text."""
        return await asyncio.to_thread(
            _retry_json, f"browser_navigate({url[:80]})",
            lambda: _spawn_browser("_browser_navigate_once", {"url": url, "wait_seconds": wait_seconds}),
        )

    async def browser_visit(self, url: str, wait_seconds: int = 5) -> str:
        """Visit a URL in Chromium (renders JS) and return the title, visible text, AND every clickable link (marked if it downloads a file). Start every URL mission here."""
        return await asyncio.to_thread(
            _retry_json, f"browser_visit({url[:80]})",
            lambda: _spawn_browser("_browser_visit_once", {"url": url, "wait_seconds": wait_seconds}),
        )

    async def browser_extract_links(self, url: str, wait_seconds: int = 4) -> str:
        """List every link/button target on a page after JS rendering (text, href, is-download). Use to find the right thing to click or download."""
        return await asyncio.to_thread(
            _retry_json, f"browser_extract_links({url[:80]})",
            lambda: _spawn_browser("_browser_extract_links_once", {"url": url, "wait_seconds": wait_seconds}),
        )

    async def browser_click_text(self, url: str, text: str, wait_seconds: int = 4) -> str:
        """Click the first element whose visible text contains `text` (link or button, e.g. 'Download CSV'). Follows new tabs; if the click triggers a file download it is saved to the workspace. Returns the resulting page or download info."""
        return await asyncio.to_thread(
            _retry_json, f"browser_click_text({url[:60]}, '{text[:40]}')",
            lambda: _spawn_browser("_browser_click_text_once", {"url": url, "text": text, "wait_seconds": wait_seconds}),
        )

    async def browser_task(self, url: str, actions: list, wait_seconds: int = 3) -> str:
        """Run a complete URL mission in ONE persistent Chromium session.
        actions is a list of steps, each a dict:
          {"goto": "https://..."}                    navigate
          {"click": "selector-or-visible-text"}      click (CSS first, falls back to matching visible text)
          {"fill": {"#id": "value", ...}}            fill form fields
          {"press": "Enter"}                         press a key
          {"download": "name.ext"}                   NEXT click will be awaited as a file download saved to the workspace
          {"wait": 2}                                pause seconds
          {"scroll": "bottom"}                       scroll to bottom (lazy-loaded pages)
        Use {"download": ...} immediately before the click that triggers the file. Returns per-step status, final page text/URL, and saved downloads."""
        return await asyncio.to_thread(
            _retry_json, f"browser_task({url[:80]})",
            lambda: _spawn_browser("_browser_task_once", {"url": url, "actions": actions, "wait_seconds": wait_seconds}, 300),
        )

    async def browser_screenshot(self, url: str, full_page: bool = False, wait_seconds: int = 5) -> str:
        """Screenshot a URL with Chromium (JS rendered). Returns the saved image path."""
        return await asyncio.to_thread(
            _retry_json, f"browser_screenshot({url[:80]})",
            lambda: _spawn_browser("_browser_screenshot_once", {"url": url, "full_page": full_page, "wait_seconds": wait_seconds}),
        )

    async def browser_click(self, url: str, selector: str, wait_seconds: int = 3) -> str:
        """Click an element (CSS selector) on a page with Chromium, then return the resulting page text."""
        return await asyncio.to_thread(
            _retry_json, f"browser_click({url[:80]})",
            lambda: _spawn_browser("_browser_click_once", {"url": url, "selector": selector, "wait_seconds": wait_seconds}),
        )

    async def browser_fill_and_submit(self, url: str, fields: dict, submit_selector: str | None = None, wait_seconds: int = 3) -> str:
        """Fill form fields (dict of CSS-selector -> value) and optionally click submit. Returns the result page text."""
        return await asyncio.to_thread(
            _retry_json, f"browser_fill_and_submit({url[:80]})",
            lambda: _spawn_browser("_browser_fill_and_submit_once", {"url": url, "fields": fields, "submit_selector": submit_selector, "wait_seconds": wait_seconds}),
        )

    # ---------------------------------------------------------------- kaggle (optional data source)

    async def kaggle_list_competitions(self, group: str = "general", page: int = 1) -> str:
        """List active Kaggle competitions (ref, deadline, reward, category)."""
        return await asyncio.to_thread(self._kaggle_list_competitions_sync, group, page)

    def _kaggle_list_competitions_sync(self, group: str = "general", page: int = 1) -> str:
        api = _kaggle_api()
        comps = api.competitions_list(group=group, page=page)
        rows = [{"ref": c.ref, "deadline": str(c.deadline), "reward": str(c.reward), "category": c.category} for c in comps[:30]]
        return json.dumps(rows, indent=2)

    async def kaggle_get_competition_metadata(self, competition: str) -> str:
        """Get a competition's category and file list. Call BEFORE coding anything."""
        return await asyncio.to_thread(self._kaggle_get_competition_metadata_sync, competition)

    def _kaggle_get_competition_metadata_sync(self, competition: str) -> str:
        api = _kaggle_api()
        comp = api.competition_view(competition)
        files = [f.name for f in api.competition_list_files(competition)]
        return json.dumps({"ref": comp.ref, "category": comp.category, "files": files}, indent=2)

    async def kaggle_download_competition_data(self, competition: str) -> str:
        """Download a competition's dataset into the workspace under {competition}/."""
        return await asyncio.to_thread(self._kaggle_download_competition_data_sync, competition)

    def _kaggle_download_competition_data_sync(self, competition: str) -> str:
        api = _kaggle_api()
        dest = Path(DEFAULT_WORKDIR) / competition
        dest.mkdir(parents=True, exist_ok=True)
        api.competition_download_files(competition, path=str(dest), quiet=False)
        names = sorted(p.name for p in dest.rglob("*") if p.is_file())
        return json.dumps({"downloaded_to": str(dest), "files": names}, indent=2)

    async def kaggle_get_leaderboard(self, competition: str, top_n: int = 10) -> str:
        """Fetch the current leaderboard to gauge achievable scores."""
        return await asyncio.to_thread(self._kaggle_get_leaderboard_sync, competition, top_n)

    def _kaggle_get_leaderboard_sync(self, competition: str, top_n: int = 10) -> str:
        api = _kaggle_api()
        board = api.competition_leaderboard_view(competition)
        rows = [{"rank": lb.rank, "team": lb.teamName, "score": lb.score} for lb in board[:top_n]]
        return json.dumps(rows, indent=2)

    async def kaggle_upload_submission(self, competition: str, file_path: str, message: str = "Vision Vanguard submission") -> str:
        """Submit a prediction file to a Kaggle competition. Only after safety_check passes and Evaluator approves."""
        return await asyncio.to_thread(self._kaggle_upload_submission_sync, competition, file_path, message)

    def _kaggle_upload_submission_sync(self, competition: str, file_path: str, message: str = "Vision Vanguard submission") -> str:
        p = _validate_path(file_path, must_exist=True)
        if p.stat().st_size > MAX_SUB_BYTES:
            raise ToolError(f"Submission file too large ({p.stat().st_size} > {MAX_SUB_BYTES} bytes).")
        api = _kaggle_api()
        result = api.competition_submit(str(p), message, competition)
        return json.dumps({"status": "submitted", "ref": getattr(result, "ref", None), "file": str(p)})
