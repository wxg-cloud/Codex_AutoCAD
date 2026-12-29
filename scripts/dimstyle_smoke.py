"""Real stdio MCP acceptance. --exercise writes ONLY one new unsaved test drawing."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import uuid

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


async def run(report, exercise):
    parameters = StdioServerParameters(command=sys.executable,
        args=["-B", str(ROOT / "run_server.py"), "--workspace", str(ROOT)],
        env={"PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
    async with stdio_client(parameters) as (reader, writer):
        async with ClientSession(reader, writer) as client:
            initialized = await client.initialize()
            report["server_version"] = initialized.serverInfo.version
            tools = (await client.list_tools()).tools
            assert len(tools) == 27
            assert {"acad_list_dimstyles", "acad_inspect_dimstyle", "acad_create_dimstyle",
                    "acad_modify_dimstyle", "acad_set_current_dimstyle", "acad_apply_dimstyle"} <= {t.name for t in tools}
            report["tool_count"] = len(tools)

            async def call(tool, args=None, error=None, cause=None):
                response = await client.call_tool(tool, args or {})
                data = response.structuredContent
                report["calls"].append({"tool": tool, "arguments": args or {}, "result": data})
                assert data is not None, response
                if error:
                    assert response.isError and data["error"]["code"] == error, data
                    if cause: assert data["error"]["cause"] == cause, data
                else:
                    assert not response.isError and data["ok"], data
                print(tool + " " + (error or "OK"), flush=True)
                return data

            invalid = dict(drawing_id="invalid", generation=1, request_id="invalid", name="Standard")
            await call("acad_set_current_dimstyle", {**invalid, "confirm_reset_document_overrides": 1}, error="INVALID_ARGUMENTS")
            await call("acad_modify_dimstyle", {**invalid, "units": "mm", "settings": {},
                       "expected_supported_fingerprint": "0"*64, "confirm_shared_update": True}, error="INVALID_ARGUMENTS")
            report["protocol_passed"] = True
            if not exercise:
                report["passed"] = True
                return

            await call("acad_status")
            originals = (await call("acad_list_drawings"))["drawings"]

            def binding(d):
                return {k:d[k] for k in ("drawing_id", "generation")}

            async def snapshot(d):
                items, offset = [], 0
                while True:
                    page = await call("acad_list_entities", {**binding(d), "offset":offset, "limit":200})
                    items.extend(page["items"])
                    if page["next_offset"] is None: break
                    offset = page["next_offset"]
                context = await call("acad_list_dimstyles", binding(d))
                return {"entities": items, "context": {k:v for k,v in context.items() if k not in {"session_id"}}}

            before_originals = {d["drawing_id"]:await snapshot(d) for d in originals}
            report["original_drawings"] = originals
            request = lambda: "dimstyle-test-" + uuid.uuid4().hex
            fresh = await call("acad_new_drawing", {"request_id": request(), "units": "mm"})
            report["test_drawing"] = fresh
            common = {**binding(fresh), "units": "mm"}
            context = await call("acad_list_dimstyles", binding(fresh))
            base = context["active_style"]
            base_settings = (await call("acad_inspect_dimstyle", {**common, "request_id":request(), "name":base}))["style"]["settings"]
            name = "MCP_DIM_TEST_" + uuid.uuid4().hex[:8]
            settings = dict(text_height=3.5, arrowhead_size=2.5, scale_factor=10.0,
                primary_units_precision=3, extension_line_offset=1.0, extension_line_extend=1.5,
                text_gap=0.8, linear_scale_factor=1.0, dimension_line_color=1,
                extension_line_color=2, text_color=3, text_style=base_settings["text_style"])
            create_args = {**common, "request_id":request(), "name":name, "base_style":base, "settings":settings}
            created = await call("acad_create_dimstyle", create_args)
            assert created["style"]["settings"] == settings
            assert (await call("acad_create_dimstyle", create_args))["replayed"]
            await call("acad_create_dimstyle", {**create_args, "request_id":request()}, error="DIMSTYLE_EXISTS")
            dimension_args = {**common, "p1":[0,0,0], "p2":[100,0,0], "text_position":[50,20,0]}
            first = (await call("acad_create_dimension", {**dimension_args, "request_id":request(), "style_name":name}))["entity"]
            second = (await call("acad_create_dimension", {**dimension_args, "request_id":request(), "text_position":[50,40,0]}))["entity"]
            inspected = (await call("acad_inspect_dimstyle", {**common, "request_id":request(), "name":name}))["style"]
            modify_args = {**common, "request_id":request(), "name":name,
                "settings":{"text_height":4.0, "arrowhead_size":3.0, "primary_units_precision":1},
                "expected_supported_fingerprint":inspected["supported_fingerprint"], "confirm_shared_update":True}
            modified = await call("acad_modify_dimstyle", modify_args)
            assert (await call("acad_modify_dimstyle", modify_args))["replayed"]
            backup = (await call("acad_inspect_dimstyle", {**common, "request_id":request(), "name":modified["backup_style_name"]}))["style"]
            assert backup["settings"] == settings
            await call("acad_modify_dimstyle", {**modify_args, "request_id":request()}, error="PARTIAL_WRITE", cause="DIMSTYLE_CHANGED")
            updated_first = (await call("acad_get_entity", {**binding(fresh), "handle":first["handle"]}))["entity"]
            assert updated_first["effective_settings"]["text_height"] == 4.0
            applied = await call("acad_apply_dimstyle", {**common, "request_id":request(), "name":name,
                "handle":second["handle"], "expected_fingerprint":second["fingerprint"], "confirm_reset_entity_overrides":True})
            assert applied["entity"]["StyleName"] == name
            assert applied["entity"]["effective_settings"] == modified["style"]["settings"]
            await call("acad_apply_dimstyle", {**common, "request_id":request(), "name":name,
                "handle":second["handle"], "expected_fingerprint":second["fingerprint"], "confirm_reset_entity_overrides":True}, error="ENTITY_CHANGED")
            await call("acad_inspect_dimstyle", {**common, "request_id":request(), "name":name, "units":"inch"}, error="UNITS_MISMATCH")
            await call("acad_create_dimstyle", {**common, "request_id":request(), "name":name+"_bad", "base_style":base,
                "settings":{"text_style":"MCP_MISSING_TEXTSTYLE"}}, error="TEXTSTYLE_NOT_FOUND")
            before_switch = await call("acad_list_dimstyles", binding(fresh))
            assert before_switch["active_style"] == base
            await call("acad_set_current_dimstyle", {**binding(fresh), "request_id":request(), "name":name,
                "confirm_reset_document_overrides":True})
            third = (await call("acad_create_dimension", {**dimension_args, "request_id":request(), "text_position":[50,60,0]}))["entity"]
            assert third["StyleName"] == name and third["effective_settings"]["text_height"] == 4.0
            entities = await call("acad_list_entities", {**binding(fresh), "limit":200})
            assert entities["total"] == fresh["model_count"] + 3, entities
            # No temporary dimension is left behind. Never saves or closes any drawing.
            after = (await call("acad_list_drawings"))["drawings"]
            for original in originals:
                now = next(d for d in after if d["drawing_id"] == original["drawing_id"])
                for key in ("name", "path", "insunits", "model_count", "layer_count"):
                    assert original[key] == now[key], (key, original, now)
                assert before_originals[original["drawing_id"]] == await snapshot(now)
                if not original["writable_by_server"]:
                    # Managed write guard runs before probing ANY named style in a user drawing.
                    await call("acad_inspect_dimstyle", {**binding(now), "request_id":request(), "name":base, "units":"mm"}, error="READ_ONLY_BINDING")
            report.update(passed=True, saved=False, original_drawings_unchanged=True,
                          test_style=name, backup_style=modified["backup_style_name"],
                          permanent_test_dimensions=3, temporary_dimensions_remaining=0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exercise", action="store_true", help="Create one NEW unsaved drawing for real CAD tests; never modifies/saves/closes originals")
    args = parser.parse_args()
    report = dict(time_utc=datetime.now(timezone.utc).isoformat(), exercise=args.exercise, calls=[], passed=False)
    folder = ROOT / "logs"
    folder.mkdir(exist_ok=True)
    path = folder / ("dimstyle-smoke-" + uuid.uuid4().hex + ".json")
    try:
        asyncio.run(run(report, args.exercise))
    except BaseException as exc:
        report.update(error=repr(exc), action="Inspect CAD/recovery data; never retry partial/unknown writes with a new request_id.")
        raise
    finally:
        with path.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
        print(("PASS; " if report["passed"] else "FAILED; ") + str(path), flush=True)


if __name__ == "__main__":
    main()
