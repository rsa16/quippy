"""Colors and styles for widgets.

``Color``, ``Border``, ``Shadow``, and ``SurfaceStyle`` describe how a surface
looks. Their values cannot be changed after creation, so they can be shared
between widgets. ``Color.hex`` reads a six- or eight-digit hex color, while
``SurfaceStyle.copy`` makes a copy with selected fields changed.

Usage:
    style = SurfaceStyle(fill=Color.hex("#fff"), radius=8)
"""

from .color import Color
from .styles import Border, Shadow, Style, SurfaceStyle

__all__ = [
    "Border",
    "Color",
    "Shadow",
    "Style",
    "SurfaceStyle",
]
