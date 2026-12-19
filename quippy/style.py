"""Colors and styles for widgets.

``Color``, ``Border``, ``Shadow``, and ``SurfaceStyle`` describe how a surface
looks. Their values cannot be changed after creation, so they can be shared
between widgets. ``Color.hex`` reads a six- or eight-digit hex color, while
``SurfaceStyle.copy`` makes a copy with selected fields changed.

Usage:
    style = SurfaceStyle(fill=Color.hex("#fff"), radius=8)
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ._validation import finite, non_negative
from .geometry import Offset


class Style:
    """Base class for immutable style values."""

    def measure_projection(self) -> object:
        """Return the style fields that affect measurement."""
        return None


@dataclass(frozen=True, slots=True)
class Color:
    """An immutable linear sRGB color with channels in the range [0, 1]."""

    r: float
    g: float
    b: float
    a: float = 1.0

    def __post_init__(self) -> None:
        for name in ("r", "g", "b", "a"):
            value = finite(getattr(self, name), name)
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"color channel {name} must be in [0, 1]")
            object.__setattr__(self, name, value)

    @classmethod
    def hex(cls, value: str) -> Color:
        """Read a hex color such as ``#RRGGBB`` or ``#RRGGBBAA``."""
        if not isinstance(value, str):
            raise TypeError("color hex value must be a string")

        match = re.fullmatch(r"#([0-9a-fA-F]{6})([0-9a-fA-F]{2})?", value)
        if match is None:
            raise ValueError("color must be #RRGGBB or #RRGGBBAA")

        rgb = match.group(1)
        alpha = match.group(2) or "FF"
        channels = [int(rgb[i : i + 2], 16) / 255.0 for i in (0, 2, 4)]
        channels.append(int(alpha, 16) / 255.0)
        return cls(*channels)


@dataclass(frozen=True, slots=True)
class Border:
    """A positive-width border stroke in a single color."""

    width: float
    color: Color

    def __post_init__(self) -> None:
        width = finite(self.width, "width")
        if width <= 0.0:
            raise ValueError("border width must be positive")
        if not isinstance(self.color, Color):
            raise TypeError("border color must be a Color")

        object.__setattr__(self, "width", width)


@dataclass(frozen=True, slots=True)
class Shadow:
    """A non-negative blur radius, offset, and color for a drop shadow."""

    offset: Offset
    blur: float
    color: Color

    def __post_init__(self) -> None:
        if not isinstance(self.offset, Offset):
            raise TypeError("shadow offset must be an Offset")
        if not isinstance(self.color, Color):
            raise TypeError("shadow color must be a Color")

        object.__setattr__(self, "blur", non_negative(self.blur, "blur"))


@dataclass(frozen=True, slots=True)
class SurfaceStyle(Style):
    """Paint settings for a container's background."""

    fill: Color | None = None
    border: Border | None = None
    radius: float = 0.0
    shadow: Shadow | None = None

    def __post_init__(self) -> None:
        if self.fill is not None and not isinstance(self.fill, Color):
            raise TypeError("fill must be a Color or None")
        if self.border is not None and not isinstance(self.border, Border):
            raise TypeError("border must be a Border or None")
        if self.shadow is not None and not isinstance(self.shadow, Shadow):
            raise TypeError("shadow must be a Shadow or None")

        radius = non_negative(self.radius, "radius")
        object.__setattr__(self, "radius", radius)

    def copy(self, **kwargs: object) -> SurfaceStyle:
        """Make a copy with the given fields changed."""
        unknown = set(kwargs) - {"fill", "border", "radius", "shadow"}
        if unknown:
            raise TypeError(f"unknown style fields: {', '.join(sorted(unknown))}")

        fill = kwargs.get("fill", self.fill)
        border = kwargs.get("border", self.border)
        radius = kwargs.get("radius", self.radius)
        shadow = kwargs.get("shadow", self.shadow)

        if fill is not None and not isinstance(fill, Color):
            raise TypeError("fill must be a Color or None")
        if border is not None and not isinstance(border, Border):
            raise TypeError("border must be a Border or None")
        if shadow is not None and not isinstance(shadow, Shadow):
            raise TypeError("shadow must be a Shadow or None")
        if isinstance(radius, bool) or not isinstance(radius, (int, float)):
            raise TypeError("radius must be a number")

        return SurfaceStyle(fill=fill, border=border, radius=radius, shadow=shadow)
