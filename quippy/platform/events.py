"""Platform window events."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class ResizeEvent:
    """A decoded window resize carrying logical and physical sizes."""

    width: float
    height: float
    physical_width: float
    physical_height: float
    scale: float = 1.0
    kind: str = "resize"

    @property
    def logical_size(self) -> tuple[float, float]:
        return (self.width, self.height)

    @property
    def physical_size(self) -> tuple[float, float]:
        return (self.physical_width, self.physical_height)


@dataclass(frozen=True, slots=True)
class ScaleEvent:
    """A decoded scale-only window change."""

    scale: float
    physical_width: float
    physical_height: float
    kind: str = "scale"

    @property
    def physical_size(self) -> tuple[float, float]:
        return (self.physical_width, self.physical_height)


@dataclass(frozen=True, slots=True)
class CloseEvent:
    """A decoded close/quit request."""

    kind: str = "close"
