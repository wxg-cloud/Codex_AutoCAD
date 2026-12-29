"""Verify native Codex app-server discovers/calls MCP, without starting a model turn."""
import asyncio
import argparse
from datetime import datetime, timezone
from pathlib import Path
import json
import shutil
import sys
import uuid

ROOT = Path(__file__).resolve().parents[1]


async def check(tools_only=False):
    cli = shutil.which("codex")
    if not cli:
        raise RuntimeError("Codex CLI not found")
    process = await asyncio.create_subprocess_exec(cli, "app-server", "--listen", "stdio://", cwd=ROOT,
                                                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.DEVNULL)
    counter = 0

    async def send(payload):
        process.stdin.write((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
        await process.stdin.drain()

    async def rpc(method, params):
        nonlocal counter
        counter += 1
        message_id = counter
        await send({"id": message_id, "method": method, "params": params})

        async def receive():
            while True:
                line = await process.stdout.readline()
                if not line:
                    raise RuntimeError("Codex app-server closed before responding to " + method)
                item = json.loads(line)
                if item.get("id") == message_id and "method" not in item:
                    if "error" in item:
                        raise RuntimeError({"method": method, "error": item["error"]})
                    return item["result"]
                if "id" in item and "method" in item:
                    # This diagnostic never silently approves any prompt or command.
                    await send({"id": item["id"], "error": {"code": -32601, "message": "Read-only diagnostic has no approval handler"}})
        return await asyncio.wait_for(receive(), timeout=45)

    try:
        await rpc("initialize", {"clientInfo": {"name": "autocad-mcp-check", "version": "0.1.0"},
                                 "capabilities": {"experimentalApi": True}})
        await send({"method": "initialized", "params": {}})
        thread = await rpc("thread/start", {"cwd": str(ROOT), "ephemeral": True, "sandbox": "read-only", "approvalPolicy": "on-request"})
        thread_id = thread["thread"]["id"]
        inventory = await rpc("mcpServerStatus/list", {"serverName": "autocad2024", "threadId": thread_id})
        servers = inventory["data"]
        target = next(s for s in servers if s["name"] == "autocad2024")
        assert len(target["tools"]) == 27, target
        assert any("acad_create_hatch" in str(t) for t in target["tools"]), target
        status = None if tools_only else await rpc("mcpServer/tool/call", {"threadId": thread_id, "server": "autocad2024", "tool": "acad_status", "arguments": {}})
        # Keep the exact native response shape for reviewers.
        report = {"time_utc": datetime.now(timezone.utc).isoformat(), "passed": True,
                  "server": "autocad2024", "tool_count": len(target["tools"]), "status_response": status,
                  "verification_scope": "tool_discovery" if tools_only else "tool_discovery_and_status"}
        if not tools_only:
            serialized = json.dumps(status)
            assert '"ok": true' in serialized, status
            assert '"24.3' in serialized, status
        # No turn/start request is issued: no model session or generation is invoked.
        return report
    finally:
        process.stdin.close()
        try:
            await asyncio.wait_for(process.wait(), timeout=10)
        except asyncio.TimeoutError:
            process.terminate()
            await process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tools-only", action="store_true", help="Verify MCP tool discovery without connecting to AutoCAD")
    args = parser.parse_args()
    report = asyncio.run(check(args.tools_only))
    logs = ROOT / "logs"
    logs.mkdir(exist_ok=True)
    path = logs / ("codex-native-mcp-" + uuid.uuid4().hex + ".json")
    with path.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print("PASS; " + str(path))


if __name__ == "__main__":
    main()
