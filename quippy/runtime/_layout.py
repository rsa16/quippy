"""Layout pass for retained nodes.

This module walks retained nodes, measures and places their children, checks
that layout completed, and finds intrinsic sizes. It also writes the size and
position of each node during a layout pass. These names are available inside
the package but are not exported from ``quippy``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, Protocol, cast

from ..geometry import BoxConstraints, Direction, Offset, Size
from ..widgets import Composite, Layout, LayoutError, Leaf, MeasureContext, Widget


class LayoutNode(Protocol):
    """The retained-node surface read and updated by a layout pass."""

    widget: Widget

    @property
    def children(self) -> Sequence[LayoutNode]: ...

    constraints: BoxConstraints
    size: Size
    offset: Offset


class LayoutPass:
    """Run one measure-and-place pass over a retained node tree."""

    def __init__(
        self,
        *,
        text_measurer: Any,
        direction: Direction,
        record_measure: Callable[[], None],
    ) -> None:
        self._text_measurer = text_measurer
        self._direction = direction
        self._record_measure = record_measure

    def layout(self, root: LayoutNode, constraints: BoxConstraints) -> Size:
        """Lay out ``root`` under ``constraints`` and return its size."""
        root.offset = Offset()

        return self.measure_node(root, constraints)

    def measure_node(self, node: LayoutNode, constraints: BoxConstraints) -> Size:
        """Measure one retained node and return its size."""
        node.constraints = constraints

        if isinstance(node.widget, Composite):
            if not node.children:
                raise LayoutError("Composite node has no composed child")

            child = node.children[0]
            child.offset = Offset()
            size = self.measure_node(child, constraints)
            node.size = size

            return size

        self._record_measure()
        session = _MeasureSession(self, node)
        ctx = MeasureContext(
            session,
            constraints,
            text_measurer=self._text_measurer,
            direction=self._direction,
        )

        if isinstance(node.widget, Layout):
            size = node.widget.measure_policy(ctx)

            if not isinstance(size, Size):
                raise LayoutError("Layout.measure_policy must return a Size")

            for child in node.children:
                key = id(child)

                if key not in session.measured:
                    raise LayoutError("Layout left a child unmeasured")

                if key not in session.placed:
                    raise LayoutError("Layout left a child unplaced")

        else:
            assert isinstance(node.widget, Leaf)
            size = node.widget.measure(ctx)

            if not isinstance(size, Size):
                raise LayoutError("Leaf.measure must return a Size")

        node.size = size

        return size

    def intrinsic_width(self, node: LayoutNode, height: float, *, minimum: bool) -> float:
        """Return the node's intrinsic width from its last measured size."""
        return node.size.width

    def intrinsic_height(self, node: LayoutNode, width: float, *, minimum: bool) -> float:
        """Return the node's intrinsic height from its last measured size."""
        return node.size.height


class _MeasureSession:
    """Track one layout node's child measures, placements, and intrinsic queries."""

    def __init__(self, layout_pass: LayoutPass, node: LayoutNode) -> None:
        self._layout_pass = layout_pass
        self._node = node
        self._child_ids = {id(child) for child in node.children}
        self.measured: set[int] = set()
        self.placed: set[int] = set()

    @property
    def children(self) -> tuple[Any, ...]:
        return tuple(self._node.children)

    def measure(self, child: Any, constraints: BoxConstraints) -> Size:
        key = id(child)

        if key not in self._child_ids:
            raise LayoutError("measure called for a non-child node")

        if key in self.measured:
            raise LayoutError("child measured more than once in one layout pass")

        self.measured.add(key)

        return self._layout_pass.measure_node(cast(LayoutNode, child), constraints)

    def place(self, child: Any, offset: Offset) -> None:
        key = id(child)

        if key not in self._child_ids:
            raise LayoutError("place called for a non-child node")

        if key not in self.measured:
            raise LayoutError("place called before measure")

        if key in self.placed:
            raise LayoutError("child placed more than once in one layout pass")

        self.placed.add(key)
        cast(LayoutNode, child).offset = offset

    def intrinsic_width(self, child: Any, height: float = 0.0, *, minimum: bool) -> float:
        return self._layout_pass.intrinsic_width(cast(LayoutNode, child), height, minimum=minimum)

    def intrinsic_height(self, child: Any, width: float = 0.0, *, minimum: bool) -> float:
        return self._layout_pass.intrinsic_height(cast(LayoutNode, child), width, minimum=minimum)
