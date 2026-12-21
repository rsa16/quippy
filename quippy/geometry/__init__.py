"""Sizes, positions, and layout values.

Use ``Size``, ``Offset``, ``Rect``, ``BoxConstraints``, and the alignment values
here to describe where a widget goes and how much space it can use. The layout
code uses these values to measure and place children.

Usage:
    constraints = BoxConstraints.tight(100, 50)
    size = constraints.constrain(Size(80, 40))
"""

from ._constraints import BoxConstraints
from ._enums import CrossAxisAlignment, Direction, MainAxisAlignment, MainAxisSize
from ._values import Alignment, EdgeInsets, EdgeInsetsDirectional, Offset, Rect, Size

__all__ = [
    "Alignment",
    "BoxConstraints",
    "CrossAxisAlignment",
    "Direction",
    "EdgeInsets",
    "EdgeInsetsDirectional",
    "MainAxisAlignment",
    "MainAxisSize",
    "Offset",
    "Rect",
    "Size",
]
