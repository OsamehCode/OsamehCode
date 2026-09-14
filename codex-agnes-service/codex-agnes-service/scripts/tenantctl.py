#!/usr/bin/env python3
"""Root-only lifecycle manager for Codex SSH tenants.

The Agnes upstream credential never crosses this process boundary. Each tenant
receives a revocable LiteLLM virtual key scoped to agnes-2.5-flash.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import datetime as dt
import json
import os
import pathlib
import re
import shlex
import subprocess
import sys
import tempfile
import urllib.parse

try:
    import pwd  # type: ignore[import-not-found]
except ImportError:  # Allows pure validation tests to run off Linux.
    pwd = None
try:
    import fcntl  # type: ignore[import-not-found]
except ImportError:
    fcntl = None

STATE_FILE = pathlib.Path(os.getenv("CODEX_TENANT_STATE", "/var/lib/codex-service/tenants.json"))
COMPOSE_FILE = pathlib.Path(os.getenv("CODEX_COMPOSE_FILE", "/opt/codex-service/deploy/compose.yaml"))
SECRETS_FILE = pathlib.Path(os.getenv("CODEX_SECRETS_FILE", "/etc/codex-service/secrets.env"))
LOCK_FILE = pathlib.Path(os.getenv("CODEX_TENANT_LOCK", "/run/lock/codex-tenantctl.lock"))
MODEL = "agnes-2.5-flash"
GROUP = "codex-tenants"
USERNAME_RE = re.compile(r"^codex_[a-z][a-z0-9_]{1,23}$")
SSH_KEY_TYPES = {
    "ssh-ed25519",
    "ecdsa-sha2-nistp256",
    "ecdsa-sha2-nistp384",
    "ecdsa-sha2-nistp521",
    "sk-ssh-ed25519@openssh.com",
    "sk-ecdsa-sha2-nistp256@openssh.com",
}
PLANS = {
    "starter": {"rpm": 20, "tpm": 500_000, "parallel": 2, "cpu": "200%", "memory": "4G", "tasks": 512},
    "team": {"rpm": 60, "tpm": 1_500_000, "parallel": 5, "cpu": "400%", "memory": "8G", "tasks": 1024},
    "pro": {"rpm": 120, "tpm": 3_000_000, "parallel": 10, "cpu": "800%", "memory": "16G", "tasks": 2048},
}


class TenantError(RuntimeError):
    pass


def require_root() -> None:
    if pwd is None:
        raise TenantError("tenantctl account operations require Linux")
    if os.geteuid() != 0:
        raise TenantError("tenantctl must run as root")


@contextlib.contextmanager
def operation_lock():
    """Serialize timer, payment webhook, and manual lifecycle operations."""
    if fcntl is None:
        yield
        return
    LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOCK_FILE.open("a+", encoding="utf-8") as handle:
        os.chmod(LOCK_FILE, 0o600)
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def validate_username(value: str) -> str:
    if not USERNAME_RE.fullmatch(value):
        raise TenantError("username must match codex_[a-z][a-z0-9_]{1,23}")
    return value


def validate_ssh_key(value: str) -> str:
    value = value.strip()
    parts = value.split(maxsplit=2)
    if len(parts) not in (2, 3) or parts[0] not in SSH_KEY_TYPES:
        raise TenantError("use one option-free Ed25519, ECDSA, or FIDO OpenSSH public key")
    try:
        decoded = base64.b64decode(parts[1], validate=True)
    except Exception as exc:
        raise TenantError("SSH public key payload is not valid base64") from exc
    if len(decoded) < 32:
        raise TenantError("SSH public key payload is too short")
    return value


def render_codex_config(api_base_url: str) -> str:
    parsed = urllib.parse.urlparse(api_base_url)
    if (
        parsed.scheme != "https"
        or not parsed.netloc
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise TenantError("API base URL must be an https origin")
    origin = f"https://{parsed.netloc}"
    return (
        f'model = "{MODEL}"\n'
        'model_provider = "agnes-provider"\n'
        'sandbox_mode = "workspace-write"\n'
        'approval_policy = "on-request"\n'
        'model_context_window = 524288\n\n'
        '[model_providers.agnes-provider]\n'
        'name = "Agnes Provider"\n'
        f'base_url = "{origin}/v1"\n'
        'env_key = "AGNES_API_KEY"\n'
        'wire_api = "responses"\n\n'
        '[shell_environment_policy]\n'
        'inherit = "core"\n'
        'exclude = ["AGNES_API_KEY", "LITELLM_MASTER_KEY", "AGNES_UPSTREAM_API_KEY"]\n'
    )


def read_state() -> dict:
    if not STATE_FILE.exists() or STATE_FILE.stat().st_size == 0:
        return {"version": 1, "tenants": {}}
    with STATE_FILE.open("r", encoding="utf-8") as handle:
        state = json.load(handle)
    if state.get("version") != 1 or not isinstance(state.get("tenants"), dict):
        raise TenantError("unsupported or corrupt tenant state")
    return state


def write_state(state: dict) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, temp_name = tempfile.mkstemp(prefix="tenants.", dir=STATE_FILE.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(state, handle, sort_keys=True, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp_name, 0o600)
        os.replace(temp_name, STATE_FILE)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def run(*args: str, input_text: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(args, input=input_text, text=True, check=True, capture_output=True)


def litellm_admin(path: str, payload: dict) -> dict:
    helper = r'''
import json, os, sys, urllib.request
body = sys.stdin.buffer.read()
req = urllib.request.Request(
    "http://127.0.0.1:4000" + sys.argv[1], data=body, method="POST",
    headers={"Authorization": "Bearer " + os.environ["LITELLM_MASTER_KEY"], "Content-Type": "application/json"},
)
with urllib.request.urlopen(req, timeout=30) as response:
    sys.stdout.buffer.write(response.read())
'''
    result = run(
        "docker", "compose", "--env-file", str(SECRETS_FILE), "-f", str(COMPOSE_FILE), "exec", "-T",
        "litellm", "python", "-c", helper, path,
        input_text=json.dumps(payload),
    )
    return json.loads(result.stdout)


def generate_virtual_key(username: str, plan_name: str, days: int) -> str:
    plan = PLANS[plan_name]
    response = litellm_admin(
        "/key/generate",
        {
            "models": [MODEL],
            "duration": f"{days}d",
            "key_alias": username,
            "rpm_limit": plan["rpm"],
            "tpm_limit": plan["tpm"],
            "max_parallel_requests": plan["parallel"],
            "metadata": {"tenant": username, "plan": plan_name, "product": "codex-agnes"},
        },
    )
    key = response.get("key")
    if not isinstance(key, str) or not key.startswith("sk-"):
        raise TenantError("LiteLLM did not return a virtual key")
    return key


def delete_virtual_key(key: str | None) -> None:
    if key:
        litellm_admin("/key/delete", {"keys": [key]})


def account_expiry(days: int) -> tuple[str, str]:
    now = dt.datetime.now(dt.timezone.utc)
    expires = now + dt.timedelta(days=days)
    return expires.isoformat(), expires.date().isoformat()


def write_owned(path: pathlib.Path, content: str, uid: int, gid: int, mode: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    os.chown(path, uid, gid)
    os.chmod(path, mode)


def configure_home(username: str, ssh_key: str, virtual_key: str, api_url: str) -> None:
    assert pwd is not None
    record = pwd.getpwnam(username)
    home = pathlib.Path(record.pw_dir)
    os.chown(home, record.pw_uid, record.pw_gid)
    os.chmod(home, 0o700)
    ssh_dir = home / ".ssh"
    codex_dir = home / ".codex"
    credentials_dir = home / ".config" / "codex-service"
    workspace = home / "workspace"
    for directory, mode in ((ssh_dir, 0o700), (codex_dir, 0o700), (credentials_dir, 0o700), (workspace, 0o700)):
        directory.mkdir(parents=True, exist_ok=True)
        os.chown(directory, record.pw_uid, record.pw_gid)
        os.chmod(directory, mode)
    write_owned(ssh_dir / "authorized_keys", ssh_key + "\n", record.pw_uid, record.pw_gid, 0o600)
    write_owned(codex_dir / "config.toml", render_codex_config(api_url), record.pw_uid, record.pw_gid, 0o600)
    env_text = "AGNES_API_KEY=" + shlex.quote(virtual_key) + "\nexport AGNES_API_KEY\n"
    write_owned(credentials_dir / "env", env_text, record.pw_uid, record.pw_gid, 0o600)
    profile = home / ".profile"
    marker = "# codex-service managed block"
    block = (
        f"\n{marker}\n"
        'if [ -r "$HOME/.config/codex-service/env" ]; then . "$HOME/.config/codex-service/env"; fi\n'
        'if [ -d "$HOME/workspace" ]; then cd "$HOME/workspace"; fi\n'
    )
    existing = profile.read_text(encoding="utf-8") if profile.exists() else ""
    if marker not in existing:
        write_owned(profile, existing + block, record.pw_uid, record.pw_gid, 0o600)


def apply_limits(username: str, plan_name: str) -> None:
    assert pwd is not None
    uid = pwd.getpwnam(username).pw_uid
    plan = PLANS[plan_name]
    dropin = pathlib.Path(f"/etc/systemd/system/user-{uid}.slice.d/50-codex-limits.conf")
    content = (
        "[Slice]\n"
        f"CPUQuota={plan['cpu']}\n"
        f"MemoryMax={plan['memory']}\n"
        f"TasksMax={plan['tasks']}\n"
    )
    dropin.parent.mkdir(parents=True, exist_ok=True)
    dropin.write_text(content, encoding="utf-8")
    os.chmod(dropin, 0o644)
    run("systemctl", "daemon-reload")


def cmd_create(args: argparse.Namespace) -> None:
    require_root()
    username = validate_username(args.username)
    ssh_key = validate_ssh_key(pathlib.Path(args.ssh_key_file).read_text(encoding="utf-8"))
    run("ssh-keygen", "-l", "-f", args.ssh_key_file)
    state = read_state()
    if username in state["tenants"]:
        raise TenantError(f"tenant {username} already exists")
    try:
        pwd.getpwnam(username)
    except KeyError:
        pass
    else:
        raise TenantError(f"Linux user {username} already exists")

    virtual_key = generate_virtual_key(username, args.plan, args.days)
    user_created = False
    try:
        run("useradd", "--create-home", "--shell", "/bin/bash", "--gid", GROUP, username)
        user_created = True
        configure_home(username, ssh_key, virtual_key, args.api_url)
        apply_limits(username, args.plan)
        expires_at, expiry_date = account_expiry(args.days)
        run("chage", "--expiredate", expiry_date, username)
        state["tenants"][username] = {
            "status": "active", "plan": args.plan, "expires_at": expires_at,
            "virtual_key": virtual_key, "api_url": args.api_url,
        }
        write_state(state)
    except Exception:
        try:
            delete_virtual_key(virtual_key)
        except Exception as rollback_error:
            print(f"tenantctl: warning: virtual-key rollback failed: {type(rollback_error).__name__}", file=sys.stderr)
        if user_created:
            subprocess.run(["userdel", "--remove", username], check=False)
        raise
    print(json.dumps({"tenant": username, "status": "active", "plan": args.plan, "expires_at": expires_at}))


def suspend(username: str, state: dict, reason: str) -> str:
    tenant = state["tenants"].get(username)
    if tenant is None:
        raise TenantError(f"unknown tenant {username}")
    if tenant["status"] == "suspended" and not tenant.get("virtual_key"):
        return "suspended"

    # Fail closed locally before contacting the gateway. An unavailable gateway
    # must never leave an expired SSH account usable.
    run("usermod", "--lock", username)
    run("chage", "--expiredate", "1", username)
    credentials = pathlib.Path(pwd.getpwnam(username).pw_dir) / ".config/codex-service/env"
    if credentials.exists():
        credentials.write_text("# subscription suspended\n", encoding="utf-8")
    try:
        delete_virtual_key(tenant.get("virtual_key"))
    except Exception as exc:
        tenant.update(
            {
                "status": "suspended_pending_revoke",
                "suspend_reason": reason,
                "last_revoke_error": type(exc).__name__,
            }
        )
        return "suspended_pending_revoke"
    tenant.update({"status": "suspended", "virtual_key": None, "suspend_reason": reason})
    tenant.pop("last_revoke_error", None)
    return "suspended"


def cmd_suspend(args: argparse.Namespace) -> None:
    require_root()
    username = validate_username(args.username)
    state = read_state()
    status = suspend(username, state, args.reason)
    write_state(state)
    print(json.dumps({"tenant": username, "status": status}))


def cmd_renew(args: argparse.Namespace) -> None:
    require_root()
    username = validate_username(args.username)
    state = read_state()
    tenant = state["tenants"].get(username)
    if tenant is None:
        raise TenantError(f"unknown tenant {username}")
    plan_name = args.plan or tenant["plan"]
    delete_virtual_key(tenant.get("virtual_key"))
    virtual_key = generate_virtual_key(username, plan_name, args.days)
    expires_at, expiry_date = account_expiry(args.days)
    run("usermod", "--unlock", username)
    run("chage", "--expiredate", expiry_date, username)
    configure_home(username, pathlib.Path(pwd.getpwnam(username).pw_dir, ".ssh/authorized_keys").read_text().strip(), virtual_key, tenant["api_url"])
    apply_limits(username, plan_name)
    tenant.update({"status": "active", "plan": plan_name, "expires_at": expires_at, "virtual_key": virtual_key})
    tenant.pop("suspend_reason", None)
    write_state(state)
    print(json.dumps({"tenant": username, "status": "active", "plan": plan_name, "expires_at": expires_at}))


def cmd_status(args: argparse.Namespace) -> None:
    require_root()
    state = read_state()
    if args.username:
        tenant = state["tenants"].get(validate_username(args.username))
        if tenant is None:
            raise TenantError("unknown tenant")
        safe = {k: v for k, v in tenant.items() if k != "virtual_key"}
        print(json.dumps(safe, indent=2, sort_keys=True))
    else:
        safe = {name: {k: v for k, v in tenant.items() if k != "virtual_key"} for name, tenant in state["tenants"].items()}
        print(json.dumps(safe, indent=2, sort_keys=True))


def cmd_sweep(_args: argparse.Namespace) -> None:
    require_root()
    state = read_state()
    now = dt.datetime.now(dt.timezone.utc)
    changed = []
    pending = []
    for username, tenant in state["tenants"].items():
        if tenant["status"] == "suspended_pending_revoke":
            status = suspend(username, state, tenant.get("suspend_reason", "subscription_expired"))
            (pending if status == "suspended_pending_revoke" else changed).append(username)
            continue
        if tenant["status"] != "active":
            continue
        expires = dt.datetime.fromisoformat(tenant["expires_at"])
        if expires <= now:
            status = suspend(username, state, "subscription_expired")
            (pending if status == "suspended_pending_revoke" else changed).append(username)
    if changed or pending:
        write_state(state)
    print(json.dumps({"suspended": changed, "pending_key_revocation": pending}))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Manage Codex Agnes SSH subscriptions")
    sub = parser.add_subparsers(dest="command", required=True)
    create = sub.add_parser("create")
    create.add_argument("username")
    create.add_argument("--ssh-key-file", required=True)
    create.add_argument("--api-url", required=True)
    create.add_argument("--plan", choices=PLANS, default="team")
    create.add_argument("--days", type=int, default=30, choices=range(1, 367), metavar="1..366")
    create.set_defaults(func=cmd_create)
    suspend_parser = sub.add_parser("suspend")
    suspend_parser.add_argument("username")
    suspend_parser.add_argument("--reason", default="manual")
    suspend_parser.set_defaults(func=cmd_suspend)
    renew = sub.add_parser("renew")
    renew.add_argument("username")
    renew.add_argument("--plan", choices=PLANS)
    renew.add_argument("--days", type=int, default=30, choices=range(1, 367), metavar="1..366")
    renew.set_defaults(func=cmd_renew)
    status = sub.add_parser("status")
    status.add_argument("username", nargs="?")
    status.set_defaults(func=cmd_status)
    sweep = sub.add_parser("sweep")
    sweep.set_defaults(func=cmd_sweep)
    return parser


def main() -> int:
    try:
        args = build_parser().parse_args()
        with operation_lock():
            args.func(args)
        return 0
    except (TenantError, subprocess.CalledProcessError, OSError, json.JSONDecodeError) as exc:
        print(f"tenantctl: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
