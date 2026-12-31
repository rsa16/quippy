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
from .image import Image, ImageFit
from .layout import Box, Column, CustomLayout, Directionality, LayoutError, Row
from .measure import MeasureContext, MeasureResult
from .modifiers import (
    Align,
    Clip,
    Modifier,
    Opacity,
    Padding,
    Positioned,
    RepaintBoundary,
    Size,
    Transform,
    Weight,
)
from .state import State
from .text import (
    DEFAULT_FONT_FAMILY,
    FontConfig,
    NativeTextMeasurer,
    ParagraphOptions,
    ShapedParagraph,
    Text,
    TextAlign,
    TextMeasurer,
    TextOverflow,
)
from .theme import Theme

__all__ = [
    "DEFAULT_FONT_FAMILY",
    "Align",
    "Box",
    "Clip",
    "Column",
    "Composite",
    "CustomLayout",
    "Directionality",
    "FontConfig",
    "Image",
    "ImageFit",
    "Layout",
    "LayoutError",
    "Leaf",
    "MeasureContext",
    "MeasureResult",
    "Modifier",
    "NativeTextMeasurer",
    "Opacity",
    "Padding",
    "ParagraphOptions",
    "Positioned",
    "RepaintBoundary",
    "Row",
    "ShapedParagraph",
    "Size",
    "State",
    "Text",
    "TextAlign",
    "TextMeasurer",
    "TextOverflow",
    "Theme",
    "Transform",
    "Weight",
    "Widget",
]
