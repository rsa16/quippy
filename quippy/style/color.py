"""Color value for styles and display lists."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .._internal import finite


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
