"""Geometry value objects.

Sizes, offsets, rectangles, alignment, and insets describe layout geometry.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from .._internal import finite, non_negative
from ._enums import Direction


@dataclass(frozen=True, slots=True)
class Size:
    """A finite, non-negative width and height in logical pixels."""

    width: float = 0.0
    height: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "width", non_negative(self.width, "width"))
        object.__setattr__(self, "height", non_negative(self.height, "height"))


@dataclass(frozen=True, slots=True)
class Offset:
    """A finite two-dimensional offset in logical pixels."""

    x: float = 0.0
    y: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "x", finite(self.x, "x"))
        object.__setattr__(self, "y", finite(self.y, "y"))

    def __add__(self, other: Offset) -> Offset:
        if not isinstance(other, Offset):
            return NotImplemented
        return Offset(self.x + other.x, self.y + other.y)


@dataclass(frozen=True, slots=True)
class Rect:
    """A finite origin and non-negative width and height."""

    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "x", finite(self.x, "x"))
        object.__setattr__(self, "y", finite(self.y, "y"))
        object.__setattr__(self, "width", non_negative(self.width, "width"))
        object.__setattr__(self, "height", non_negative(self.height, "height"))

    @property
    def size(self) -> Size:
        return Size(self.width, self.height)

    @property
    def offset(self) -> Offset:
        return Offset(self.x, self.y)


@dataclass(frozen=True, slots=True)
class Alignment:
    """Child alignment from -1 to 1 on each axis.

    -1 is start, 0 is center, and 1 is end.
    """

    x: float = 0.0
    y: float = 0.0

    top_left: ClassVar[Alignment]
    top_center: ClassVar[Alignment]
    top_right: ClassVar[Alignment]
    center_left: ClassVar[Alignment]
    center: ClassVar[Alignment]
    center_right: ClassVar[Alignment]
    bottom_left: ClassVar[Alignment]
    bottom_center: ClassVar[Alignment]
    bottom_right: ClassVar[Alignment]

    def __post_init__(self) -> None:
        x = finite(self.x, "x")
        y = finite(self.y, "y")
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


def _validate_inset_fields(
    insets: EdgeInsets | EdgeInsetsDirectional, names: tuple[str, ...]
) -> None:
    for name in names:
        object.__setattr__(insets, name, non_negative(getattr(insets, name), name))


@dataclass(frozen=True, slots=True)
class EdgeInsets:
    """Non-negative physical insets on each edge."""

    left: float = 0.0
    top: float = 0.0
    right: float = 0.0
    bottom: float = 0.0

    def __post_init__(self) -> None:
        _validate_inset_fields(self, ("left", "top", "right", "bottom"))

    @property
    def horizontal(self) -> float:
        return self.left + self.right

    @property
    def vertical(self) -> float:
        return self.top + self.bottom


@dataclass(frozen=True, slots=True)
class EdgeInsetsDirectional:
    """Non-negative logical insets resolved against the inherited direction."""

    start: float = 0.0
    end: float = 0.0
    top: float = 0.0
    bottom: float = 0.0

    def __post_init__(self) -> None:
        _validate_inset_fields(self, ("start", "end", "top", "bottom"))

    @property
    def horizontal(self) -> float:
        return self.start + self.end

    @property
    def vertical(self) -> float:
        return self.top + self.bottom

    def resolve(self, direction: Direction) -> EdgeInsets:
        """Resolve start/end into physical left/right for ``direction``."""
        if not isinstance(direction, Direction):
            raise TypeError("direction must be a Direction")

        if direction is Direction.RTL:
            return EdgeInsets(
                left=self.end,
                top=self.top,
                right=self.start,
                bottom=self.bottom,
            )

        return EdgeInsets(
            left=self.start,
            top=self.top,
            right=self.end,
            bottom=self.bottom,
        )
