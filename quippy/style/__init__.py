"""Colors, styles, and interaction variants for widgets.

This package exports immutable color, typography, border, shadow, surface
style, and text style values. ``SurfaceStyle.copy`` and ``TextStyle.copy``
replace selected fields on a complete style. Patches supply only the fields
that change, and ``resolve_style`` combines them with a complete style for the
active interaction state. ``UNSET`` leaves a patch field unchanged; for text
patches, ``None`` resets a field to its theme default.
"""

from .color import Color
from .styles import (
    UNSET,
    Border,
    InteractionState,
    Shadow,
    Style,
    SurfaceStyle,
    SurfaceStylePatch,
    TextStyle,
    TextStylePatch,
    Typography,
    resolve_style,
)

__all__ = [
    "UNSET",
    "Border",
    "Color",
    "InteractionState",
    "Shadow",
    "Style",
    "SurfaceStyle",
    "SurfaceStylePatch",
    "TextStyle",
    "TextStylePatch",
    "Typography",
    "resolve_style",
]
