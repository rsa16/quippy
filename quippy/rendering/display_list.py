"""Paint commands sent to a renderer.

The runtime turns a widget's layout into a list of paint commands. A renderer
reads that list and draws the frame. ``Fill``, ``UniformBorder``, and
``DropShadow`` describe the surface shape primitives, which renderers and tests
can inspect directly.

Usage:
    from quippy.geometry import Rect
    from quippy.rendering import Fill
    from quippy.style import Color

    command = Fill(Rect(0, 0, 100, 50), radius=4, color=Color.hex("#FFFFFF"))
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .._internal import finite, non_negative
from ..geometry import Offset, Rect
from ..style import Color

_OPAQUE_BLACK = Color(0.0, 0.0, 0.0, 1.0)


def _validate_paint_state(
    *,
    rect: object,
    color: object,
    clip: object,
    opacity: float,
    transform: object,
) -> tuple[float, tuple[float, float, float, float]]:
    if not isinstance(rect, Rect):
        raise TypeError("command rect must be a Rect")
    if not isinstance(color, Color):
        raise TypeError("command color must be a Color")
    if clip is not None and not isinstance(clip, Rect):
        raise TypeError("command clip must be a Rect or None")

    opacity_value = finite(opacity, "opacity")
    if not 0.0 <= opacity_value <= 1.0:
        raise ValueError("command opacity must be in [0, 1]")

    if not isinstance(transform, tuple) or len(transform) != 4:
        raise TypeError("command transform must be a 4-tuple")

    scale_x = finite(transform[0], "transform scale_x")
    scale_y = finite(transform[1], "transform scale_y")
    if scale_x <= 0.0 or scale_y <= 0.0:
        raise ValueError("transform scales must be positive")

    translate_x = finite(transform[2], "transform translate_x")
    translate_y = finite(transform[3], "transform translate_y")
    return opacity_value, (scale_x, scale_y, translate_x, translate_y)


@dataclass(frozen=True, slots=True)
class Fill:
    """A filled rounded rectangle.

    ``transform`` contains ``(scale_x, scale_y, translate_x, translate_y)``.
    The renderer applies clipping and opacity.
    """

    rect: Rect
    radius: float = 0.0
    color: Color = _OPAQUE_BLACK
    clip: Rect | None = None
    opacity: float = 1.0
    transform: tuple[float, float, float, float] = (1.0, 1.0, 0.0, 0.0)

    def __post_init__(self) -> None:
        opacity, transform = _validate_paint_state(
            rect=self.rect,
            color=self.color,
            clip=self.clip,
            opacity=self.opacity,
            transform=self.transform,
        )
        radius = non_negative(self.radius, "radius")
        object.__setattr__(self, "radius", radius)
        object.__setattr__(self, "opacity", opacity)
        object.__setattr__(self, "transform", transform)


@dataclass(frozen=True, slots=True)
class UniformBorder:
    """A uniform inside border around a rounded rectangle."""

    rect: Rect
    radius: float = 0.0
    width: float = 1.0
    color: Color = _OPAQUE_BLACK
    clip: Rect | None = None
    opacity: float = 1.0
    transform: tuple[float, float, float, float] = (1.0, 1.0, 0.0, 0.0)

    def __post_init__(self) -> None:
        opacity, transform = _validate_paint_state(
            rect=self.rect,
            color=self.color,
            clip=self.clip,
            opacity=self.opacity,
            transform=self.transform,
        )
        radius = non_negative(self.radius, "radius")
        width = finite(self.width, "width")
        if width <= 0.0:
            raise ValueError("border width must be positive")
        object.__setattr__(self, "radius", radius)
        object.__setattr__(self, "width", width)
        object.__setattr__(self, "opacity", opacity)
        object.__setattr__(self, "transform", transform)


@dataclass(frozen=True, slots=True)
class DropShadow:
    """A soft drop shadow drawn behind a rounded rectangle."""

    rect: Rect
    radius: float = 0.0
    offset: Offset = field(default_factory=Offset)
    blur: float = 0.0
    color: Color = _OPAQUE_BLACK
    clip: Rect | None = None
    opacity: float = 1.0
    transform: tuple[float, float, float, float] = (1.0, 1.0, 0.0, 0.0)

    def __post_init__(self) -> None:
        opacity, transform = _validate_paint_state(
            rect=self.rect,
            color=self.color,
            clip=self.clip,
            opacity=self.opacity,
            transform=self.transform,
        )
        if not isinstance(self.offset, Offset):
            raise TypeError("shadow offset must be an Offset")
        radius = non_negative(self.radius, "radius")
        blur = non_negative(self.blur, "blur")
        object.__setattr__(self, "radius", radius)
        object.__setattr__(self, "blur", blur)
        object.__setattr__(self, "opacity", opacity)
        object.__setattr__(self, "transform", transform)
