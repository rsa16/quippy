"""Sizes, positions, and layout values.

Use ``Size``, ``Offset``, ``Rect``, ``BoxConstraints``, and the alignment values
here to describe where a widget goes and how much space it can use. The layout
code uses these values to measure and place children.

Usage:
    constraints = BoxConstraints.tight(100, 50)
    size = constraints.constrain(Size(80, 40))
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum


class LayoutError(RuntimeError):
    """Raised when a layout rule is broken."""


def _finite(value: float, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number")

    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")

    return result


def _non_negative(value: float, name: str) -> float:
    result = _finite(value, name)
    if result < 0.0:
        raise ValueError(f"{name} must be non-negative")

    return result


@dataclass(frozen=True, slots=True)
class Size:
    width: float = 0.0
    height: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "width", _non_negative(self.width, "width"))
        object.__setattr__(self, "height", _non_negative(self.height, "height"))


@dataclass(frozen=True, slots=True)
class Offset:
    x: float = 0.0
    y: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "x", _finite(self.x, "x"))
        object.__setattr__(self, "y", _finite(self.y, "y"))

    def __add__(self, other: Offset) -> Offset:
        if not isinstance(other, Offset):
            return NotImplemented
        return Offset(self.x + other.x, self.y + other.y)


@dataclass(frozen=True, slots=True)
class Rect:
    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "x", _finite(self.x, "x"))
        object.__setattr__(self, "y", _finite(self.y, "y"))
        object.__setattr__(self, "width", _non_negative(self.width, "width"))
        object.__setattr__(self, "height", _non_negative(self.height, "height"))

    @property
    def size(self) -> Size:
        return Size(self.width, self.height)

    @property
    def offset(self) -> Offset:
        return Offset(self.x, self.y)


@dataclass(frozen=True, slots=True)
class BoxConstraints:
    """The minimum and maximum width and height allowed during layout.

    Maximums can be infinite, but minimums must be finite and cannot exceed
    their maximums.
    """

    min_width: float = 0.0
    max_width: float = math.inf
    min_height: float = 0.0
    max_height: float = math.inf

    def __post_init__(self) -> None:
        min_width = _non_negative(self.min_width, "min_width")
        min_height = _non_negative(self.min_height, "min_height")
        if isinstance(self.max_width, bool) or not isinstance(
            self.max_width, (int, float)
        ):
            raise TypeError("max_width must be a number")
        if isinstance(self.max_height, bool) or not isinstance(
            self.max_height, (int, float)
        ):
            raise TypeError("max_height must be a number")

        max_width = float(self.max_width)
        max_height = float(self.max_height)
        if math.isnan(max_width) or math.isnan(max_height):
            raise ValueError("constraints must not be NaN")
        if max_width < 0.0 or max_height < 0.0:
            raise ValueError("constraint maxima must be non-negative")
        if min_width > max_width or min_height > max_height:
            raise ValueError("constraint minimum exceeds maximum")

        object.__setattr__(self, "min_width", min_width)
        object.__setattr__(self, "max_width", max_width)
        object.__setattr__(self, "min_height", min_height)
        object.__setattr__(self, "max_height", max_height)

    @classmethod
    def tight(cls, width: float, height: float) -> BoxConstraints:
        """Require exactly this width and height."""
        width = _non_negative(width, "width")
        height = _non_negative(height, "height")
        return cls(width, width, height, height)

    @classmethod
    def loose(cls, width: float, height: float) -> BoxConstraints:
        """Allow any size up to this width and height."""
        return cls(0.0, _non_negative(width, "width"), 0.0, _non_negative(height, "height"))

    @classmethod
    def expand(
        cls, width: float = math.inf, height: float = math.inf
    ) -> BoxConstraints:
        """Allow any size, or limit expansion to the given width and height."""
        return cls(0.0, width, 0.0, height)

    @property
    def has_tight_width(self) -> bool:
        return self.min_width == self.max_width

    @property
    def has_tight_height(self) -> bool:
        return self.min_height == self.max_height

    def constrain(self, size: Size) -> Size:
        if not isinstance(size, Size):
            raise TypeError("size must be a Size")

        width = min(max(size.width, self.min_width), self.max_width)
        height = min(max(size.height, self.min_height), self.max_height)
        return Size(width, height)

    def tighten(self, width: float | None = None, height: float | None = None) -> BoxConstraints:
        if width is not None:
            width = _non_negative(width, "width")
            clamped = min(max(width, self.min_width), self.max_width)
            min_width = max_width = clamped
        else:
            min_width, max_width = self.min_width, self.max_width

        if height is not None:
            height = _non_negative(height, "height")
            clamped = min(max(height, self.min_height), self.max_height)
            min_height = max_height = clamped
        else:
            min_height, max_height = self.min_height, self.max_height

        return BoxConstraints(min_width, max_width, min_height, max_height)

    def enforce(self, other: BoxConstraints) -> BoxConstraints:
        """Clamp these limits to the bounds in ``other``."""
        if not isinstance(other, BoxConstraints):
            raise TypeError("other must be BoxConstraints")

        min_width = min(max(self.min_width, other.min_width), other.max_width)
        max_width = min(max(self.max_width, other.min_width), other.max_width)
        min_height = min(max(self.min_height, other.min_height), other.max_height)
        max_height = min(max(self.max_height, other.min_height), other.max_height)
        if min_width > max_width:
            min_width = max_width
        if min_height > max_height:
            min_height = max_height

        return BoxConstraints(min_width, max_width, min_height, max_height)


@dataclass(frozen=True, slots=True)
class Alignment:
    """Child alignment from -1 to 1 on each axis.

    -1 is start, 0 is center, and 1 is end.
    """

    x: float = 0.0
    y: float = 0.0

    def __post_init__(self) -> None:
        x = _finite(self.x, "x")
        y = _finite(self.y, "y")
        if not (-1.0 <= x <= 1.0 and -1.0 <= y <= 1.0):
            raise ValueError("alignment components must be in [-1, 1]")

        object.__setattr__(self, "x", x)
        object.__setattr__(self, "y", y)


Alignment.top_left = Alignment(-1.0, -1.0)
Alignment.top_center = Alignment(0.0, -1.0)
Alignment.top_right = Alignment(1.0, -1.0)
Alignment.center_left = Alignment(-1.0, 0.0)
Alignment.center = Alignment(0.0, 0.0)
Alignment.center_right = Alignment(1.0, 0.0)
Alignment.bottom_left = Alignment(-1.0, 1.0)
Alignment.bottom_center = Alignment(0.0, 1.0)
Alignment.bottom_right = Alignment(1.0, 1.0)


@dataclass(frozen=True, slots=True)
class EdgeInsets:
    left: float = 0.0
    top: float = 0.0
    right: float = 0.0
    bottom: float = 0.0

    def __post_init__(self) -> None:
        for name in ("left", "top", "right", "bottom"):
            object.__setattr__(self, name, _non_negative(getattr(self, name), name))


@dataclass(frozen=True, slots=True)
class EdgeInsetsDirectional:
    start: float = 0.0
    end: float = 0.0
    top: float = 0.0
    bottom: float = 0.0

    def __post_init__(self) -> None:
        for name in ("start", "end", "top", "bottom"):
            object.__setattr__(self, name, _non_negative(getattr(self, name), name))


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
