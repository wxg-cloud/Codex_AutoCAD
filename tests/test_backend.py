"""No AutoCAD calls: check bindings, partial failures and durable write deduplication."""
from pathlib import Path
from types import SimpleNamespace as NS
import tempfile
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from autocad_mcp.backend import Backend
from autocad_mcp.storage import copy_exclusive, digest


class Collection:
    def __init__(self, items):
        self.items = items

    @property
    def Count(self):
        return len(self.items)

    def Item(self, key):
        if isinstance(key, int):
            return self.items[key]
        return next(item for item in self.items if item.Name.casefold() == key.casefold())


class BackendTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.engine = Backend(self.root)
        self.addCleanup(self.engine.close)
        self.layer = NS(Name="0", Lock=False, Freeze=False, LayerOn=True)
        self.ms = Collection([])
        self.ms.ObjectID = 100
        self.ms.AddLine = Mock(side_effect=self.add_line)
        self.variables = {"INSUNITS": 4, "CMDACTIVE": 0}
        self.doc = NS(_oleobj_=object(), Name="test.dwg", FullName="", Active=True, ReadOnly=False,
                      ElevationModelSpace=0.0, ModelSpace=self.ms, Layers=Collection([self.layer]),
                      GetVariable=self.variables.__getitem__)
        self.doc.HandleToObject = lambda h: next(e for e in self.ms.items if e.Handle == h)
        self.app = NS(Version="24.3s", Documents=Collection([self.doc]), ActiveDocument=self.doc,
                      GetAcadState=lambda: NS(IsQuiescent=True))
        for name, result in (("acad_process_ids", [123]), ("attach", self.app), ("process_id", 123)):
            patcher = patch("autocad_mcp.windows." + name, return_value=result)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch("autocad_mcp.windows.doubles", side_effect=tuple)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.engine._application()
        self.token = self.engine._register(self.doc, managed=True)

    def add_line(self, start, end):
        e = NS(Handle="A" + str(len(self.ms.items)), ObjectName="AcDbLine", Layer="0", OwnerID=100,
               StartPoint=start, EndPoint=end)
        self.ms.items.append(e)
        return e

    def line_args(self, request_id="test"):
        return dict(drawing_id=self.token, generation=1, units="mm", request_id=request_id,
                    layer="0", start=[0, 0, 0], end=[100, 0, 0])

    def test_same_request_is_replayed_without_second_entity(self):
        result = self.engine.execute("acad_create_line", self.line_args())
        replay = self.engine.execute("acad_create_line", self.line_args())
        self.assertTrue(result["ok"], result)
        self.assertTrue(replay["replayed"])
        self.assertEqual(self.ms.Count, 1)

    def test_conflicting_request_rejected(self):
        self.engine.execute("acad_create_line", self.line_args())
        result = self.engine.execute("acad_create_line", {**self.line_args(), "end": [200, 0, 0]})
        self.assertEqual(result["error"]["code"], "REQUEST_CONFLICT")
        self.assertEqual(self.ms.Count, 1)

    def test_unfinished_request_never_replayed_after_restart(self):
        args = self.line_args()
        self.engine.journal.begin("test", digest({"tool": "acad_create_line", "arguments": args}))
        other = Backend(self.root)
        try:
            result = other.execute("acad_create_line", args)
        finally:
            other.close()
        self.assertEqual(result["error"]["code"], "OUTCOME_UNKNOWN")
        self.ms.AddLine.assert_not_called()

    def test_read_only_binding_never_draws(self):
        self.engine.bindings[self.token].managed = False
        result = self.engine.execute("acad_create_line", self.line_args())
        self.assertEqual(result["error"]["code"], "READ_ONLY_BINDING")
        self.ms.AddLine.assert_not_called()

    def test_wrong_units_or_inactive_document_never_draws(self):
        result = self.engine.execute("acad_create_line", {**self.line_args(), "units": "inch"})
        self.assertEqual(result["error"]["code"], "UNITS_MISMATCH")
        self.doc.Active = False
        result = self.engine.execute("acad_create_line", self.line_args("inactive"))
        self.assertEqual(result["error"]["code"], "INACTIVE_DRAWING")
        self.ms.AddLine.assert_not_called()

    def test_wrong_version_and_multiple_instances_rejected(self):
        for version in ("24.2", "24.30", "25.0"):
            self.app.Version = version
            result = self.engine.execute("acad_status", {})
            self.assertEqual(result["error"]["code"], "WRONG_VERSION")
        with patch("autocad_mcp.windows.acad_process_ids", return_value=[1, 2]):
            result = self.engine.execute("acad_status", {})
            self.assertEqual(result["error"]["code"], "MULTIPLE_INSTANCES")

    def test_user_rename_revokes_write_binding(self):
        self.doc.FullName = "different.dwg"
        result = self.engine.execute("acad_create_line", self.line_args())
        self.assertEqual(result["error"]["code"], "STALE_BINDING")
        self.assertFalse(self.engine.bindings[self.token].managed)
        self.ms.AddLine.assert_not_called()

    def test_closed_document_does_not_fall_back_to_active(self):
        self.app.Documents = Collection([])
        result = self.engine.execute("acad_create_line", self.line_args())
        self.assertEqual(result["error"]["code"], "STALE_BINDING")
        self.ms.AddLine.assert_not_called()

    def test_locked_layer_and_nonzero_z_never_draw(self):
        self.layer.Lock = True
        result = self.engine.execute("acad_create_line", self.line_args())
        self.assertEqual(result["error"]["code"], "LOCKED_LAYER")
        self.layer.Lock = False
        result = self.engine.execute("acad_create_line", {**self.line_args("z"), "end": [1, 2, 3]})
        self.assertEqual(result["error"]["code"], "UNSUPPORTED_PLANE")
        self.ms.AddLine.assert_not_called()

    def test_possible_native_side_effect_prevents_blind_retry(self):
        def fail(*_):
            raise RuntimeError("COM response lost")
        self.ms.AddLine.side_effect = fail
        result = self.engine.execute("acad_create_line", self.line_args())
        self.assertEqual(result["error"]["code"], "PARTIAL_WRITE")
        again = self.engine.execute("acad_create_line", self.line_args())
        self.assertTrue(again["replayed"])
        self.assertEqual(self.ms.AddLine.call_count, 1)

    def test_changed_entity_precondition_rejected(self):
        result = self.engine.execute("acad_create_line", self.line_args())
        entity = result["entity"]
        self.ms.items[0].EndPoint = (200, 0, 0)
        args = dict(drawing_id=self.token, generation=1, request_id="delete", handle=entity["handle"], expected_fingerprint=entity["fingerprint"])
        result = self.engine.execute("acad_delete_entity", args)
        self.assertEqual(result["error"]["code"], "ENTITY_CHANGED")
        self.assertEqual(self.ms.Count, 1)

    def test_path_escape_rejected_before_open(self):
        source = self.root.parent / (self.root.name + ".dwg")
        source.write_bytes(b"test")
        self.addCleanup(source.unlink)
        self.app.Documents.Open = Mock()
        result = self.engine.execute("acad_open_drawing", dict(request_id="open", path=str(source), mode="working_copy"))
        self.assertEqual(result["error"]["code"], "PATH_DENIED")
        self.app.Documents.Open.assert_not_called()

    def test_backup_is_exclusive(self):
        source, backup = self.root / "source.dwg", self.root / "backup.dwg"
        source.write_bytes(b"original")
        copy_exclusive(source, backup)
        source.write_bytes(b"changed")
        with self.assertRaises(FileExistsError):
            copy_exclusive(source, backup)
        self.assertEqual(backup.read_bytes(), b"original")


if __name__ == "__main__":
    unittest.main()
