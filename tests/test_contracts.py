"""Offline regression checks for boundary conditions that must never reach CAD."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from pydantic import ValidationError
from autocad_mcp import models as m
from autocad_mcp.server import tool_definitions


class Contracts(unittest.TestCase):
    def test_all_tools_forbid_unknown_fields(self):
        tools = tool_definitions()
        self.assertEqual(len(tools), 27)
        for tool in tools:
            self.assertIs(tool.inputSchema["additionalProperties"], False, tool.name)

    def test_coordinates_reject_booleans_strings_and_nonfinite_values(self):
        for value in (True, "10", float("nan"), float("inf")):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                m.Line(drawing_id="d", generation=1, request_id="r", units="mm", start=[0, 0, 0], end=[value, 0, 0])

    def test_units_and_generation_cannot_be_coerced(self):
        for bad in (dict(generation=True), dict(generation="1"), dict(generation=0), dict(units="unknown")):
            data = dict(drawing_id="d", generation=1, request_id="r", units="mm", center=[0, 0, 0], radius=10)
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                m.Circle.model_validate({**data, **bad})

    def test_degenerate_shapes_rejected(self):
        base = dict(drawing_id="d", generation=1, request_id="r", units="mm")
        for cls, args in ((m.Line, dict(start=[0, 0, 0], end=[0, 0, 0])),
                          (m.Circle, dict(center=[0, 0, 0], radius=0)),
                          (m.Rectangle, dict(minimum=[0, 0], maximum=[0, 10])),
                          (m.Polyline, dict(vertices=[[0, 0], [1, 0]], closed=True)),
                          (m.Arc, dict(center=[0, 0, 0], radius=1, start_rad=0, end_rad=0))):
            with self.subTest(cls=cls), self.assertRaises(ValidationError):
                cls(**base, **args)

    def test_windows_paths_and_ads_rejected_as_save_names(self):
        base = dict(drawing_id="d", generation=1, request_id="r")
        for name in ("../a.dwg", "a/b.dwg", "a" + chr(92) + "b.dwg", "a:b.dwg", "a.dwg" + chr(0), "a.txt"):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                m.Save(**base, filename=name)

    def test_lineweight_enum_is_not_millimeters(self):
        self.assertEqual(m.Style(lineweight=25).lineweight, 25)
        for weight in (0.25, 27, True):
            with self.assertRaises(ValidationError):
                m.Style(lineweight=weight)

    def test_modify_exactly_one_property(self):
        base = dict(drawing_id="d", generation=1, request_id="r", handle="A", expected_fingerprint="0" * 64, units="mm")
        for values in ({}, {"radius": 4, "text": "two"}):
            with self.assertRaises(ValidationError):
                m.Modify(**base, **values)

    def test_hatch_contract(self):
        base = dict(drawing_id="d", generation=1, request_id="h", units="mm",
                    boundary={"handle": "A", "expected_fingerprint": "0"*64})
        self.assertEqual(m.Hatch(**base).pattern, "SOLID")
        for bad in ({"pattern": "not-a-pattern"}, {"pattern": "solid"}, {"scale": 0},
                    {"scale": True}, {"scale": float("nan")}, {"angle_rad": 7},
                    {"angle_rad": -1}, {"pattern": "SOLID", "scale": 2},
                    {"associative": "true"}, {"color_index": True}, {"color_index": 256},
                    {"boundary": {"handle": "A", "expected_fingerprint": "0"*64, "command": "HATCH"}},
                    {"boundary": {"handle": "bad-handle", "expected_fingerprint": "0"*64}},
                    {"boundary": {"handle": "A"}}):
            with self.subTest(bad=bad), self.assertRaises(ValidationError):
                m.Hatch.model_validate({**base, **bad})
        value = m.Hatch(**base, pattern="ANSI31", scale=10, angle_rad=1.5, color_index=1)
        self.assertTrue(value.associative)


if __name__ == "__main__":
    unittest.main()
