"""Offline tests for the read-only Agent onboarding preflight. No CAD required."""
import contextlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location("setup_doctor", Path(__file__).resolve().parents[1] / "scripts/doctor.py")
doctor = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(doctor)


class DoctorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "project with spaces"
        self.home = Path(self.temp.name) / "custom codex home"
        self.home.mkdir()
        self.env = {"CODEX_HOME": str(self.home)}
        for name in ("run_server.py", "requirements.txt", "src/autocad_mcp/server.py", ".venv/Scripts/python.exe"):
            file = self.root / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text("fixture", encoding="utf-8")

    def write_config(self, text=None):
        if text is None:
            command = (self.root / ".venv/Scripts/python.exe").as_posix()
            args = ["-B", (self.root / "run_server.py").as_posix(), "--workspace", self.root.as_posix()]
            text = ('[mcp_servers.autocad2024]\ncommand = ' + json.dumps(command) +
                    '\nargs = ' + json.dumps(args) + '\n[mcp_servers.autocad2024.env]\n'
                    'PYTHONUTF8 = "1"\nPYTHONDONTWRITEBYTECODE = "1"\n')
        (self.home / "config.toml").write_text(text, encoding="utf-8")
        return text

    def config(self):
        return doctor.config_check(self.root, self.env)

    def inspect(self, **kwargs):
        with patch.object(doctor.sys, "platform", "win32"), \
             patch.object(doctor.sys, "version_info", (3, 12, 14)), \
             patch.object(doctor.sys, "prefix", str(self.root / ".venv")), \
             patch.object(doctor.struct, "calcsize", return_value=8), \
             patch.object(doctor, "cad_registered", return_value=True), \
             patch.object(doctor.shutil, "which", return_value=None), \
             patch.object(doctor.metadata, "version", side_effect=lambda name: doctor.DEPENDENCIES[name]):
            return doctor.inspect(self.root, self.env, **kwargs)

    def test_missing_config_is_warning_not_a_write(self):
        self.assertEqual(self.config()["status"], "WARN")
        self.assertFalse((self.home / "config.toml").exists())

    def test_custom_home_and_spaces_and_forward_slashes_match(self):
        self.write_config()
        with patch.object(doctor.Path, "home", side_effect=AssertionError("Must honor CODEX_HOME")):
            self.assertEqual(self.config()["status"], "PASS")

    def test_other_server_secrets_not_in_output(self):
        self.write_config(self.write_config() + '\n[mcp_servers.other.env]\nTOKEN = "SECRET_SENTINEL"\n')
        report = self.inspect()
        self.assertNotIn("SECRET_SENTINEL", json.dumps(report))
        self.assertNotIn("TOKEN", json.dumps(report))
        self.assertTrue(report["preflight_ok"])

    def test_malformed_toml_is_redacted(self):
        self.write_config('SECRET_SENTINEL = "not closed')
        result = self.config()
        self.assertEqual(result["status"], "FAIL")
        self.assertNotIn("SECRET_SENTINEL", json.dumps(result))

    def test_bad_table_shapes_fail_closed(self):
        for text in ('mcp_servers = 7', '[mcp_servers]\nautocad2024 = "bad"', '[mcp_servers.autocad2024]'):
            with self.subTest(text=text):
                self.write_config(text)
                self.assertEqual(self.config()["status"], "FAIL")

    def test_different_service_is_not_overwritten(self):
        text = self.write_config().replace('python.exe', 'different-python.exe')
        self.write_config(text)
        self.assertEqual(self.config()["status"], "FAIL")
        self.assertEqual((self.home / "config.toml").read_text(encoding="utf-8"), text)

    def test_disabled_registration_fails(self):
        text = self.write_config().replace('[mcp_servers.autocad2024]\n', '[mcp_servers.autocad2024]\nenabled = false\n')
        self.write_config(text)
        self.assertEqual(self.config()["status"], "FAIL")

    def test_missing_env_is_warning(self):
        self.write_config(self.write_config().split('[mcp_servers.autocad2024.env]')[0])
        self.assertEqual(self.config()["status"], "WARN")

    def test_unreadable_config_is_redacted(self):
        self.write_config()
        with patch.object(doctor.Path, "read_text", side_effect=PermissionError("SECRET_SENTINEL")):
            result = self.config()
        self.assertEqual(result["status"], "FAIL")
        self.assertNotIn("SECRET_SENTINEL", json.dumps(result))

    def test_preflight_only_reads_and_cli_is_optional(self):
        self.write_config()
        state = self.root / ".state/requests.sqlite3"
        state.parent.mkdir()
        state.write_bytes(b"do-not-touch")
        base = Path(self.temp.name)
        def snapshot():
            return {p.relative_to(base).as_posix(): p.read_bytes() for p in base.rglob("*") if p.is_file()}
        before = snapshot()
        with patch.object(doctor.Path, "write_text", side_effect=AssertionError("No writes")), \
             patch.object(doctor.Path, "write_bytes", side_effect=AssertionError("No writes")), \
             patch.object(doctor.Path, "mkdir", side_effect=AssertionError("No mkdir")):
            result = self.inspect()
        self.assertTrue(result["preflight_ok"])
        self.assertEqual(before, snapshot())
        self.assertEqual(next(c for c in result["checks"] if c["check"] == "codex_cli")["status"], "WARN")

    def test_skip_user_config_never_reads_it(self):
        self.write_config('INVALID TOML')
        with patch.object(doctor, "config_check", side_effect=AssertionError("No config read")):
            result = self.inspect(skip_config=True)
        self.assertEqual(result["checks"][-1]["status"], "SKIP")

    def test_system_python_defers_dependency_check(self):
        with patch.object(doctor.sys, "prefix", str(self.home)), \
             patch.object(doctor.metadata, "version", side_effect=AssertionError("Wrong environment")), \
             patch.object(doctor, "cad_registered", return_value=False):
            result = doctor.inspect(self.root, self.env, skip_config=True)
        self.assertEqual(next(c for c in result["checks"] if c["check"] == "dependencies")["status"], "WARN")

    def test_missing_or_wrong_dependency_fails(self):
        for value in ("wrong", None):
            with self.subTest(value=value), \
                 patch.object(doctor.sys, "prefix", str(self.root / ".venv")), \
                 patch.object(doctor, "cad_registered", return_value=False):
                with patch.object(doctor.metadata, "version", **({"return_value": value} if value else {"side_effect": doctor.metadata.PackageNotFoundError()})):
                    result = doctor.inspect(self.root, self.env, skip_config=True)
            self.assertFalse(result["preflight_ok"])
            self.assertTrue(any(c["check"] == "dependency_mcp" and c["status"] == "FAIL" for c in result["checks"]))

    def test_old_python_and_wrong_platform_fail(self):
        with patch.object(doctor.sys, "platform", "linux"), \
             patch.object(doctor.sys, "version_info", (3, 10, 0)), \
             patch.object(doctor, "cad_registered", return_value=None):
            result = doctor.inspect(self.root, self.env, skip_config=True)
        self.assertFalse(result["preflight_ok"])
        self.assertTrue(all(c["status"] == "FAIL" for c in result["checks"][:2]))

    def test_incomplete_checkout_fails(self):
        (self.root / "run_server.py").unlink()
        result = self.inspect(skip_config=True)
        self.assertFalse(result["preflight_ok"])

    def test_registry_permissions_are_nonfatal(self):
        with patch.object(doctor, "cad_registered", side_effect=PermissionError("denied")):
            result = doctor.inspect(self.root, self.env, skip_config=True)
        self.assertEqual(next(c for c in result["checks"] if c["check"] == "autocad_registration")["status"], "WARN")

    def test_cli_json_and_exit_status(self):
        for ok, code in ((True, 0), (False, 1)):
            report = {"preflight_ok": ok, "checks": [], "scope": "not acceptance"}
            output = io.StringIO()
            with patch.object(doctor, "inspect", return_value=report) as inspect_mock, contextlib.redirect_stdout(output):
                self.assertEqual(doctor.main(["--json", "--no-user-config"]), code)
            self.assertEqual(json.loads(output.getvalue()), report)
            inspect_mock.assert_called_once_with(skip_config=True)


if __name__ == "__main__":
    unittest.main()
