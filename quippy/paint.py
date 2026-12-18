"""Paint commands sent to a renderer.

The runtime turns a widget's layout into a list of paint commands. A renderer
reads that list and draws the frame. ``Fill`` describes a filled, rounded
rectangle, which renderers and tests can inspect directly.

Usage:
    from quippy import Color, Fill, Rect

    command = Fill(Rect(0, 0, 100, 50), radius=4, color=Color.hex("#fff"))
"""

from __future__ import annotations

from dataclasses import dataclass

from .geometry import Rect, _finite, _non_negative
from .style import Color


@dataclass(frozen=True, slots=True)
class Fill:
    """A filled rounded rectangle.

    ``transform`` contains ``(scale_x, scale_y, translate_x, translate_y)``.
    The renderer applies clipping and opacity.
    """

    rect: Rect
    radius: float = 0.0
    color: Color = Color(0.0, 0.0, 0.0, 1.0)
    clip: Rect | None = None
    opacity: float = 1.0
    transform: tuple[float, float, float, float] = (1.0, 1.0, 0.0, 0.0)

    def __post_init__(self) -> None:
        if not isinstance(self.rect, Rect):
            raise TypeError("fill rect must be a Rect")
        if not isinstance(self.color, Color):
            raise TypeError("fill color must be a Color")
        if self.clip is not None and not isinstance(self.clip, Rect):
            raise TypeError("fill clip must be a Rect or None")

        radius = _non_negative(self.radius, "radius")
        opacity = _finite(self.opacity, "opacity")
        if not 0.0 <= opacity <= 1.0:
            raise ValueError("fill opacity must be in [0, 1]")
        if not isinstance(self.transform, tuple) or len(self.transform) != 4:
            raise TypeError("fill transform must be a 4-tuple")

        scale_x = _finite(self.transform[0], "transform scale_x")
        scale_y = _finite(self.transform[1], "transform scale_y")
        if scale_x <= 0.0 or scale_y <= 0.0:
            raise ValueError("transform scales must be positive")

        translate_x = _finite(self.transform[2], "transform translate_x")
        translate_y = _finite(self.transform[3], "transform translate_y")
        object.__setattr__(self, "radius", radius)
        object.__setattr__(self, "opacity", opacity)
        object.__setattr__(
            self,
            "transform",
            (scale_x, scale_y, translate_x, translate_y),
        )
