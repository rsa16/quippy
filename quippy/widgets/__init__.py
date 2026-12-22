"""Widget types and layout helpers.

The classes here describe widgets and manage their state and layout. Subclass
``Leaf`` for a widget that measures itself, ``Layout`` for a container, or
``Composite`` for a widget that builds other widgets. ``State`` keeps effects
owned by one widget node. Inside ``Composite.compose``, use ``Box`` with
``with`` to collect the widgets you yield.

Usage:
    from quippy.style import Color, SurfaceStyle
    from quippy.widgets import Box

    with Box(style=SurfaceStyle(fill=Color.hex("#fff"))):
        yield Box()
"""

from .base import Composite, Layout, Leaf, Widget
from .layout import Box, Directionality, LayoutError
from .measure import MeasureContext, MeasureResult
from .modifiers import Align, Modifier, Padding, Size
from .state import State

__all__ = [
    "Align",
    "Box",
    "Composite",
    "Directionality",
    "Layout",
    "LayoutError",
    "Leaf",
    "MeasureContext",
    "MeasureResult",
    "Modifier",
    "Padding",
    "Size",
    "State",
    "Widget",
]
