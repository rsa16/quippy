"""Geometry and layout direction enums."""

from __future__ import annotations

from enum import Enum


class Direction(Enum):
    """Which direction text and horizontal layout use."""

    LTR = "ltr"
    RTL = "rtl"


class MainAxisAlignment(Enum):
    """How children are spaced along the layout's main axis."""

    START = "start"
    CENTER = "center"
    END = "end"
    SPACE_BETWEEN = "space_between"
    SPACE_AROUND = "space_around"
    SPACE_EVENLY = "space_evenly"


class CrossAxisAlignment(Enum):
    """How children align across the layout's main axis."""

    START = "start"
    CENTER = "center"
    END = "end"
    STRETCH = "stretch"


class MainAxisSize(Enum):
    """Whether a layout takes the minimum or maximum space on its main axis."""

    MIN = "min"
    MAX = "max"
