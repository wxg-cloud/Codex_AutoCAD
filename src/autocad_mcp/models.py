"""Explicit tool contracts; no arbitrary COM member, command or code execution."""
from typing import Annotated, Literal
import math

from pydantic import BaseModel, ConfigDict, Field, model_validator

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
