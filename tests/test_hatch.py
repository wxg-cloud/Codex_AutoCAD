"""Native HATCH sequencing, preflight, readback and partial-failure tests; no CAD."""
import math
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

import test_backend as fixtures
from autocad_mcp.hatch_geometry import polygon_metrics
from autocad_mcp.models import Hatch


class NativeHatch:
    def __init__(self, owner, pattern, associative, area):
        self.ready = False
        self.owner = owner
        self.calls = []
        self.ObjectName, self.OwnerID = "AcDbHatch", 100
        self.Layer, self.Color = "0", 256
        self.PatternName, self.PatternType = pattern, 1
        self.PatternScale, self.PatternAngle = 1.0, 0.0
        self.AssociativeHatch, self.NumberOfLoops = associative, 1
        self.Area, self.Normal, self.Elevation = area, (0, 0, 1), 0.0
        self.HatchStyle, self.HatchObjectType = 0, 0

    @property
    def Handle(self):
        if not self.ready:
            raise AssertionError("Handle accessed before AppendOuterLoop")
        return "F1"

    def AppendOuterLoop(self, loop):
        self.calls.append("outer")
        self.loop = loop
        self.ready = True

    def Evaluate(self):
        self.calls.append("evaluate")
        assert self.ready


class HatchTests(unittest.TestCase):
    setUp = fixtures.BackendTests.setUp
    add_line = fixtures.BackendTests.add_line

    def setup_hatch(self, circle=False, coordinates=None):
        if circle:
            self.boundary = NS(Handle="B1", ObjectName="AcDbCircle", OwnerID=100, Layer="0",
                               Center=(0, 0, 0), Radius=5.0, Normal=(0, 0, 1))
            area = math.pi*25
        else:
            self.boundary = NS(Handle="B1", ObjectName="AcDbPolyline", OwnerID=100, Layer="0",
                               Coordinates=coordinates or (0, 0, 100, 0, 100, 60, 0, 60),
                               Closed=True, Elevation=0.0, Normal=(0, 0, 1), GetBulge=Mock(return_value=0.0))
            area = 6000
        self.ms.items.append(self.boundary)
        self.doc.Regen = Mock()
        self.native = None

        def add(pattern_type, pattern, associative, object_type):
            self.assertEqual((pattern_type, object_type), (1, 0))
            self.native = NativeHatch(self.ms, pattern, associative, area)
            self.ms.items.append(self.native)
            return self.native

        self.ms.AddHatch = Mock(side_effect=add)
        patcher = patch("autocad_mcp.windows.dispatch_array", side_effect=tuple)
        patcher.start()
        self.addCleanup(patcher.stop)

    def args(self, request_id="hatch", **settings):
        return Hatch(drawing_id=self.token, generation=1, request_id=request_id, units="mm",
                     boundary={"handle": "B1", "expected_fingerprint": self.engine._snapshot(self.boundary)["fingerprint"]},
                     **settings).model_dump(mode="json")

    def test_solid_circle_is_native_and_outer_is_first(self):
        self.setup_hatch(circle=True)
        before = self.engine._snapshot(self.boundary)
        result = self.engine.execute("acad_create_hatch", self.args(color_index=1))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["entity"]["type"], "AcDbHatch")
        self.assertEqual(result["entity"]["Color"], 1)
        self.assertAlmostEqual(result["entity"]["Area"], math.pi*25)
        self.assertEqual(self.native.calls, ["outer", "evaluate"])
        self.assertEqual(self.native.loop, (self.boundary,))
        self.assertEqual(self.engine._snapshot(self.boundary), before)
        self.assertTrue(result["boundary_unchanged"])
        self.doc.Regen.assert_called_once_with(1)

    def test_predefined_pattern_rotation_scale_and_by_layer_color(self):
        self.setup_hatch()
        result = self.engine.execute("acad_create_hatch", self.args(pattern="ANSI31", scale=10, angle_rad=0.5, associative=False))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["entity"]["PatternScale"], 10)
        self.assertEqual(result["entity"]["PatternAngle"], 0.5)
        self.assertEqual(result["entity"]["Color"], 256)
        self.assertFalse(result["entity"]["AssociativeHatch"])

    def test_replay_never_duplicates_hatch(self):
        self.setup_hatch()
        args = self.args()
        first = self.engine.execute("acad_create_hatch", args)
        self.assertTrue(first["ok"], first)
        replay = self.engine.execute("acad_create_hatch", args)
        self.assertTrue(replay["replayed"])
        self.assertEqual(self.ms.Count, 2)
        self.ms.AddHatch.assert_called_once()

    def test_stale_fingerprint_or_wrong_space_never_adds(self):
        self.setup_hatch(circle=True)
        args = self.args()
        self.boundary.Radius = 6
        r = self.engine.execute("acad_create_hatch", args)
        self.assertEqual(r["error"]["code"], "ENTITY_CHANGED")
        self.boundary.OwnerID = 200
        r = self.engine.execute("acad_create_hatch", {**args, "request_id": "space"})
        self.assertEqual(r["error"]["code"], "WRONG_SPACE")
        self.ms.AddHatch.assert_not_called()

    def test_open_bulged_and_self_intersecting_boundaries_rejected(self):
        self.setup_hatch()
        for index, change in enumerate(({"Closed": False}, {"Coordinates": (0,0,100,100,0,100,100,0)})):
            for key, value in change.items():
                setattr(self.boundary, key, value)
            r = self.engine.execute("acad_create_hatch", self.args(str(index)))
            self.assertEqual(r["error"]["code"], "HATCH_BOUNDARY", r)
            self.boundary.Closed = True
        self.boundary.Coordinates = (0,0,100,0,100,60,0,60)
        self.boundary.GetBulge.return_value = 0.5
        r = self.engine.execute("acad_create_hatch", self.args("bulged"))
        self.assertEqual(r["error"]["code"], "HATCH_BOUNDARY")
        self.ms.AddHatch.assert_not_called()

    def test_wrong_units_readonly_and_nonzero_plane_rejected(self):
        self.setup_hatch(circle=True)
        args = self.args()
        r = self.engine.execute("acad_create_hatch", {**args, "units": "inch"})
        self.assertEqual(r["error"]["code"], "UNITS_MISMATCH")
        self.engine.bindings[self.token].managed = False
        r = self.engine.execute("acad_create_hatch", {**args, "request_id": "readonly"})
        self.assertEqual(r["error"]["code"], "READ_ONLY_BINDING")
        self.engine.bindings[self.token].managed = True
        self.boundary.Center = (0,0,1)
        r = self.engine.execute("acad_create_hatch", self.args("plane"))
        self.assertEqual(r["error"]["code"], "UNSUPPORTED_PLANE")
        self.ms.AddHatch.assert_not_called()

    def test_pattern_density_guard_before_add(self):
        self.setup_hatch()
        r = self.engine.execute("acad_create_hatch", self.args(pattern="ANSI31", scale=0.0001))
        self.assertEqual(r["error"]["code"], "HATCH_DENSITY")
        self.ms.AddHatch.assert_not_called()

    def test_outer_loop_failure_does_not_access_invalid_hatch(self):
        self.setup_hatch()
        native = NativeHatch(self.ms, "SOLID", True, 6000)
        native.AppendOuterLoop = Mock(side_effect=RuntimeError("lost append response"))
        self.ms.AddHatch.side_effect = None
        self.ms.AddHatch.return_value = native
        args = self.args()
        r = self.engine.execute("acad_create_hatch", args)
        self.assertEqual(r["error"]["code"], "PARTIAL_WRITE")
        self.assertEqual(r["error"]["stage"], "append_outer_loop")
        self.assertEqual(r["error"]["known_handles"], [])
        self.assertEqual(r["error"]["recovery"]["model_count_before"], 1)
        self.assertTrue(self.engine.execute("acad_create_hatch", args)["replayed"])
        self.ms.AddHatch.assert_called_once()

    def test_evaluation_failure_reports_handle_and_does_not_retry(self):
        self.setup_hatch()
        native = NativeHatch(self.ms, "SOLID", True, 6000)
        native.Evaluate = Mock(side_effect=RuntimeError("evaluate failed"))
        self.ms.AddHatch.side_effect = None
        self.ms.AddHatch.return_value = native
        r = self.engine.execute("acad_create_hatch", self.args())
        self.assertEqual(r["error"]["code"], "PARTIAL_WRITE")
        self.assertIn("F1", r["error"]["known_handles"])
        self.doc.Regen.assert_not_called()

    def test_wrong_evaluated_area_is_partial_failure(self):
        self.setup_hatch()
        native = NativeHatch(self.ms, "SOLID", True, 1)
        self.ms.items.append(native)
        self.ms.AddHatch.side_effect = None
        self.ms.AddHatch.return_value = native
        # Handle resolution below traverses the ready boundary first.
        r = self.engine.execute("acad_create_hatch", self.args())
        self.assertEqual(r["error"]["code"], "PARTIAL_WRITE")
        self.assertEqual(r["error"]["cause"], "READBACK_FAILED")


class PolygonTests(unittest.TestCase):
    def test_rectangle_concave_and_translated_polygons(self):
        self.assertEqual(polygon_metrics([0,0,10,0,10,10,0,10])[0], 100)
        self.assertEqual(polygon_metrics([0,0,10,0,10,10,5,5,0,10])[0], 75)
        self.assertEqual(polygon_metrics([1e9,1e9,1e9-10,1e9,1e9-10,1e9-10,1e9,1e9-10])[0], 100)

    def test_degenerate_crossing_touching_and_overlapping_polygons(self):
        for coords in ([0,0,1,1,2,2], [0,0,1,1,0,1,1,0], [0,0,1,0,1,0,0,1],
                       [0,0,2,0,1,0,1,1,0,1], [0,0,2,0,2,2,1,0,0,2],
                       [0,0,1,0,1,float("nan")]):
            with self.subTest(coords=coords), self.assertRaises(ValueError):
                polygon_metrics(coords)


if __name__ == "__main__":
    unittest.main()
