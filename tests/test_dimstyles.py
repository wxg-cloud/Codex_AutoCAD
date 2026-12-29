"""Offline contracts, native-style semantics and failure safety. No AutoCAD required."""
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace as NS
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from pydantic import ValidationError
from autocad_mcp import models as m
from autocad_mcp.backend import Backend
from autocad_mcp.dimstyles import DIM_FIELDS, effective_settings
from autocad_mcp.server import TOOLS, tool_definitions

DEFAULTS = dict(zip(DIM_FIELDS, [2.5, 2.5, 1.0, 2, 0.625, 1.25, 0.625, 1.0, 0, 0, 0, "Standard"]))
ATTRS = {a: k for k, (a, _) in DIM_FIELDS.items()}


class Collection:
    def __init__(self, items=()):
        self.items = list(items)

    @property
    def Count(self):
        return len(self.items)

    def Item(self, key):
        return self.items[key] if type(key) is int else next(s for s in self.items if s.Name.casefold() == key.casefold())


class NativeStyle:
    def __init__(self, doc, name):
        self.doc, self.Name, self.Handle = doc, name, doc.next_id()
        self.settings = deepcopy(DEFAULTS)
        self.unexposed_data = {"other_native_setting": 123}
        self.CopyFrom = Mock(side_effect=self.copy_from)

    def copy_from(self, source):
        self.settings = deepcopy(source.settings if isinstance(source, NativeStyle) else effective_settings(source))
        self.unexposed_data = deepcopy(source.unexposed_data if isinstance(source, NativeStyle) else source.style.unexposed_data)


class NativeDim:
    def __init__(self, doc, p1, p2, text_position):
        self.doc, self.style, self.overrides = doc, doc.ActiveDimStyle, {}
        self.Handle, self.ObjectName, self.OwnerID = doc.next_id(), "AcDbAlignedDimension", 100
        self.Layer, self.Normal, self.Measurement = "0", (0, 0, 1), 10.0
        self.ExtLine1Point, self.ExtLine2Point, self.TextPosition = p1, p2, text_position
        self.fail_delete = False

    @property
    def StyleName(self):
        return self.style.Name

    @StyleName.setter
    def StyleName(self, name):
        self.style = self.doc.DimStyles.Item(name)
        self.overrides.clear()  # Observed in real AutoCAD 2024; not preserve-overrides fiction.

    def __getattr__(self, attr):
        if attr in ATTRS:
            key = ATTRS[attr]
            return self.overrides.get(key, self.style.settings[key])
        raise AttributeError(attr)

    def __setattr__(self, attr, value):
        if attr in ATTRS:
            self.overrides[ATTRS[attr]] = value
        else:
            object.__setattr__(self, attr, value)

    def Update(self):
        pass

    def Delete(self):
        if self.fail_delete:
            raise RuntimeError("lost Delete response")
        self.doc.ModelSpace.items.remove(self)


class FakeDocument:
    def __init__(self):
        self.counter = 256
        self._oleobj_, self.Name, self.FullName = object(), "test.dwg", ""
        self.Active, self.ReadOnly, self.ElevationModelSpace = True, False, 0.0
        self.ModelSpace = Collection()
        self.ModelSpace.ObjectID = 100
        self.ModelSpace.AddDimAligned = Mock(side_effect=self.add_dim)
        self.Layers = Collection([NS(Name="0", Lock=False, Freeze=False, LayerOn=True)])
        self.ActiveLayer = self.Layers.Item(0)
        self.TextStyles = Collection([NS(Name="Standard", Height=0.0), NS(Name="Fixed", Height=5.0)])
        self.DimStyles = Collection([NativeStyle(self, "Standard")])
        self.DimStyles.Add = Mock(side_effect=self.add_style)
        self._active = self.DimStyles.Item(0)
        self.document_overrides = {}
        self.Regen = Mock()

    def next_id(self):
        self.counter += 1
        return f"{self.counter:X}"

    @property
    def ActiveDimStyle(self):
        return self._active

    @ActiveDimStyle.setter
    def ActiveDimStyle(self, value):
        self._active = value
        self.document_overrides.clear()

    def GetVariable(self, var):
        if var in {"INSUNITS", "CMDACTIVE"}:
            return 4 if var == "INSUNITS" else 0
        key = next(k for k, (_, v) in DIM_FIELDS.items() if v == var)
        return self.document_overrides.get(var, self.ActiveDimStyle.settings[key])

    def add_style(self, name):
        result = NativeStyle(self, name)
        self.DimStyles.items.append(result)
        return result

    def add_dim(self, *p):
        result = NativeDim(self, *p)
        self.ModelSpace.items.append(result)
        return result

    def HandleToObject(self, handle):
        return next(e for e in self.ModelSpace.items if e.Handle == handle)


class StyleBackendTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.engine = Backend(temp.name)
        self.addCleanup(self.engine.close)
        self.doc = FakeDocument()
        app = NS(Version="24.3s", Documents=Collection([self.doc]), GetAcadState=lambda: NS(IsQuiescent=True))
        for name, value in (("acad_process_ids", [123]), ("attach", app), ("process_id", 123)):
            p = patch("autocad_mcp.windows." + name, return_value=value)
            p.start(); self.addCleanup(p.stop)
        p = patch("autocad_mcp.windows.doubles", side_effect=tuple)
        p.start(); self.addCleanup(p.stop)
        self.engine._application()
        self.token = self.engine._register(self.doc, managed=True)
        self.base = dict(drawing_id=self.token, generation=1)
        self.seq = 0

    def call(self, tool, **args):
        self.seq += 1
        if not TOOLS[tool][2]:
            args.setdefault("request_id", f"test-{self.seq}")
        validated = TOOLS[tool][0].model_validate({**self.base, **args}).model_dump(mode="json")
        return self.engine.execute(tool, validated)

    def inspect(self, name="Standard"):
        r = self.call("acad_inspect_dimstyle", name=name, units="mm")
        self.assertTrue(r["ok"], r)
        return r["style"]

    def modify(self, fingerprint, **patch):
        return self.call("acad_modify_dimstyle", name="Standard", units="mm", settings=patch,
                         expected_supported_fingerprint=fingerprint, confirm_shared_update=True)

    def test_list_is_readonly_and_does_not_confuse_overrides(self):
        self.engine.bindings[self.token].managed = False
        self.doc.document_overrides["DIMTXT"] = 99.0
        r = self.call("acad_list_dimstyles")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["supported_document_settings"]["text_height"], 99)
        self.assertNotIn("settings", r["items"][0])
        self.doc.ModelSpace.AddDimAligned.assert_not_called()

    def test_inspect_reads_named_values_and_cleans_temporary_entity(self):
        self.doc.document_overrides["DIMTXT"] = 99.0
        data = self.inspect()
        self.assertEqual(data["settings"]["text_height"], 2.5)
        self.assertEqual(self.doc.ModelSpace.Count, 0)
        self.assertEqual(self.doc.GetVariable("DIMTXT"), 99)

    def test_inspect_rejects_readonly_units_and_inactive_without_probe(self):
        self.engine.bindings[self.token].managed = False
        self.assertEqual(self.call("acad_inspect_dimstyle", name="Standard", units="mm")["error"]["code"], "READ_ONLY_BINDING")
        self.engine.bindings[self.token].managed = True
        self.assertEqual(self.call("acad_inspect_dimstyle", name="Standard", units="inch")["error"]["code"], "UNITS_MISMATCH")
        self.doc.Active = False
        self.assertEqual(self.call("acad_inspect_dimstyle", name="Standard", units="mm")["error"]["code"], "INACTIVE_DRAWING")
        self.doc.ModelSpace.AddDimAligned.assert_not_called()

    def test_create_copies_true_named_style_without_global_override_pollution(self):
        self.doc.document_overrides["DIMTXT"] = 99.0
        r = self.call("acad_create_dimstyle", name="New", base_style="Standard", units="mm",
                      settings={"text_height": 3.5, "scale_factor": 20.0, "linear_scale_factor": 2.0})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.inspect("New")["settings"]["text_height"], 3.5)
        self.assertEqual(self.doc.ActiveDimStyle.Name, "Standard")
        self.assertEqual(self.doc.GetVariable("DIMTXT"), 99)
        self.assertEqual(self.doc.ModelSpace.Count, 0)

    def test_create_duplicate_and_missing_base_are_preflight_only(self):
        for name, base, code in [("standard", "Standard", "DIMSTYLE_EXISTS"), ("New", "Missing", "DIMSTYLE_NOT_FOUND")]:
            r = self.call("acad_create_dimstyle", name=name, base_style=base, units="mm")
            self.assertEqual(r["error"]["code"], code)
        self.doc.DimStyles.Add.assert_not_called()
        self.doc.ModelSpace.AddDimAligned.assert_not_called()

    def test_modify_keeps_native_backup_and_updates_shared_references(self):
        e = self.doc.add_dim((0,0,0), (10,0,0), (5,2,0))
        before = self.inspect()
        r = self.modify(before["supported_fingerprint"], text_height=4.0, arrowhead_size=3.0)
        self.assertTrue(r["ok"], r)
        backup = self.doc.DimStyles.Item(r["backup_style_name"])
        self.assertEqual(backup.settings, before["settings"])
        self.assertEqual(backup.unexposed_data, {"other_native_setting": 123})
        self.assertEqual(e.TextHeight, 4)
        self.assertEqual(self.doc.ModelSpace.Count, 1)

    def test_stale_style_fingerprint_does_not_modify_named_style(self):
        before = self.inspect()
        self.doc.ActiveDimStyle.settings["arrowhead_size"] = 17.0
        r = self.modify(before["supported_fingerprint"], text_height=4.0)
        self.assertEqual(r["error"]["cause"], "DIMSTYLE_CHANGED")
        self.assertFalse(r["error"]["recovery"]["named_style_modified"])
        self.assertEqual(self.doc.ActiveDimStyle.settings["text_height"], 2.5)
        self.assertEqual(self.doc.ModelSpace.Count, 0)
        self.doc.DimStyles.Add.assert_not_called()

    def test_same_write_request_replayed_without_extra_backup_or_probe(self):
        fp = self.inspect()["supported_fingerprint"]
        args = dict(name="Standard", units="mm", settings={"text_height": 4.0},
                    expected_supported_fingerprint=fp, confirm_shared_update=True, request_id="once")
        a = self.call("acad_modify_dimstyle", **args)
        count = self.doc.ModelSpace.AddDimAligned.call_count
        b = self.call("acad_modify_dimstyle", **args)
        self.assertTrue(a["ok"], a)
        self.assertTrue(b["replayed"])
        self.assertEqual(self.doc.ModelSpace.AddDimAligned.call_count, count)
        self.doc.DimStyles.Add.assert_called_once()

    def test_failed_native_copy_reports_backup_and_no_blind_retry(self):
        fp = self.inspect()["supported_fingerprint"]
        self.doc.ActiveDimStyle.CopyFrom.side_effect = RuntimeError("COM write response lost")
        r = self.modify(fp, text_height=4.0)
        self.assertEqual(r["error"]["code"], "PARTIAL_WRITE")
        recovery = r["error"]["recovery"]
        self.assertTrue(recovery["backup_style_complete"])
        self.assertEqual(recovery["named_style_modified"], "possibly")
        self.assertEqual(self.doc.ModelSpace.Count, 0)

    def test_temp_cleanup_failure_is_not_success(self):
        def add(*p):
            e = self.doc.add_dim(*p); e.fail_delete = True; return e
        self.doc.ModelSpace.AddDimAligned.side_effect = add
        r = self.call("acad_inspect_dimstyle", name="Standard", units="mm")
        self.assertEqual(r["error"]["cause"], "TEMP_CLEANUP_FAILED")
        self.assertEqual(r["error"]["stage"], "cleanup_temporary_dimension")
        self.assertFalse(r["error"]["recovery"]["temporary_dimensions"][0]["deleted"])

    def test_failed_probe_creation_is_unknown_partial_not_retried(self):
        self.doc.ModelSpace.AddDimAligned.side_effect = RuntimeError("COM Add response lost")
        args = dict(name="Standard", units="mm", request_id="probe-once")
        r = self.call("acad_inspect_dimstyle", **args)
        self.assertEqual(r["error"]["code"], "PARTIAL_WRITE")
        self.assertIsNone(r["error"]["recovery"]["temporary_dimensions"][0]["handle"])
        self.assertTrue(self.call("acad_inspect_dimstyle", **args)["replayed"])
        self.doc.ModelSpace.AddDimAligned.assert_called_once()

    def test_backup_readback_failure_leaves_target_unchanged(self):
        fp = self.inspect()["supported_fingerprint"]
        def add(name):
            backup = self.doc.add_style(name)
            backup.CopyFrom.side_effect = lambda source: backup.settings.update(text_height=999.0)
            return backup
        self.doc.DimStyles.Add.side_effect = add
        r = self.modify(fp, text_height=4.0)
        self.assertEqual(r["error"]["cause"], "BACKUP_FAILED")
        self.assertFalse(r["error"]["recovery"]["named_style_modified"])
        self.doc.ActiveDimStyle.CopyFrom.assert_not_called()
        self.assertEqual(self.doc.ModelSpace.Count, 0)

    def test_unknown_or_fixed_text_style_is_rejected_before_probe(self):
        self.doc.TextStyles.items.append(NS(Name="TinyFixed", Height=1e-9))
        for textstyle, code in [("Missing", "TEXTSTYLE_NOT_FOUND"), ("Fixed", "FIXED_TEXT_HEIGHT"), ("TinyFixed", "FIXED_TEXT_HEIGHT")]:
            r = self.call("acad_create_dimstyle", name="New", base_style="Standard", units="mm", settings={"text_style": textstyle})
            self.assertEqual(r["error"]["code"], code)
        self.doc.ModelSpace.AddDimAligned.assert_not_called()

    def test_zero_annotative_scale_rejected_without_creating_style(self):
        self.doc.ActiveDimStyle.settings["scale_factor"] = 0.0
        r = self.call("acad_create_dimstyle", name="New", base_style="Standard", units="mm")
        self.assertEqual(r["error"]["cause"], "UNSUPPORTED_DIMSTYLE")
        self.assertEqual(self.doc.ModelSpace.Count, 0)
        self.doc.DimStyles.Add.assert_not_called()

    def test_locked_active_layer_prevents_temporary_entity(self):
        self.doc.ActiveLayer.Lock = True
        r = self.call("acad_inspect_dimstyle", name="Standard", units="mm")
        self.assertEqual(r["error"]["code"], "LOCKED_LAYER")
        self.doc.ModelSpace.AddDimAligned.assert_not_called()

    def test_set_current_acknowledges_document_override_reset(self):
        s = self.doc.add_style("Other")
        s.settings["text_height"] = 5.0
        self.doc.document_overrides["DIMTXT"] = 99.0
        r = self.call("acad_set_current_dimstyle", name="Other", confirm_reset_document_overrides=True)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["before"]["supported_document_settings"]["text_height"], 99)
        self.assertEqual(self.doc.GetVariable("DIMTXT"), 5)

    def test_apply_style_changes_named_reference_and_effective_settings(self):
        self.doc.add_style("Other").settings["text_height"] = 5.0
        e = self.doc.add_dim((0,0,0), (10,0,0), (5,2,0))
        e.TextHeight = 99.0
        snapshot = self.engine._snapshot(e)
        r = self.call("acad_apply_dimstyle", name="Other", units="mm", handle=e.Handle,
                      expected_fingerprint=snapshot["fingerprint"], confirm_reset_entity_overrides=True)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["entity"]["StyleName"], "Other")
        self.assertEqual(r["entity"]["effective_settings"]["text_height"], 5)
        self.assertEqual(self.doc.ModelSpace.Count, 1)

    def test_entity_fingerprint_includes_style_geometry_and_settings(self):
        e = self.doc.add_dim((0,0,0), (10,0,0), (5,2,0))
        fp = self.engine._snapshot(e)["fingerprint"]
        e.TextHeight = 7.0
        self.assertNotEqual(fp, self.engine._snapshot(e)["fingerprint"])
        r = self.call("acad_apply_dimstyle", name="Standard", units="mm", handle=e.Handle,
                      expected_fingerprint=fp, confirm_reset_entity_overrides=True)
        self.assertEqual(r["error"]["code"], "ENTITY_CHANGED")
        self.doc.ModelSpace.AddDimAligned.assert_not_called()

    def test_human_edit_during_probe_is_not_overwritten_by_apply(self):
        e = self.doc.add_dim((0,0,0), (10,0,0), (5,2,0))
        fp = self.engine._snapshot(e)["fingerprint"]
        def add(*points):
            e.TextHeight = 27.0
            return self.doc.add_dim(*points)
        self.doc.ModelSpace.AddDimAligned.side_effect = add
        r = self.call("acad_apply_dimstyle", name="Standard", units="mm", handle=e.Handle,
                      expected_fingerprint=fp, confirm_reset_entity_overrides=True)
        self.assertEqual(r["error"]["cause"], "ENTITY_CHANGED")
        self.assertEqual(e.TextHeight, 27)
        self.assertEqual(self.doc.ModelSpace.Count, 1)

    def test_apply_rejects_wrong_entity_space_or_locked_target(self):
        e = self.doc.add_dim((0,0,0), (10,0,0), (5,2,0))
        e.OwnerID = 200
        r = self.call("acad_apply_dimstyle", name="Standard", units="mm", handle=e.Handle,
                      expected_fingerprint=self.engine._snapshot(e)["fingerprint"], confirm_reset_entity_overrides=True)
        self.assertEqual(r["error"]["code"], "WRONG_SPACE")
        e.OwnerID = 100
        self.doc.ActiveLayer.Lock = True
        r = self.call("acad_apply_dimstyle", name="Standard", units="mm", handle=e.Handle,
                      expected_fingerprint=self.engine._snapshot(e)["fingerprint"], confirm_reset_entity_overrides=True)
        self.assertEqual(r["error"]["code"], "LOCKED_LAYER")
        self.doc.ModelSpace.AddDimAligned.assert_not_called()

    def test_original_create_dimension_remains_compatible(self):
        r = self.call("acad_create_dimension", units="mm", p1=[0,0,0], p2=[10,0,0], text_position=[5,2,0])
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["entity"]["StyleName"], "Standard")
        self.doc.ModelSpace.AddDimAligned.assert_called_once()

    def test_create_dimension_optional_named_style(self):
        self.doc.add_style("Other").settings["text_height"] = 5.0
        r = self.call("acad_create_dimension", units="mm", p1=[0,0,0], p2=[10,0,0], text_position=[5,2,0], style_name="Other")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["entity"]["effective_settings"]["text_height"], 5)
        self.assertEqual(self.doc.ModelSpace.Count, 1)


