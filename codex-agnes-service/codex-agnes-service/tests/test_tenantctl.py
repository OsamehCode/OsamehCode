import base64
import importlib.util
import pathlib
import tempfile
import tomllib
import types
import unittest
from unittest import mock

MODULE_PATH = pathlib.Path(__file__).parents[1] / "scripts" / "tenantctl.py"
SPEC = importlib.util.spec_from_file_location("tenantctl", MODULE_PATH)
tenantctl = importlib.util.module_from_spec(SPEC)
assert SPEC.loader
SPEC.loader.exec_module(tenantctl)


class ValidationTests(unittest.TestCase):
    def test_valid_username(self):
        self.assertEqual(tenantctl.validate_username("codex_team1"), "codex_team1")

    def test_rejects_unscoped_username(self):
        with self.assertRaises(tenantctl.TenantError):
            tenantctl.validate_username("root")

    def test_rejects_ssh_key_options(self):
        with self.assertRaises(tenantctl.TenantError):
            tenantctl.validate_ssh_key("command=whoami ssh-ed25519 AAAA")

    def test_allows_ssh_key_comment_with_spaces(self):
        payload = base64.b64encode(b"x" * 48).decode()
        key = f"ssh-ed25519 {payload} team owner laptop"
        self.assertEqual(tenantctl.validate_ssh_key(key), key)

    def test_config_is_responses_only(self):
        config = tenantctl.render_codex_config("https://codex-api.example.com")
        self.assertIn('model = "agnes-2.5-flash"', config)
        self.assertIn('model_provider = "agnes-provider"', config)
        self.assertIn('wire_api = "responses"', config)
        self.assertIn('env_key = "AGNES_API_KEY"', config)
        self.assertIn('base_url = "https://codex-api.example.com/v1"', config)
        parsed = tomllib.loads(config)
        self.assertEqual(parsed["model_providers"]["agnes-provider"]["wire_api"], "responses")

    def test_rejects_plain_http(self):
        with self.assertRaises(tenantctl.TenantError):
            tenantctl.render_codex_config("http://127.0.0.1:4000")

    def test_rejects_base_url_with_path(self):
        with self.assertRaises(tenantctl.TenantError):
            tenantctl.render_codex_config("https://codex-api.example.com/not-v1")

    def test_suspend_fails_closed_when_gateway_is_down(self):
        state = {
            "version": 1,
            "tenants": {
                "codex_team1": {
                    "status": "active",
                    "virtual_key": "sk-tenant",
                    "expires_at": "2026-01-01T00:00:00+00:00",
                }
            },
        }
        with tempfile.TemporaryDirectory() as temp_home:
            credential = pathlib.Path(temp_home) / ".config/codex-service/env"
            credential.parent.mkdir(parents=True)
            credential.write_text("AGNES_API_KEY=sk-tenant\n", encoding="utf-8")
            fake_pwd = types.SimpleNamespace(
                getpwnam=lambda _username: types.SimpleNamespace(pw_dir=temp_home)
            )
            calls = []
            with (
                mock.patch.object(tenantctl, "pwd", fake_pwd),
                mock.patch.object(tenantctl, "run", side_effect=lambda *args, **_kwargs: calls.append(args)),
                mock.patch.object(tenantctl, "delete_virtual_key", side_effect=OSError("gateway down")),
            ):
                status = tenantctl.suspend("codex_team1", state, "expired")
            credential_text = credential.read_text(encoding="utf-8")
        self.assertEqual(status, "suspended_pending_revoke")
        self.assertEqual(calls[0][:2], ("usermod", "--lock"))
        self.assertEqual(state["tenants"]["codex_team1"]["status"], "suspended_pending_revoke")
        self.assertEqual(credential_text, "# subscription suspended\n")


if __name__ == "__main__":
    unittest.main()
