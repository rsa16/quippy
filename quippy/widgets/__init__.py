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
from .layout import Box, Column, CustomLayout, Directionality, LayoutError, Row
from .measure import MeasureContext, MeasureResult
from .modifiers import Align, Modifier, Padding, Positioned, Size, Weight
from .state import State
from .theme import Theme

__all__ = [
    "Align",
    "Box",
    "Column",
    "Composite",
    "CustomLayout",
    "Directionality",
    "Layout",
    "LayoutError",
    "Leaf",
    "MeasureContext",
    "MeasureResult",
    "Modifier",
    "Padding",
    "Positioned",
    "Row",
    "Size",
    "State",
    "Theme",
    "Weight",
    "Widget",
]
