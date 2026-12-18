"""The main Quippy imports.

Most application code should import its app, widget, style, geometry, and
reactive classes from this module. It brings those classes together in one
place so you do not need to know which internal file defines each one.

Usage:
    from quippy import App, Box, Color, SurfaceStyle
"""

from .app import App
from .geometry import (
    Alignment,
    BoxConstraints,
    CrossAxisAlignment,
    Direction,
    EdgeInsets,
    EdgeInsetsDirectional,
    LayoutError,
    MainAxisAlignment,
    MainAxisSize,
    Offset,
    Rect,
    Size,
)
from .paint import Fill
from .reactive import (
    Computed,
    Effect,
    Signal,
    batch,
    flush_effects,
    has_pending_effects,
    untrack,
)
from .semantics import Semantics, SemanticsNode, SemanticsRole, SemanticsTree
from .style import Border, Color, Shadow, Style, SurfaceStyle
from .widget import Box, Composite, Layout, Leaf, State, Widget

__all__ = [
    "Alignment",
    "App",
    "Border",
    "Box",
    "BoxConstraints",
    "Color",
    "Composite",
    "Computed",
    "CrossAxisAlignment",
    "Direction",
    "EdgeInsets",
    "EdgeInsetsDirectional",
    "Effect",
    "Fill",
    "Layout",
    "LayoutError",
    "Leaf",
    "MainAxisAlignment",
    "MainAxisSize",
    "Offset",
    "Rect",
    "Semantics",
    "SemanticsNode",
    "SemanticsRole",
    "SemanticsTree",
    "Shadow",
    "Signal",
    "Size",
    "State",
    "Style",
    "SurfaceStyle",
    "Widget",
    "batch",
    "flush_effects",
    "has_pending_effects",
    "untrack",
]

__version__ = "0.1.0"
