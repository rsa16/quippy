"""Measure and place context passed to widgets during layout."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from ..geometry import BoxConstraints, Direction, Offset, Size


@dataclass(frozen=True, slots=True)
class MeasureResult:
    """A measured size and the closure that places the measured subtree."""

    size: Size
    place: Callable[[Offset], None]


class MeasureSession(Protocol):
    """Operations used while measuring a node."""

    @property
    def children(self) -> tuple[Any, ...]: ...

    def measure(self, child: Any, constraints: BoxConstraints) -> Size: ...

    def place(self, child: Any, offset: Offset) -> None: ...

    def intrinsic_width(self, child: Any, height: float, *, minimum: bool) -> float: ...

    def intrinsic_height(self, child: Any, width: float, *, minimum: bool) -> float: ...

    def record_shaped_paragraph(self, handle: object) -> None: ...

    def record_image(self, handle: object) -> None: ...


class MeasureContext:
    """The layout API used to measure and place each child once."""

    def __init__(
        self,
        session: MeasureSession,
        constraints: BoxConstraints,
        *,
        text_measurer: Any,
        direction: Direction,
        image_store: Any = None,
    ) -> None:
        self._session = session
        self.constraints = constraints
        self.text_measurer = text_measurer
        self.direction = direction
        self.image_store = image_store

    @property
    def children(self) -> tuple[Any, ...]:
        return self._session.children

    def measure(self, child: Any, constraints: BoxConstraints) -> Size:
        return self._session.measure(child, constraints)

    def place(self, child: Any, offset: Offset) -> None:
        self._session.place(child, offset)

    def min_intrinsic_width(self, child: Any, height: float = 0.0) -> float:
        return self._session.intrinsic_width(child, height, minimum=True)

    def max_intrinsic_width(self, child: Any, height: float = 0.0) -> float:
        return self._session.intrinsic_width(child, height, minimum=False)

    def min_intrinsic_height(self, child: Any, width: float = 0.0) -> float:
        return self._session.intrinsic_height(child, width, minimum=True)

    def max_intrinsic_height(self, child: Any, width: float = 0.0) -> float:
        return self._session.intrinsic_height(child, width, minimum=False)

    def record_shaped_paragraph(self, handle: object) -> None:
        self._session.record_shaped_paragraph(handle)

    def record_image(self, handle: object) -> None:
        self._session.record_image(handle)
