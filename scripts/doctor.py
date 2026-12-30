"""Read-only setup preflight. Never starts MCP/CAD, installs packages or edits config."""
import argparse
from importlib import metadata
import json
import os
from pathlib import Path
import shutil
import struct
import sys

try:
    import tomllib
except ModuleNotFoundError:  # Still explain the problem on older Python.
    tomllib = None

ROOT = Path(__file__).resolve().parents[1]
DEPENDENCIES = {"mcp": "1.30.0", "pywin32": "312"}
PROGID = "AutoCAD.Application.24.3"


def item(name, status, message):
    return {"check": name, "status": status, "message": message}


def same_path(left, right):
    if not isinstance(left, str) or not left:
        return False
    return os.path.normcase(str(Path(left).resolve())) == os.path.normcase(str(Path(right).resolve()))


def cad_registered():
    """Read registry metadata only; no COM dispatch or process creation."""
    if sys.platform != "win32":
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, PROGID + r"\CLSID") as key:
            clsid = winreg.QueryValueEx(key, None)[0]
        return isinstance(clsid, str) and bool(clsid.strip())
    except FileNotFoundError:
        return False


def config_check(root, env):
    home = Path(env.get("CODEX_HOME") or Path.home() / ".codex")
    config = home / "config.toml"
    if not config.exists():
        return item("codex_config", "WARN", "No user config. Ask permission before registering autocad2024; see INSTALL.md.")
    if tomllib is None:
        return item("codex_config", "WARN", "Use Python 3.12 to inspect TOML. No config was changed.")
    try:
        before = tomllib.loads(config.read_text(encoding="utf-8-sig"))
        servers = before.get("mcp_servers", {})
        if not isinstance(servers, dict):
            raise ValueError("Invalid server table")
        if "autocad2024" not in servers:
            return item("codex_config", "WARN", "autocad2024 is not registered in the user config. Project config is not inspected.")
        server = servers["autocad2024"]
        if not isinstance(server, dict):
            raise ValueError("Invalid server")
        args = server.get("args")
        matches = (same_path(server.get("command"), root / ".venv/Scripts/python.exe")
                   and isinstance(args, list) and len(args) == 4 and args[0] == "-B"
                   and same_path(args[1], root / "run_server.py") and args[2] == "--workspace"
                   and same_path(args[3], root))
        if not matches:
            return item("codex_config", "FAIL", "A different autocad2024 service exists. Stop; do not overwrite it.")
        if server.get("enabled", True) is not True:
            return item("codex_config", "FAIL", "autocad2024 is disabled. Ask before changing the setting.")
        settings = server.get("env", {})
        if not isinstance(settings, dict):
            raise ValueError("Invalid environment table")
        if any(settings.get(k) != "1" for k in ("PYTHONUTF8", "PYTHONDONTWRITEBYTECODE")):
            return item("codex_config", "WARN", "Paths match; review the two recommended env settings in INSTALL.md.")
        return item("codex_config", "PASS", "User config targets this checkout. Client loading and project overrides are not tested.")
    except (OSError, ValueError, TypeError, UnicodeError):
        # Never print TOML contents, exception fragments, unrelated servers or env values.
        return item("codex_config", "FAIL", "Cannot safely read/validate user config. Stop and review locally; no config was changed.")


def inspect(root=ROOT, env=None, skip_config=False):
    root = Path(root).resolve()
    env = os.environ if env is None else env
    checks = [item("windows", "PASS" if sys.platform == "win32" else "FAIL",
                   "Requires native Windows x64; WSL/Linux/macOS cannot control the Windows COM server here."),
              item("python", "PASS" if sys.version_info[:2] == (3, 12) and struct.calcsize("P") == 8 else "FAIL",
                   "Requires Python 3.12 x64.")]
    missing = [p for p in ("run_server.py", "requirements.txt", "src/autocad_mcp/server.py") if not (root / p).is_file()]
    checks.append(item("layout", "FAIL" if missing else "PASS",
                       "Incomplete checkout; extract the entire repository." if missing else "Required runtime entry files exist."))
    venv = root / ".venv"
    checks.append(item("venv", "PASS" if (venv / "Scripts/python.exe").is_file() else "WARN",
                       "Check/create this checkout's .venv only after approval; never copy another user's environment."))
    if same_path(sys.prefix, venv):
        for name, expected in DEPENDENCIES.items():
            try:
                actual = metadata.version(name)
            except metadata.PackageNotFoundError:
                actual = None
            checks.append(item("dependency_" + name, "PASS" if actual == expected else "FAIL",
                               name + " must match requirements.txt (expected " + expected + ")."))
    else:
        checks.append(item("dependencies", "WARN", "Not running this checkout's venv. Re-run with .venv/Scripts/python.exe after setup."))
    try:
        registered = cad_registered()
        checks.append(item("autocad_registration", "PASS" if registered else "WARN",
                           "2024 ProgID metadata found; running CAD/connectivity not checked." if registered else
                           "2024 ProgID not confirmed. Verify a licensed full AutoCAD 2024 installation; do not auto-repair COM."))
    except OSError:
        checks.append(item("autocad_registration", "WARN", "Registry unreadable. No COM connection or repair attempted."))
    cli = shutil.which("codex")
    checks.append(item("codex_cli", "PASS" if cli else "WARN",
                       "Optional CLI found; not executed." if cli else "Optional CLI absent. Use the manual TOML route; do not install CLI just for setup."))
    checks.append(item("codex_config", "SKIP", "User config inspection disabled.") if skip_config else config_check(root, env))
    return {"schema_version": 1, "server": "autocad2024",
            "preflight_ok": not any(c["status"] == "FAIL" for c in checks), "checks": checks,
            "scope": "Read-only preflight, not installation or MCP/CAD acceptance. WARN/SKIP items still require review."}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="Machine-readable report on stdout only.")
    parser.add_argument("--no-user-config", action="store_true", help="Do not read the Codex user config.")
    args = parser.parse_args(argv)
    report = inspect(skip_config=args.no_user_config)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for check in report["checks"]:
            print("[{status}] {check}: {message}".format(**check))
        print(report["scope"])
    return 0 if report["preflight_ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
