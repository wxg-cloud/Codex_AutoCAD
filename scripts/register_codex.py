"""Back up the user's config and register this exact venv/launcher via Codex CLI."""
from datetime import datetime, timezone
from pathlib import Path
import argparse
import json
import os
import shutil
import subprocess
import sys
import tomllib
import uuid

ROOT = Path(__file__).resolve().parents[1]
NAME = "autocad2024"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Register after backing up config. Default only displays the proposed registration.")
    args = parser.parse_args()
    python = ROOT / ".venv" / "Scripts" / "python.exe"
    launcher = ROOT / "run_server.py"
    home = Path(os.environ.get("CODEX_HOME", str(Path.home() / ".codex")))
    config = home / "config.toml"
    cli = shutil.which("codex")
    if not cli or not python.is_file() or not launcher.is_file():
        raise SystemExit("Codex CLI or project venv/launcher is missing.")
    command = [cli, "mcp", "add", NAME, "--env", "PYTHONUTF8=1", "--env", "PYTHONDONTWRITEBYTECODE=1", "--",
               str(python), "-B", str(launcher), "--workspace", str(ROOT)]
    if not args.apply:
        print(json.dumps({"config": str(config), "command": command}, ensure_ascii=False, indent=2))
        return
    before = tomllib.loads(config.read_text(encoding="utf-8-sig")) if config.exists() else {}
    existing = before.get("mcp_servers", {}).get(NAME)
    expected_args = ["-B", str(launcher), "--workspace", str(ROOT)]
    if existing:
        if existing.get("command") != str(python) or existing.get("args") != expected_args:
            raise SystemExit("A different autocad2024 server is already configured. Refusing to overwrite it.")
        print("This exact AutoCAD server is already registered.")
        return
    backup = None
    if config.exists():
        backup_dir = home / "backups"
        backup_dir.mkdir(exist_ok=True)
        backup = backup_dir / ("config.before-autocad-" + uuid.uuid4().hex + ".toml")
        with backup.open("xb") as stream:
            stream.write(config.read_bytes())
        if config.read_bytes() != backup.read_bytes():
            raise SystemExit("Config changed while backing up; registration cancelled.")
    subprocess.run(command, check=True)
    after = tomllib.loads(config.read_text(encoding="utf-8-sig"))
    added = after["mcp_servers"][NAME]
    assert added["command"] == str(python) and added["args"] == expected_args
    original_after = {**after, "mcp_servers": {k: v for k, v in after["mcp_servers"].items() if k != NAME}}
    original_before = {**before, "mcp_servers": before.get("mcp_servers", {})}
    if original_after != original_before:
        raise SystemExit("Registration finished but other config values changed. Review the backup before proceeding.")
    # Get just this registration, rather than dumping unrelated servers and their environment.
    result = subprocess.run([cli, "mcp", "get", NAME, "--json"], check=True, capture_output=True, text=True, encoding="utf-8")
    loaded = json.loads(result.stdout)
    assert loaded["enabled"] and loaded["transport"]["command"] == str(python)
    report = {"time_utc": datetime.now(timezone.utc).isoformat(), "name": NAME, "registered": True,
              "config": str(config), "backup": str(backup) if backup else None,
              "command": str(python), "args": expected_args, "other_config_preserved": True}
    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    target = logs / ("codex-registration-" + uuid.uuid4().hex + ".json")
    with target.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
