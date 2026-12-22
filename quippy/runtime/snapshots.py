"""Read-only runtime snapshots and mutable counters."""

from __future__ import annotations

from dataclasses import dataclass

from ..geometry import Offset, Rect, Size
from ..widgets import Widget


@dataclass(frozen=True, slots=True)
class NodeSnapshot:
    """A read-only snapshot of a mounted widget tree."""

    kind: str
    widget: Widget
    size: Size
    offset: Offset
    children: tuple[NodeSnapshot, ...] = ()

    @property
    def rect(self) -> Rect:
        return Rect(self.offset.x, self.offset.y, self.size.width, self.size.height)


@dataclass(slots=True)
class MutableCounters:
    """Mutable counters for builds, layout, paint, frames, and turns."""

    turns: int = 0
    frames: int = 0
    presents: int = 0
    layout_passes: int = 0
    paint_passes: int = 0
    builds: int = 0
    rebuilds: int = 0
    measure_calls: int = 0
    paint_nodes: int = 0
    repaint_boundary_rebuilds: int = 0
    repaint_boundary_reuses: int = 0
