"""Bound-document ActiveX operations. Never operate by looking up ActiveDocument."""
from dataclasses import dataclass
from pathlib import Path
import json
import math
import re
import uuid

from . import windows
from .models import UNITS
from .hatch_geometry import polygon_metrics
from .storage import Journal, copy_exclusive, digest, file_digest


class CadError(Exception):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code, self.message, self.details = code, message, details


def failure(code, message, **details):
    return {"ok": False, "error": {"code": code, "message": message, **details}}


def close_enough(a, b):
    if isinstance(a, (list, tuple)):
        return len(a) == len(b) and all(close_enough(x, y) for x, y in zip(a, b))
    return math.isclose(float(a), float(b), rel_tol=1e-10, abs_tol=1e-8)


@dataclass
class Binding:
    doc: object
    pid: int
    name: str
    path: str
    managed: bool
    generation: int = 1
    backup_needed: bool = False


class Backend:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.journal = Journal(self.root)
        self.bindings = {}
        self.session_id = uuid.uuid4().hex
        self.stage = "preflight"
        self.known_handles = []
        self.recovery = {}
        self.app = None
        self.pid = None

    def close(self):
        # Release COM proxies on the same STA that acquired them. Do not close CAD documents.
        self.bindings.clear()
        self.app = None
        self.journal.close()

    def execute(self, tool, args):
        request_id = args.get("request_id")
        self.stage, self.known_handles, self.recovery = "preflight", [], {}
        with self.journal.lock():
            fingerprint = digest({"tool": tool, "arguments": args})
            if request_id:
                cached = self.journal.find(request_id)
                if cached:
                    old_digest, result = cached
                    if old_digest != fingerprint:
                        return failure("REQUEST_CONFLICT", "request_id was already used with different arguments.")
                    if result is None:
                        return failure("OUTCOME_UNKNOWN", "An earlier request did not finish recording. Inspect CAD; do not replay with a new request_id.")
                    return {**json.loads(result), "replayed": True}
                self.journal.begin(request_id, fingerprint)
            try:
                method = getattr(self, tool.removeprefix("acad_"))
                data = method(**{k: v for k, v in args.items() if k != "request_id"})
                result = {"ok": True, "session_id": self.session_id, **data}
            except CadError as exc:
                result = failure(exc.code, exc.message, **exc.details)
                if self.stage != "preflight":
                    result["error"].update(code="PARTIAL_WRITE", cause=exc.code, stage=self.stage,
                                           known_handles=self.known_handles, recovery=self.recovery,
                                           action="Inspect the bound drawing before issuing another write.")
            except Exception as exc:
                hresult = getattr(exc, "hresult", None)
                partial = self.stage != "preflight"
                code = "PARTIAL_WRITE" if partial else "COM_ERROR" if hresult is not None else "OPERATION_FAILED"
                result = failure(code, str(exc), hresult=hresult, stage=self.stage,
                                 known_handles=self.known_handles, recovery=self.recovery,
                                 action="Inspect CAD; never automatically retry a write." if partial else "Check CAD state and paths.")
            if request_id:
                result["request_id"] = request_id
                self.journal.finish(request_id, result)
            self.journal.log(tool, request_id, result)
            return result

    def _application(self, write=False):
        ids = windows.acad_process_ids()
        if not ids:
            raise CadError("CAD_NOT_RUNNING", "Start AutoCAD 2024 in the same Windows session as Codex.")
        if len(ids) != 1:
            raise CadError("MULTIPLE_INSTANCES", "Keep exactly one acad.exe instance for unambiguous control.", process_ids=ids)
        try:
            app = windows.attach()
        except Exception as exc:
            raise CadError("CAD_NOT_ACCESSIBLE", "Cannot attach to the desktop COM instance. Run MCP at the same user/elevation as AutoCAD.") from exc
        version = str(app.Version)
        if not re.match(r"^24[.]3(?![0-9])", version):
            raise CadError("WRONG_VERSION", "This server targets AutoCAD 2024 (24.3).", version=version)
        pid = windows.process_id(app)
        if ids != [pid]:
            raise CadError("INSTANCE_CHANGED", "COM instance does not match the enumerated AutoCAD process.")
        if not app.GetAcadState().IsQuiescent:
            raise CadError("CAD_BUSY", "Finish the active CAD command and close modal dialogs first.")
        self.app, self.pid = app, pid
        return app

    def _register(self, doc, managed=False):
        for token, binding in self.bindings.items():
            if binding.pid == self.pid and binding.doc._oleobj_ == doc._oleobj_:
                return token
        token = uuid.uuid4().hex
        self.bindings[token] = Binding(doc, self.pid, str(doc.Name), str(doc.FullName), managed)
        return token

    def _info(self, token):
        b = self.bindings[token]
        return {"drawing_id": token, "generation": b.generation, "name": str(b.doc.Name),
                "path": str(b.doc.FullName), "active": bool(b.doc.Active), "read_only": bool(b.doc.ReadOnly),
                "writable_by_server": b.managed and not bool(b.doc.ReadOnly),
                "insunits": int(b.doc.GetVariable("INSUNITS")), "model_count": int(b.doc.ModelSpace.Count),
                "layer_count": int(b.doc.Layers.Count)}

    def _bound(self, drawing_id, generation, write=False, units=None):
        app = self._application(write)
        b = self.bindings.get(drawing_id)
        if b is None or b.pid != self.pid:
            raise CadError("STALE_BINDING", "Call acad_list_drawings to obtain current session drawing IDs.")
        if not any(b.doc._oleobj_ == app.Documents.Item(i)._oleobj_ for i in range(int(app.Documents.Count))):
            raise CadError("STALE_BINDING", "The bound document was closed.")
        if str(b.doc.FullName) != b.path or str(b.doc.Name) != b.name:
            # Detect user SAVEAS/rename; never silently grant write access to another file.
            b.generation += 1
            b.managed = False
            b.name, b.path = str(b.doc.Name), str(b.doc.FullName)
            raise CadError("STALE_BINDING", "Document identity changed outside MCP; list drawings again.")
        if generation != b.generation:
            raise CadError("STALE_BINDING", "Use the drawing's current generation.", generation=b.generation)
        if write:
            if not b.managed or b.doc.ReadOnly:
                raise CadError("READ_ONLY_BINDING", "Writes are allowed only to MCP-created drawings or its backed-up working copies.")
            if not b.doc.Active:
                raise CadError("INACTIVE_DRAWING", "Activate the target drawing in AutoCAD first.")
            if int(b.doc.GetVariable("CMDACTIVE")) != 0:
                raise CadError("CAD_BUSY", "An AutoCAD command is still active.")
            if abs(float(b.doc.ElevationModelSpace)) > 1e-9:
                raise CadError("UNSUPPORTED_PLANE", "This version writes only at zero model-space elevation.")
            if units is not None and int(b.doc.GetVariable("INSUNITS")) != UNITS[units]:
                raise CadError("UNITS_MISMATCH", "Input units do not match the target drawing.")
            if b.backup_needed:
                source = Path(b.path)
                if not source.is_absolute() or not source.is_file():
                    raise CadError("BACKUP_FAILED", "The previously saved drawing is no longer available.")
                backup = self._folder("backups") / (uuid.uuid4().hex + "-" + source.name)
                copy_exclusive(source, backup)
                b.backup_needed = False
                self.recovery["backup"] = str(backup)
        return b

    def _folder(self, name):
        folder = self.root / "drawings" / name
        if not folder.resolve().is_relative_to(self.root):
            raise CadError("PATH_DENIED", "Drawing folders must remain inside this project.")
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def _layer(self, doc, name):
        names = [str(doc.Layers.Item(i).Name) for i in range(int(doc.Layers.Count))]
        if name.casefold() not in {n.casefold() for n in names}:
            raise CadError("LAYER_NOT_FOUND", "Create the layer before drawing.", layer=name)
        layer = doc.Layers.Item(name)
        if layer.Lock or layer.Freeze or not layer.LayerOn:
            raise CadError("LOCKED_LAYER", "Target layer must be unlocked, thawed and on.", layer=name)
        return layer

    @staticmethod
    def _point(values):
        if len(values) != 3 or abs(values[2]) > 1e-9:
            raise CadError("UNSUPPORTED_PLANE", "Points must have z=0 in WCS.")
        return windows.doubles(values)

    def _snapshot(self, entity, model=None):
        kind = str(entity.ObjectName)
        if model is not None and int(entity.OwnerID) != int(model.ObjectID):
            raise CadError("WRONG_SPACE", "Only direct model-space entities are supported.")
        data = {"handle": str(entity.Handle), "type": kind, "layer": str(entity.Layer), "space": "model"}
        fields = {"AcDbLine": ("StartPoint", "EndPoint"), "AcDbCircle": ("Center", "Radius", "Normal"),
                  "AcDbArc": ("Center", "Radius", "StartAngle", "EndAngle", "Normal"),
                  "AcDbPolyline": ("Coordinates", "Closed", "Elevation", "Normal"),
                  "AcDbText": ("TextString", "InsertionPoint", "Height"),
                  "AcDbAlignedDimension": ("Measurement", "TextPosition"),
                  "AcDbHatch": ("PatternName", "PatternType", "PatternScale", "PatternAngle",
                                "AssociativeHatch", "NumberOfLoops", "Area", "Normal",
                                "Elevation", "HatchStyle", "HatchObjectType", "Color")}
        for attr in fields.get(kind, ()):
            value = getattr(entity, attr)
            data[attr] = list(value) if isinstance(value, tuple) else value
        if "Normal" in data and not close_enough(data["Normal"], [0, 0, 1]):
            data["supported_plane"] = False
        data["fingerprint"] = digest(data)
        return data

    def _entity(self, b, handle, expected=None):
        try:
            e = b.doc.HandleToObject(handle)
        except Exception as exc:
            raise CadError("ENTITY_NOT_FOUND", "Entity handle does not exist in this drawing.") from exc
        snapshot = self._snapshot(e, b.doc.ModelSpace)
        if expected is not None and snapshot["fingerprint"] != expected:
            raise CadError("ENTITY_CHANGED", "Entity changed since it was read; call acad_get_entity again.")
        return e, snapshot

    def _created(self, b, entity, layer):
        self.known_handles.append(str(entity.Handle))
        entity.Layer = layer
        # Read via document handle rather than trusting the object returned by Add*.
        readback, data = self._entity(b, str(entity.Handle))
        if str(readback.Layer).casefold() != layer.casefold():
            raise CadError("READBACK_FAILED", "Created entity layer differs from requested layer.")
        return {"entity": data, "saved": False}

    def status(self):
        app = self._application()
        active = self._register(app.ActiveDocument) if int(app.Documents.Count) else None
        return {"version": str(app.Version), "process_id": self.pid, "document_count": int(app.Documents.Count),
                "active_drawing": self._info(active) if active else None}

    def list_drawings(self):
        app = self._application()
        return {"drawings": [self._info(self._register(app.Documents.Item(i))) for i in range(int(app.Documents.Count))]}

    def new_drawing(self, units):
        app = self._application(True)
        self.stage = "create_document"
        doc = app.Documents.Add()
        token = self._register(doc, managed=True)
        self.recovery["drawing_id"] = token
        if not doc.Active or doc.ReadOnly:
            raise CadError("NEW_DOCUMENT_UNAVAILABLE", "New document is not active and writable.")
        doc.SetVariable("INSUNITS", UNITS[units])
        if int(doc.GetVariable("INSUNITS")) != UNITS[units]:
            raise CadError("READBACK_FAILED", "New drawing units did not match.")
        return {**self._info(token), "saved": False}

    def open_drawing(self, path, mode):
        app = self._application(True)
        source = Path(path)
        if not source.is_absolute():
            source = self.root / source
        source = source.resolve(strict=True)
        if not source.is_relative_to(self.root) or source.suffix.lower() != ".dwg" or not source.is_file():
            raise CadError("PATH_DENIED", "Select an existing .dwg file inside the project.")
        if any(":" in p for p in source.relative_to(self.root).parts):
            raise CadError("PATH_DENIED", "Alternate data streams are not accepted.")
        target, backup = source, None
        if mode == "working_copy":
            backup = self._folder("backups") / (uuid.uuid4().hex + "-" + source.name)
            target = self._folder("work") / (uuid.uuid4().hex + "-" + source.name)
            copy_exclusive(source, backup)
            copy_exclusive(backup, target)
            self.recovery.update(backup=str(backup), working_copy=str(target))
        self.stage = "open_document"
        doc = app.Documents.Open(str(target), mode == "read_only")
        token = self._register(doc, managed=mode == "working_copy")
        self.recovery["drawing_id"] = token
        if mode == "read_only" and not doc.ReadOnly:
            raise CadError("READBACK_FAILED", "AutoCAD did not honor read-only open.")
        return {**self._info(token), "source": str(source), "source_sha256": file_digest(source),
                "backup": str(backup) if backup else None}

    def list_layers(self, drawing_id, generation, offset, limit):
        b = self._bound(drawing_id, generation)
        layers = b.doc.Layers
        total = int(layers.Count)
        items = []
        for i in range(offset, min(offset + limit, total)):
            layer = layers.Item(i)
            items.append({"name": str(layer.Name), "locked": bool(layer.Lock), "frozen": bool(layer.Freeze),
                          "on": bool(layer.LayerOn), "color_index": int(layer.Color),
                          "linetype": str(layer.Linetype), "lineweight": int(layer.Lineweight)})
        return {"items": items, "total": total, "next_offset": offset + len(items) if offset + len(items) < total else None}

    def list_entities(self, drawing_id, generation, offset, limit):
        b = self._bound(drawing_id, generation)
        ms = b.doc.ModelSpace
        total = int(ms.Count)
        items = [self._snapshot(ms.Item(i), ms) for i in range(offset, min(offset + limit, total))]
        return {"items": items, "total": total, "next_offset": offset + len(items) if offset + len(items) < total else None,
                "pagination": "Live offsets; restart at 0 after drawing edits."}

    def get_entity(self, drawing_id, generation, handle):
        b = self._bound(drawing_id, generation)
        return {"entity": self._entity(b, handle)[1]}

    def create_layer(self, drawing_id, generation, name, style):
        b = self._bound(drawing_id, generation, True)
        layers = b.doc.Layers
        for i in range(int(layers.Count)):
            existing = layers.Item(i)
            if str(existing.Name).casefold() == name.casefold():
                for attr, value in (("Color", style["color_index"]), ("Linetype", style["linetype"]), ("Lineweight", style["lineweight"])):
                    if value is not None and getattr(existing, attr) != value:
                        raise CadError("LAYER_CONFLICT", "Existing layer style differs; it was left unchanged.")
                self._layer(b.doc, name)
                return {"name": str(existing.Name), "created": False}
        if style["linetype"] is not None:
            available = {str(b.doc.Linetypes.Item(i).Name).casefold() for i in range(int(b.doc.Linetypes.Count))}
            if style["linetype"].casefold() not in available:
                raise CadError("LINETYPE_NOT_LOADED", "Requested linetype is not loaded; no layer was created.")
        self.stage = "create_layer"
        layer = layers.Add(name)
        for attr, value in (("Color", style["color_index"]), ("Linetype", style["linetype"]), ("Lineweight", style["lineweight"])):
            if value is not None:
                setattr(layer, attr, value)
                if getattr(layer, attr) != value:
                    raise CadError("READBACK_FAILED", "Layer style readback mismatch.")
        return {"name": str(layer.Name), "created": True, "saved": False}

    def _geometry(self, drawing_id, generation, units, layer):
        b = self._bound(drawing_id, generation, True, units)
        actual = str(self._layer(b.doc, layer).Name)
        return b, actual

    def create_line(self, drawing_id, generation, units, layer, start, end):
        b, layer = self._geometry(drawing_id, generation, units, layer)
        p, q = self._point(start), self._point(end)
        self.stage = "add_line"
        result = self._created(b, b.doc.ModelSpace.AddLine(p, q), layer)
        if not close_enough(result["entity"]["StartPoint"], start) or not close_enough(result["entity"]["EndPoint"], end):
            raise CadError("READBACK_FAILED", "Line geometry readback mismatch.")
        return result

    def create_circle(self, drawing_id, generation, units, layer, center, radius):
        b, layer = self._geometry(drawing_id, generation, units, layer)
        p = self._point(center)
        self.stage = "add_circle"
        result = self._created(b, b.doc.ModelSpace.AddCircle(p, radius), layer)
        if not close_enough(result["entity"]["Center"], center) or not close_enough(result["entity"]["Radius"], radius):
            raise CadError("READBACK_FAILED", "Circle geometry readback mismatch.")
        return result

    def create_arc(self, drawing_id, generation, units, layer, center, radius, start_rad, end_rad):
        b, layer = self._geometry(drawing_id, generation, units, layer)
        p = self._point(center)
        self.stage = "add_arc"
        result = self._created(b, b.doc.ModelSpace.AddArc(p, radius, start_rad, end_rad), layer)
        data = result["entity"]
        if not all(close_enough(data[k], v) for k, v in (("Center", center), ("Radius", radius), ("StartAngle", start_rad), ("EndAngle", end_rad))):
            raise CadError("READBACK_FAILED", "Arc geometry readback mismatch.")
        return result

    def create_polyline(self, drawing_id, generation, units, layer, vertices, closed):
        b, layer = self._geometry(drawing_id, generation, units, layer)
        coords = [n for xy in vertices for n in xy]
        self.stage = "add_polyline"
        entity = b.doc.ModelSpace.AddLightWeightPolyline(windows.doubles(coords))
        self.known_handles.append(str(entity.Handle))
        if not close_enough(entity.Normal, [0, 0, 1]):
            raise CadError("UNSUPPORTED_PLANE", "Template generated a non-WCS polyline.")
        entity.Closed = closed
        result = self._created(b, entity, layer)
        if result["entity"]["Closed"] != closed or not close_enough(result["entity"]["Coordinates"], coords):
            raise CadError("READBACK_FAILED", "Polyline geometry readback mismatch.")
        return result

    def create_rectangle(self, drawing_id, generation, units, layer, minimum, maximum):
        x0, y0 = minimum
        x1, y1 = maximum
        return self.create_polyline(drawing_id, generation, units, layer,
                                    [[x0, y0], [x1, y0], [x1, y1], [x0, y1]], True)

    def create_text(self, drawing_id, generation, units, layer, position, text, height):
        b, layer = self._geometry(drawing_id, generation, units, layer)
        p = self._point(position)
        if any(c in text for c in ("\n", "\r", "\x00")) or "%%" in text:
            raise CadError("TEXT_FORMAT", "This tool accepts a single plain-text line without %% control codes.")
        self.stage = "add_text"
        result = self._created(b, b.doc.ModelSpace.AddText(text, p, height), layer)
        if result["entity"]["TextString"] != text or not close_enough(result["entity"]["Height"], height):
            raise CadError("READBACK_FAILED", "Text readback mismatch; inspect the template's text style.")
        return result

    def create_dimension(self, drawing_id, generation, units, layer, p1, p2, text_position):
        b, layer = self._geometry(drawing_id, generation, units, layer)
        a, c, p = self._point(p1), self._point(p2), self._point(text_position)
        self.stage = "add_dimension"
        return self._created(b, b.doc.ModelSpace.AddDimAligned(a, c, p), layer)

    def _hatch_boundary(self, b, reference):
        entity, data = self._entity(b, reference["handle"], reference["expected_fingerprint"])
        self._layer(b.doc, data["layer"])
        if data.get("supported_plane") is False:
            raise CadError("UNSUPPORTED_PLANE", "Hatch boundary must have WCS +Z normal.")
        if data["type"] == "AcDbCircle":
            center, radius = data["Center"], float(data["Radius"])
            if not all(math.isfinite(x) and abs(x) <= 1e9 for x in center) or abs(center[2]) > 1e-9:
                raise CadError("UNSUPPORTED_PLANE", "Hatch circle must lie at WCS z=0.")
            if not math.isfinite(radius) or not 0 < radius <= 1e9:
                raise CadError("HATCH_BOUNDARY", "Circle radius must be positive and finite.")
            area, diagonal = math.pi*radius*radius, math.sqrt(8)*radius
        elif data["type"] == "AcDbPolyline":
            if not data["Closed"]:
                raise CadError("HATCH_BOUNDARY", "Hatch boundary polyline must already be closed.")
            if not math.isfinite(data["Elevation"]) or abs(data["Elevation"]) > 1e-9:
                raise CadError("UNSUPPORTED_PLANE", "Hatch polyline must lie at WCS elevation=0.")
            try:
                area, diagonal = polygon_metrics(data["Coordinates"])
            except ValueError as exc:
                raise CadError("HATCH_BOUNDARY", str(exc)) from exc
            if any(not math.isclose(float(entity.GetBulge(i)), 0.0, abs_tol=1e-12)
                   for i in range(len(data["Coordinates"])//2)):
                raise CadError("HATCH_BOUNDARY", "Curved/bulged polylines are not supported in this version.")
        else:
            raise CadError("HATCH_BOUNDARY", "Select one closed circle or simple straight lightweight polyline.")
        return entity, data, area, diagonal

    def create_hatch(self, drawing_id, generation, units, layer, boundary, pattern, scale,
                     angle_rad, associative, color_index):
        b, layer = self._geometry(drawing_id, generation, units, layer)
        outer, before, area, diagonal = self._hatch_boundary(b, boundary)
        if pattern != "SOLID" and diagonal / scale > 1000:
            raise CadError("HATCH_DENSITY", "Pattern may be too dense. Increase scale so boundary diagonal/scale <= 1000.",
                           minimum_scale=diagonal/1000)
        # Marshal and complete ALL checks before creating an initially invalid COM object.
        loop = windows.dispatch_array([outer])
        self.recovery.update(drawing_id=drawing_id, generation=generation,
                             boundary_handle=before["handle"], model_count_before=int(b.doc.ModelSpace.Count),
                             hatch_may_be_incomplete=True)
        self.stage = "add_hatch"
        hatch = b.doc.ModelSpace.AddHatch(1, pattern, associative, 0)
        # Autodesk requires this as the very FIRST operation: not even Handle/Layer is read.
        self.stage = "append_outer_loop"
        hatch.AppendOuterLoop(loop)
        self.recovery["hatch_may_be_incomplete"] = False
        self.stage = "configure_hatch"
        self.known_handles.append(str(hatch.Handle))
        hatch.Layer = layer
        hatch.HatchStyle = 0
        if color_index is not None:
            hatch.Color = color_index
        else:
            hatch.Color = 256  # ByLayer, independent of the template's active entity color.
        if pattern != "SOLID":
            hatch.PatternScale = scale
            hatch.PatternAngle = angle_rad
        self.stage = "evaluate_hatch"
        hatch.Evaluate()
        b.doc.Regen(1)
        result = self._created(b, hatch, layer)
        data = result["entity"]
        if (data["PatternName"].upper() != pattern or data["PatternType"] != 1
                or data["HatchObjectType"] != 0 or data["HatchStyle"] != 0 or data["NumberOfLoops"] != 1
                or data.get("supported_plane") is False
                or not math.isfinite(data["Elevation"]) or abs(data["Elevation"]) > 1e-9
                or bool(data["AssociativeHatch"]) != associative
                or data["Color"] != (color_index if color_index is not None else 256)
                or not math.isfinite(data["Area"]) or data["Area"] <= 0
                or not math.isclose(data["Area"], area, rel_tol=1e-7, abs_tol=1e-7)
                or (pattern != "SOLID" and (not close_enough(data["PatternScale"], scale)
                                                       or not close_enough(data["PatternAngle"], angle_rad)))):
            raise CadError("READBACK_FAILED", "Native Hatch properties or evaluated area differ from the request.")
        after = self._entity(b, before["handle"])[1]
        if after["fingerprint"] != before["fingerprint"]:
            raise CadError("READBACK_FAILED", "Boundary changed during hatch creation; inspect the drawing.")
        return {**result, "boundary_handle": before["handle"], "boundary_unchanged": True,
                "area_units": f"{units}^2"}

    def _editable(self, drawing_id, generation, handle, expected_fingerprint, units=None):
        b = self._bound(drawing_id, generation, True, units)
        entity, before = self._entity(b, handle, expected_fingerprint)
        if before["type"] not in {"AcDbLine", "AcDbCircle", "AcDbArc", "AcDbPolyline", "AcDbText"}:
            raise CadError("UNSUPPORTED_ENTITY", "Editing is limited to simple model-space geometry and single-line text.")
        if before.get("supported_plane") is False:
            raise CadError("UNSUPPORTED_PLANE", "Entity is outside the supported WCS XY plane.")
        self._layer(b.doc, before["layer"])
        return b, entity, before

    def move_entity(self, drawing_id, generation, handle, expected_fingerprint, delta, units):
        b, entity, before = self._editable(drawing_id, generation, handle, expected_fingerprint, units)
        origin, target = self._point([0, 0, 0]), self._point(delta)
        self.stage = "move_entity"
        self.known_handles.append(str(entity.Handle))
        entity.Move(origin, target)
        return {"before": before, "entity": self._entity(b, handle)[1], "saved": False}

    def copy_entity(self, drawing_id, generation, handle, expected_fingerprint, delta, units):
        b, entity, before = self._editable(drawing_id, generation, handle, expected_fingerprint, units)
        origin, target = self._point([0, 0, 0]), self._point(delta)
        self.stage = "copy_entity"
        copied = entity.Copy()
        self.known_handles.append(str(copied.Handle))
        copied.Move(origin, target)
        if str(copied.Handle).casefold() == handle.casefold():
            raise CadError("READBACK_FAILED", "Copy returned the original handle.")
        return {"source_handle": handle, "entity": self._entity(b, str(copied.Handle))[1], "saved": False}

    def modify_entity(self, drawing_id, generation, handle, expected_fingerprint, units, end, radius, text):
        b, entity, before = self._editable(drawing_id, generation, handle, expected_fingerprint, units)
        if end is not None and before["type"] == "AcDbLine":
            if close_enough(before["StartPoint"], end):
                raise CadError("INVALID_GEOMETRY", "Line endpoints must differ.")
            attr, value = "EndPoint", self._point(end)
        elif radius is not None and before["type"] == "AcDbCircle":
            attr, value = "Radius", radius
        elif text is not None and before["type"] == "AcDbText":
            if any(c in text for c in ("\r", "\n", "\x00")) or "%%" in text:
                raise CadError("TEXT_FORMAT", "Only plain single-line text is supported.")
            attr, value = "TextString", text
        else:
            raise CadError("PATCH_TYPE", "end applies to Line, radius to Circle, text to Text.")
        self.stage = "modify_entity"
        self.known_handles.append(str(entity.Handle))
        setattr(entity, attr, value)
        result = self._entity(b, handle)[1]
        wanted = end if end is not None else radius if radius is not None else text
        if (result[attr] != wanted if attr == "TextString" else not close_enough(result[attr], wanted)):
            raise CadError("READBACK_FAILED", "Modified property readback mismatch.")
        return {"before": before, "entity": result, "saved": False}

    def delete_entity(self, drawing_id, generation, handle, expected_fingerprint):
        b, entity, before = self._editable(drawing_id, generation, handle, expected_fingerprint)
        self.stage = "delete_entity"
        self.known_handles.append(str(entity.Handle))
        count = int(b.doc.ModelSpace.Count)
        entity.Delete()
        if int(b.doc.ModelSpace.Count) != count - 1:
            raise CadError("READBACK_FAILED", "Model-space entity count did not decrease by one.")
        try:
            deleted = b.doc.HandleToObject(handle)
            still_exists = str(deleted.Handle).casefold() == handle.casefold()
        except Exception:
            still_exists = False
        if still_exists:
            raise CadError("READBACK_FAILED", "Deleted handle can still be resolved; inspect the drawing.")
        return {"deleted_handle": handle, "before": before, "saved": False}

    def save_drawing(self, drawing_id, generation, filename):
        b = self._bound(drawing_id, generation, True)
        stem = filename.split(".")[0].upper()
        if filename.strip() != filename or stem in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
            raise CadError("INVALID_FILENAME", "Choose a valid, non-reserved Windows DWG file name.")
        folder = self._folder("output") / uuid.uuid4().hex
        folder.mkdir(exist_ok=False)
        target = folder / filename
        if target.exists():
            raise CadError("TARGET_EXISTS", "Save target must not exist.")
        self.recovery["target"] = str(target)
        self.stage = "save_as"
        b.doc.SaveAs(str(target), 64)
        # Invalidate the old generation immediately, even if subsequent disk checks fail.
        b.generation += 1
        b.name, b.path = str(b.doc.Name), str(b.doc.FullName)
        b.backup_needed = True
        self.recovery.update(drawing_id=drawing_id, generation=b.generation)
        if Path(b.path).resolve() != target.resolve() or not target.is_file() or target.stat().st_size <= 6:
            raise CadError("SAVE_FAILED", "SaveAs did not produce the expected file.")
        with target.open("rb") as stream:
            if stream.read(6) != b"AC1032":
                raise CadError("SAVE_FAILED", "Saved file does not have the expected DWG 2018/2024 header.")
        return {**self._info(drawing_id), "saved": True, "output_path": str(target),
                "size_bytes": target.stat().st_size, "sha256": file_digest(target),
                "verification": "Path, nonempty file and AC1032 header checked. Reopening is a separate test."}
