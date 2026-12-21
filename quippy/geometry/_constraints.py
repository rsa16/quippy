"""Box constraints for layout measurement."""

from __future__ import annotations

import math
from dataclasses import dataclass

from .._internal import non_negative
from ._values import Size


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
        min_width = non_negative(self.min_width, "min_width")
        min_height = non_negative(self.min_height, "min_height")
        if isinstance(self.max_width, bool) or not isinstance(self.max_width, (int, float)):
            raise TypeError("max_width must be a number")
        if isinstance(self.max_height, bool) or not isinstance(self.max_height, (int, float)):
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
        width = non_negative(width, "width")
        height = non_negative(height, "height")
        return cls(width, width, height, height)

    @classmethod
    def loose(cls, width: float, height: float) -> BoxConstraints:
        """Allow any size up to this width and height."""
        return cls(0.0, non_negative(width, "width"), 0.0, non_negative(height, "height"))

    @classmethod
    def expand(cls, width: float = math.inf, height: float = math.inf) -> BoxConstraints:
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
            width = non_negative(width, "width")
            clamped = min(max(width, self.min_width), self.max_width)
            min_width = max_width = clamped
        else:
            min_width, max_width = self.min_width, self.max_width

        if height is not None:
            height = non_negative(height, "height")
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
