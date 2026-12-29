"""Explicit tool contracts; no arbitrary COM member, command or code execution."""
from typing import Annotated, Literal
import math

from pydantic import AfterValidator, BeforeValidator, BaseModel, ConfigDict, Field, model_validator

Number = Annotated[float, Field(strict=True, allow_inf_nan=False, ge=-1e9, le=1e9)]
Positive = Annotated[float, Field(strict=True, allow_inf_nan=False, gt=0, le=1e9)]
Point = Annotated[list[Number], Field(min_length=3, max_length=3)]
XY = Annotated[list[Number], Field(min_length=2, max_length=2)]
Name = Annotated[str, Field(min_length=1, max_length=255)]
RequestID = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")]
Units = Literal["unitless", "inch", "foot", "mm", "cm", "m"]
UNITS = {"unitless": 0, "inch": 1, "foot": 2, "mm": 4, "cm": 5, "m": 6}
WEIGHTS = {-3, -2, -1, 0, 5, 9, 13, 15, 18, 20, 25, 30, 35, 40, 50, 53, 60, 70, 80, 90, 100, 106, 120, 140, 158, 200, 211}


class Arguments(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


def symbol_name(value):
    if value.strip() != value or any(ord(c) < 32 or c in '<>/\\":;?*|=,`' for c in value):
        raise ValueError("Invalid local style name (xref-dependent names are not supported)")
    return value

DimStyleName = Annotated[Name, AfterValidator(symbol_name)]


def explicit_true(value):
    if value is not True:
        raise ValueError("Explicit boolean true confirmation is required")
    return value

Confirmation = Annotated[Literal[True], BeforeValidator(explicit_true)]


class Drawing(Arguments):
    drawing_id: Annotated[str, Field(min_length=1, max_length=64)]
    generation: Annotated[int, Field(ge=1)]


class Write(Drawing):
    request_id: RequestID


class NewDrawing(Arguments):
    request_id: RequestID
    units: Units


class OpenDrawing(Arguments):
    request_id: RequestID
    path: Annotated[str, Field(min_length=1, max_length=1024, description="Existing DWG inside the project. Relative or absolute path.")]
    mode: Literal["read_only", "working_copy"] = "read_only"


class Page(Drawing):
    offset: Annotated[int, Field(ge=0, le=10_000_000)] = 0
    limit: Annotated[int, Field(ge=1, le=200)] = 100


class Entity(Drawing):
    handle: Annotated[str, Field(pattern=r"^[0-9A-Fa-f]{1,16}$")]


class Style(Arguments):
    color_index: Annotated[int, Field(ge=1, le=255)] | None = None
    linetype: Name | None = None
    lineweight: int | None = Field(default=None, description="AutoCAD enum in hundredths of mm (25 means 0.25 mm); -1/-2/-3 are ByLayer/ByBlock/default.")

    @model_validator(mode="after")
    def weight(self):
        if self.lineweight is not None and self.lineweight not in WEIGHTS:
            raise ValueError("Unsupported AutoCAD lineweight enum")
        return self


class Layer(Write):
    name: Name
    style: Style = Field(default_factory=Style)

    @model_validator(mode="after")
    def valid_name(self):
        if self.name.strip() != self.name or any(c in self.name for c in '<>/\\":;?*|=,`'):
            raise ValueError("Invalid layer name")
        return self


class Geometry(Write):
    units: Units
    layer: Name = "0"


class Line(Geometry):
    start: Point
    end: Point

    @model_validator(mode="after")
    def distinct(self):
        if self.start == self.end:
            raise ValueError("Line endpoints must differ")
        return self


class Circle(Geometry):
    center: Point
    radius: Positive


class Arc(Circle):
    start_rad: Number
    end_rad: Number

    @model_validator(mode="after")
    def angles(self):
        if not (0 <= self.start_rad < math.tau and 0 <= self.end_rad < math.tau):
            raise ValueError("Angles must be in [0, 2*pi), in radians")
        if math.isclose(self.start_rad, self.end_rad, abs_tol=1e-10):
            raise ValueError("Arc cannot be a full circle or have zero sweep")
        return self


class Polyline(Geometry):
    vertices: Annotated[list[XY], Field(min_length=2, max_length=1000)]
    closed: bool = False

    @model_validator(mode="after")
    def distinct(self):
        if any(a == b for a, b in zip(self.vertices, self.vertices[1:])):
            raise ValueError("Consecutive vertices must differ")
        if self.closed and (len(set(map(tuple, self.vertices))) < 3 or self.vertices[0] == self.vertices[-1]):
            raise ValueError("Closed polyline needs at least 3 different vertices; do not repeat the first")
        return self


class Rectangle(Geometry):
    minimum: XY
    maximum: XY

    @model_validator(mode="after")
    def extents(self):
        if any(a >= b for a, b in zip(self.minimum, self.maximum)):
            raise ValueError("Rectangle maximum must exceed minimum in both axes")
        return self


class Text(Geometry):
    position: Point
    text: Annotated[str, Field(min_length=1, max_length=1000)]
    height: Positive


class Dimension(Geometry):
    p1: Point
    p2: Point
    text_position: Point
    style_name: DimStyleName | None = None

    @model_validator(mode="after")
    def distinct(self):
        if self.p1 == self.p2:
            raise ValueError("Dimension extension points must differ")
        return self


class BoundaryRef(Arguments):
    handle: Annotated[str, Field(pattern=r"^[0-9A-Fa-f]{1,16}$")]
    expected_fingerprint: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$", description="Read the closed circle/polyline with acad_get_entity first.")]


class Hatch(Geometry):
    boundary: BoundaryRef
    pattern: Literal["SOLID", "ANSI31", "ANSI32", "AR-CONC"] = "SOLID"
    scale: Annotated[float, Field(strict=True, allow_inf_nan=False, ge=0.0001, le=1_000_000)] = 1.0
    angle_rad: Number = Field(default=0.0, description="Rotation added to the PAT pattern's own angle, in radians [0,2*pi).")
    associative: bool = True
    color_index: Annotated[int, Field(ge=1, le=255)] | None = None

    @model_validator(mode="after")
    def hatch_settings(self):
        if not 0 <= self.angle_rad < math.tau:
            raise ValueError("Hatch angle must be in [0, 2*pi), in radians")
        if self.pattern == "SOLID" and (self.scale != 1.0 or self.angle_rad != 0.0):
            raise ValueError("SOLID uses scale=1 and angle_rad=0; these settings do not affect solid fill")
        return self


class Edit(Write):
    handle: Annotated[str, Field(pattern=r"^[0-9A-Fa-f]{1,16}$")]
    expected_fingerprint: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$", description="Fingerprint returned by acad_get_entity, used to detect intervening edits.")]


Nonnegative = Annotated[float, Field(strict=True, allow_inf_nan=False, ge=0, le=1e9)]
DimColor = Annotated[int, Field(ge=0, le=256, description="ACI 1..255, 0=ByBlock, 256=ByLayer.")]


class DimSettings(Arguments):
    text_height: Positive | None = None
    arrowhead_size: Nonnegative | None = None
    scale_factor: Positive | None = Field(default=None, description="Overall dimension scale, NOT measurement conversion. Positive non-annotative styles only.")
    primary_units_precision: Annotated[int, Field(ge=0, le=8)] | None = None
    extension_line_offset: Nonnegative | None = None
    extension_line_extend: Nonnegative | None = None
    text_gap: Nonnegative | None = None
    linear_scale_factor: Positive | None = Field(default=None, description="Measurement multiplier, NOT overall display scale.")
    dimension_line_color: DimColor | None = None
    extension_line_color: DimColor | None = None
    text_color: DimColor | None = None
    text_style: DimStyleName | None = Field(default=None, description="Existing variable-height text style; does not create fonts/styles.")

    @model_validator(mode="after")
    def no_null_patches(self):
        if any(getattr(self, f) is None for f in self.model_fields_set):
            raise ValueError("Omit unchanged settings; explicit null is not a patch")
        return self


class DimPatch(DimSettings):
    @model_validator(mode="after")
    def nonempty(self):
        if not self.model_fields_set:
            raise ValueError("Provide at least one supported setting")
        return self


class InspectDimStyle(Write):
    name: DimStyleName
    units: Units


class CreateDimStyle(InspectDimStyle):
    base_style: DimStyleName
    settings: DimSettings = Field(default_factory=DimSettings)


class ModifyDimStyle(InspectDimStyle):
    settings: DimPatch
    expected_supported_fingerprint: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$", description="From acad_inspect_dimstyle. Covers ONLY the 12 supported settings plus name/handle, not every DIM variable.")]
    confirm_shared_update: Confirmation = Field(description="Required: modifying a shared named style can change all dimensions referencing it, in all spaces.")


class SetDimStyle(Write):
    name: DimStyleName
    confirm_reset_document_overrides: Confirmation = Field(description="Switching the current style may discard current document DIM overrides; existing entities are not reassigned.")


class ApplyDimStyle(Edit):
    name: DimStyleName
    units: Units
    confirm_reset_entity_overrides: Confirmation = Field(description="StyleName reassignment can reset entity overrides. Applies to one model-space aligned dimension only.")


class Move(Edit):
    delta: Point
    units: Units


class Modify(Edit):
    units: Units
    end: Point | None = None
    radius: Positive | None = None
    text: Annotated[str, Field(min_length=1, max_length=1000)] | None = None

    @model_validator(mode="after")
    def one_patch(self):
        if sum(x is not None for x in (self.end, self.radius, self.text)) != 1:
            raise ValueError("Provide exactly one of end, radius or text")
        return self


class Save(Write):
    filename: Annotated[str, Field(pattern=r'^[^<>:"/\|?*]+[.]dwg$', max_length=120, description="A new file name only. Saved in a fresh output subdirectory; never overwrites.")]

    @model_validator(mode="after")
    def no_path(self):
        if chr(92) in self.filename or any(ord(c) < 32 for c in self.filename):
            raise ValueError("Expected a file name, not a path or control characters")
        return self
