"""Native HATCH acceptance over real MCP. Only --exercise creates a NEW unsaved drawing."""
import argparse
import asyncio
from datetime import datetime, timezone
from pathlib import Path
import json
import math
import sys
import uuid

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


async def run(report, exercise):
    params = StdioServerParameters(command=sys.executable,
                                  args=["-B", str(ROOT/"run_server.py"), "--workspace", str(ROOT)],
                                  env={"PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as client:
            await client.initialize()
            tools = await client.list_tools()
            assert "acad_create_hatch" in {t.name for t in tools.tools}
            report["tool_count"] = len(tools.tools)

            async def call(name, args=None, error=None):
                result = await client.call_tool(name, args or {})
                data = result.structuredContent
                report["calls"].append({"tool": name, "arguments": args or {}, "result": data})
                assert data is not None, result
                if error:
                    assert result.isError and data["error"]["code"] == error, data
                else:
                    assert not result.isError and data["ok"], data
                print(name + " " + (error or "OK"), flush=True)
                return data

            await call("acad_status")
            originals = (await call("acad_list_drawings"))["drawings"]
            report["original_drawings"] = originals
            snapshots = {}
            for d in originals:
                binding = {k: d[k] for k in ("drawing_id", "generation")}
                items, offset = [], 0
                while True:
                    page = await call("acad_list_entities", {**binding, "offset": offset, "limit": 200})
                    items.extend(page["items"])
                    if page["next_offset"] is None:
                        break
                    offset = page["next_offset"]
                snapshots[d["drawing_id"]] = items

            if exercise:
                def request():
                    return "hatch-test-" + uuid.uuid4().hex

                fresh = await call("acad_new_drawing", {"request_id": request(), "units": "mm"})
                report["test_drawing"] = fresh
                binding = {k: fresh[k] for k in ("drawing_id", "generation")}
                await call("acad_create_layer", {**binding, "request_id": request(), "name": "HATCH_TEST",
                                                  "style": {"color_index": 3, "lineweight": 18}})
                common = {**binding, "units": "mm", "layer": "HATCH_TEST"}
                boundaries, fills = [], []
                for index, pattern in enumerate(["SOLID", "ANSI31", "ANSI32", "AR-CONC"]):
                    if pattern == "SOLID":
                        shape = await call("acad_create_circle", {**common, "request_id": request(),
                                                                   "center": [20,20,0], "radius": 15})
                        area = math.pi*225
                    else:
                        x = index*60
                        shape = await call("acad_create_rectangle", {**common, "request_id": request(),
                                                                      "minimum": [x,0], "maximum": [x+40,40]})
                        area = 1600
                    entity = shape["entity"]
                    boundaries.append(entity)
                    args = {**common, "request_id": request(), "pattern": pattern,
                            "boundary": {"handle": entity["handle"], "expected_fingerprint": entity["fingerprint"]}}
                    if pattern == "SOLID":
                        args["color_index"] = 1
                    else:
                        args.update(scale=5.0, angle_rad=0.25, associative=index != 2)
                    filled = await call("acad_create_hatch", args)
                    data = filled["entity"]
                    assert data["type"] == "AcDbHatch" and data["PatternName"].upper() == pattern
                    assert math.isclose(data["Area"], area, rel_tol=1e-7)
                    assert data["NumberOfLoops"] == 1 and filled["boundary_unchanged"]
                    replay = await call("acad_create_hatch", args)
                    assert replay["replayed"] and replay["entity"]["handle"] == data["handle"]
                    get = await call("acad_get_entity", {**binding, "handle": data["handle"]})
                    assert get["entity"]["fingerprint"] == data["fingerprint"]
                    fills.append(data)

                for vertices, closed in [([[0,60],[40,60],[40,100]], False),
                                          ([[60,60],[100,100],[60,100],[100,60]], True)]:
                    shape = await call("acad_create_polyline", {**common, "request_id": request(),
                                                                 "vertices": vertices, "closed": closed})
                    e = shape["entity"]
                    await call("acad_create_hatch", {**common, "request_id": request(),
                                                      "boundary": {"handle": e["handle"], "expected_fingerprint": e["fingerprint"]}},
                               error="HATCH_BOUNDARY")
                for e in boundaries:
                    now = await call("acad_get_entity", {**binding, "handle": e["handle"]})
                    assert now["entity"]["fingerprint"] == e["fingerprint"]
                page = await call("acad_list_entities", {**binding, "limit": 200})
                assert page["total"] == fresh["model_count"]+10
                assert sum(e["type"] == "AcDbHatch" for e in page["items"]) == 4
                report.update(native_hatches=fills, saved=False)

            after = (await call("acad_list_drawings"))["drawings"]
            for original in originals:
                now = next(d for d in after if d["drawing_id"] == original["drawing_id"])
                for key in ("path", "name", "model_count", "layer_count", "insunits"):
                    assert now[key] == original[key], (key, now, original)
                binding = {k: now[k] for k in ("drawing_id", "generation")}
                items, offset = [], 0
                while True:
                    page = await call("acad_list_entities", {**binding, "offset": offset, "limit": 200})
                    items.extend(page["items"])
                    if page["next_offset"] is None:
                        break
                    offset = page["next_offset"]
                assert items == snapshots[original["drawing_id"]], original
            report.update(original_drawings_unchanged=True, passed=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exercise", action="store_true", help="Creates one NEW unsaved test drawing; never modifies, saves or closes user drawings")
    args = parser.parse_args()
    report = {"time_utc": datetime.now(timezone.utc).isoformat(), "exercise": args.exercise, "calls": [], "passed": False}
    logs = ROOT/"logs"
    logs.mkdir(exist_ok=True)
    path = logs/("hatch-smoke-"+uuid.uuid4().hex+".json")
    try:
        asyncio.run(run(report, args.exercise))
    except BaseException as exc:
        report.update(error=repr(exc), action="Inspect test drawing and operations.jsonl; never blindly retry a partial write.")
        raise
    finally:
        with path.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
        print(("PASS; " if report["passed"] else "FAILED; ")+str(path), flush=True)


if __name__ == "__main__":
    main()
