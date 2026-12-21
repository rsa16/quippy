"""Immutable style values for widget surfaces."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from .._internal import finite, non_negative
from ..geometry import Offset
from .color import Color


class Style:
    """Base class for immutable style values."""

    def measure_projection(self) -> object:
        """Return the style fields that affect measurement."""
        return None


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

        fill = cast(Color | None, kwargs.get("fill", self.fill))
        border = cast(Border | None, kwargs.get("border", self.border))
        radius = cast(float, kwargs.get("radius", self.radius))
        shadow = cast(Shadow | None, kwargs.get("shadow", self.shadow))

        return SurfaceStyle(fill=fill, border=border, radius=radius, shadow=shadow)
