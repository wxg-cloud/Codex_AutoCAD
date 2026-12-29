"""Closed, verified AutoCAD 2024 aligned-dimension property whitelist.

Never accept a caller-supplied COM property or system-variable name.
Named styles are read via a temporary ActiveX dimension, not document DIM overrides.
"""

# public key -> (IAcadDimAligned property, document override variable)
DIM_FIELDS = {
    "text_height": ("TextHeight", "DIMTXT"),
    "arrowhead_size": ("ArrowheadSize", "DIMASZ"),
    "scale_factor": ("ScaleFactor", "DIMSCALE"),
    "primary_units_precision": ("PrimaryUnitsPrecision", "DIMDEC"),
    "extension_line_offset": ("ExtensionLineOffset", "DIMEXO"),
    "extension_line_extend": ("ExtensionLineExtend", "DIMEXE"),
    "text_gap": ("TextGap", "DIMGAP"),
    "linear_scale_factor": ("LinearScaleFactor", "DIMLFAC"),
    "dimension_line_color": ("DimensionLineColor", "DIMCLRD"),
    "extension_line_color": ("ExtensionLineColor", "DIMCLRE"),
    "text_color": ("TextColor", "DIMCLRT"),
    "text_style": ("TextStyle", "DIMTXSTY"),
}


def effective_settings(entity):
    return {key: getattr(entity, attr) for key, (attr, _) in DIM_FIELDS.items()}