class StyleContracts(unittest.TestCase):
    def test_27_tools_and_write_annotations(self):
        defs = {t.name:t for t in tool_definitions()}
        self.assertEqual(len(defs), 27)
        for name in ("acad_inspect_dimstyle", "acad_create_dimstyle", "acad_modify_dimstyle", "acad_set_current_dimstyle", "acad_apply_dimstyle"):
            self.assertFalse(defs[name].annotations.readOnlyHint)
            self.assertFalse(defs[name].inputSchema["additionalProperties"])
        self.assertTrue(defs["acad_list_dimstyles"].annotations.readOnlyHint)
        self.assertTrue(defs["acad_modify_dimstyle"].annotations.destructiveHint)

    def test_bad_patches_reject_coercion_nonfinite_unknown_and_null(self):
        for patch in ({"scale_factor":0}, {"text_height":True}, {"arrowhead_size":float("nan")},
                      {"linear_scale_factor":-1}, {"text_gap":"2"}, {"text_height":None},
                      {"primary_units_precision":9}, {"text_color":257}, {"text_color":True},
                      {"command":"DIMSTYLE"}, {"TextHeight":3}):
            with self.subTest(patch=patch), self.assertRaises(ValidationError):
                m.DimSettings.model_validate(patch)
        with self.assertRaises(ValidationError): m.DimPatch()
        self.assertEqual(m.DimSettings(text_color=0, arrowhead_size=0).text_color, 0)

    def test_confirmation_is_boolean_true_not_one(self):
        base = dict(drawing_id="d", generation=1, request_id="r", name="Standard")
        for value in (1, 1.0, False, "true", None):
            with self.subTest(value=value), self.assertRaises(ValidationError):
                m.SetDimStyle(**base, confirm_reset_document_overrides=value)
        self.assertTrue(m.SetDimStyle(**base, confirm_reset_document_overrides=True).confirm_reset_document_overrides)

    def test_invalid_style_symbols_rejected(self):
        base = dict(drawing_id="d", generation=1, request_id="r", units="mm")
        for name in ("", " Bad", "Bad ", "x|s", "a\nb", "a/b", "a\\b"):
            with self.subTest(name=name), self.assertRaises(ValidationError):
                m.InspectDimStyle(**base, name=name)


if __name__ == "__main__":
    unittest.main()
