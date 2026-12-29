"""Absolute-path launcher for Codex Desktop's local stdio MCP process."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from autocad_mcp.server import main

if __name__ == "__main__":
    main()
