"""Real stdio MCP client. Default read-only; --exercise uses separate NEW test drawings."""
import argparse
import asyncio
from datetime import datetime, timezone
from pathlib import Path
import hashlib
import json
import math
import sys
import uuid

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


async def run(exercise=False):
    report = {"time_utc": datetime.now(timezone.utc).isoformat(), "exercise": exercise, "calls": []}
    parameters = StdioServerParameters(command=sys.executable, args=["-B", str(ROOT / "run_server.py"), "--workspace", str(ROOT)],
                                       env={"PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
    async with stdio_client(parameters) as (reader, writer):
        async with ClientSession(reader, writer) as client:
            init = await client.initialize()
            report["server"] = init.serverInfo.model_dump()
            tools = await client.list_tools()
            report["tool_count"] = len(tools.tools)
            assert len(tools.tools) == 27

            async def call(name, arguments=None, error=None):
                result = await client.call_tool(name, arguments or {})
                data = result.structuredContent
                assert data is not None, result
                report["calls"].append({"tool": name, "arguments": arguments or {}, "result": data})
                if error:
                    assert result.isError and data["error"]["code"] == error, data
                else:
                    assert not result.isError and data["ok"], data
                print(name + " " + (error or "OK"), flush=True)
                return data

            await call("acad_status", {"unexpected": True}, error="INVALID_ARGUMENTS")
            await call("acad_not_a_tool", error="UNKNOWN_TOOL")
            await call("acad_status")
            originals = (await call("acad_list_drawings"))["drawings"]
            report["original_drawings"] = originals
            for original in originals:
                binding = {k: original[k] for k in ("drawing_id", "generation")}
                await call("acad_list_layers", binding)
                await call("acad_list_entities", {**binding, "limit": 5})

            if exercise:
                def request():
                    return uuid.uuid4().hex

                fresh = await call("acad_new_drawing", {"request_id": request(), "units": "mm"})
                binding = {k: fresh[k] for k in ("drawing_id", "generation")}
                layer_args = {**binding, "request_id": request(), "name": "CODEX_MCP_TEST",
                              "style": {"color_index": 3, "linetype": "Continuous", "lineweight": 25}}
                await call("acad_create_layer", layer_args)
                common = {**binding, "units": "mm", "layer": "CODEX_MCP_TEST"}
                line_args = {**common, "request_id": request(), "start": [0, 0, 0], "end": [100, 0, 0]}
                line = await call("acad_create_line", line_args)
                replay = await call("acad_create_line", line_args)
                assert replay["replayed"] and replay["entity"]["handle"] == line["entity"]["handle"]
                await call("acad_create_line", {**line_args, "end": [999, 0, 0]}, error="REQUEST_CONFLICT")
                await call("acad_create_circle", {**common, "request_id": request(), "units": "inch", "center": [0, 0, 0], "radius": 1}, error="UNITS_MISMATCH")
                circle = await call("acad_create_circle", {**common, "request_id": request(), "center": [50, 30, 0], "radius": 10})
                await call("acad_create_arc", {**common, "request_id": request(), "center": [120, 30, 0], "radius": 15, "start_rad": 0, "end_rad": math.pi})
                await call("acad_create_rectangle", {**common, "request_id": request(), "minimum": [0, 10], "maximum": [100, 60]})
                await call("acad_create_polyline", {**common, "request_id": request(), "vertices": [[0, 70], [50, 90], [100, 70]], "closed": False})
                await call("acad_create_text", {**common, "request_id": request(), "position": [0, 100, 0], "text": "Codex MCP AutoCAD 2024", "height": 3.5})
                await call("acad_create_dimension", {**common, "request_id": request(), "p1": [0, 0, 0], "p2": [100, 0, 0], "text_position": [50, -10, 0]})

                def edit(entity):
                    return {**binding, "request_id": request(), "handle": entity["handle"], "expected_fingerprint": entity["fingerprint"]}

                changed = await call("acad_modify_entity", {**edit(circle["entity"]), "units": "mm", "radius": 12})
                await call("acad_modify_entity", {**edit(circle["entity"]), "units": "mm", "radius": 13}, error="ENTITY_CHANGED")
                moved = await call("acad_move_entity", {**edit(changed["entity"]), "units": "mm", "delta": [5, 0, 0]})
                copied = await call("acad_copy_entity", {**edit(moved["entity"]), "units": "mm", "delta": [0, 30, 0]})
                await call("acad_delete_entity", edit(copied["entity"]))
                entities = await call("acad_list_entities", binding)
                assert entities["total"] == fresh["model_count"] + 7
                await call("acad_list_layers", binding)
                saved = await call("acad_save_drawing", {**binding, "request_id": request(), "filename": "codex-mcp-smoke.dwg"})
                output = Path(saved["output_path"])
                before_hash = hashlib.sha256(output.read_bytes()).hexdigest()
                assert before_hash == saved["sha256"]
                await call("acad_get_entity", {**binding, "handle": line["entity"]["handle"]}, error="STALE_BINDING")
                # Opening the saved drawing's COPY tests reads without reopening an already-open path.
                work = await call("acad_open_drawing", {"request_id": request(), "path": str(output), "mode": "working_copy"})
                work_binding = {k: work[k] for k in ("drawing_id", "generation")}
                readback = await call("acad_list_entities", work_binding)
                assert readback["total"] == entities["total"]
                await call("acad_create_line", {**work_binding, "request_id": request(), "units": "mm", "start": [0, 120, 0], "end": [100, 120, 0]})
                work_saved = await call("acad_save_drawing", {**work_binding, "request_id": request(), "filename": "codex-mcp-working-copy.dwg"})
                assert hashlib.sha256(output.read_bytes()).hexdigest() == before_hash
                assert Path(work["backup"]).read_bytes() == output.read_bytes()
                report["outputs"] = [saved["output_path"], work_saved["output_path"]]
                report["source_unchanged"] = True

            after = (await call("acad_list_drawings"))["drawings"]
            by_id = {d["drawing_id"]: d for d in after}
            for original in originals:
                now = by_id[original["drawing_id"]]
                for key in ("path", "model_count", "layer_count", "insunits"):
                    assert now[key] == original[key], (key, original, now)
            report["original_drawings_unchanged"] = True
    report["passed"] = True
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exercise", action="store_true", help="Create two isolated drawings, exercise tools, save new outputs; leaves test drawings open")
    args = parser.parse_args()
    logdir = ROOT / "logs"
    logdir.mkdir(exist_ok=True)
    path = logdir / ("mcp-smoke-" + uuid.uuid4().hex + ".json")
    try:
        report = asyncio.run(run(args.exercise))
    except BaseException as exc:
        with path.open("x", encoding="utf-8") as stream:
            json.dump({"passed": False, "error": repr(exc), "action": "Inspect any test drawings; do not retry writes blindly. See operations.jsonl."}, stream, ensure_ascii=False, indent=2)
        print("FAILED; " + str(path), file=sys.stderr)
        raise
    with path.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print("PASS; " + str(path))


if __name__ == "__main__":
    main()
