"""Lay out retained nodes.

The layout pass measures and places children, caches measure results, and
checks the measure protocol. It computes intrinsic sizes and relayout
boundaries, then records each node's size and position. These names are
internal to the package and aren't exported from ``quippy``.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Any, Protocol, cast

from ..geometry import BoxConstraints, Direction, Offset, Size
from ..widgets import (
    Box,
    Column,
    Composite,
    Directionality,
    Layout,
    LayoutError,
    Leaf,
    MeasureContext,
    MeasureResult,
    Modifier,
    Positioned,
    Row,
    Weight,
    Widget,
)

WIDTH_AXIS = 1
HEIGHT_AXIS = 2
BOTH_AXES = WIDTH_AXIS | HEIGHT_AXIS

_MIN_WIDTH_INDEX = 0
_MAX_WIDTH_INDEX = 1
_MIN_HEIGHT_INDEX = 2
_MAX_HEIGHT_INDEX = 3

_INTRINSIC_NAMES = (
    "min_intrinsic_width",
    "max_intrinsic_width",
    "min_intrinsic_height",
    "max_intrinsic_height",
)


class LayoutNode(Protocol):
    """The retained-node surface read and updated by a layout pass."""

    widget: Widget

    @property
    def parent(self) -> LayoutNode | None: ...

    @property
    def children(self) -> Sequence[LayoutNode]: ...

    constraints: BoxConstraints
    content_size: Size
    direction: Direction
    dirty_axes: int
    intrinsics: tuple[float, float, float, float]
    measure_result: MeasureResult | None
    shaped_paragraph: object | None
    image: object | None
    size: Size
    offset: Offset


def typed_modifiers(widget: Widget) -> tuple[Modifier, ...]:
    """Return the widget's modifiers that participate in measure/paint chains."""
    return tuple(modifier for modifier in widget.modifiers if isinstance(modifier, Modifier))


def _intrinsic_index(*, width: bool, minimum: bool) -> int:
    if width:
        return _MIN_WIDTH_INDEX if minimum else _MAX_WIDTH_INDEX
    return _MIN_HEIGHT_INDEX if minimum else _MAX_HEIGHT_INDEX


def _query_child_intrinsic(
    layout_pass: LayoutPass,
    child: Any,
    *,
    width: bool,
    minimum: bool,
    argument: float,
    direction: Direction,
) -> float:
    index = _intrinsic_index(width=width, minimum=minimum)
    return layout_pass._intrinsic(cast(LayoutNode, child), index, argument, direction)


def _intrinsic_constraints(is_width: bool, value: float) -> BoxConstraints:
    if is_width:
        return (
            BoxConstraints(0.0, math.inf, value, value)
            if math.isfinite(value)
            else BoxConstraints()
        )
    return BoxConstraints(value, value, 0.0, math.inf) if math.isfinite(value) else BoxConstraints()


def _wrap_intrinsic_hook(
    hook: Any,
    next_fn: Callable[[float], float],
    ctx: MeasureContext,
) -> Callable[[float], float]:
    def wrapped(inner_argument: float) -> float:
        return float(hook(next_fn, inner_argument, ctx))

    return wrapped


def mark_layout_dirty(node: LayoutNode, axes: int = BOTH_AXES) -> None:
    """Mark ``node`` dirty on ``axes`` and propagate per-axis to relayout boundaries."""
    current: LayoutNode | None = node
    remaining = axes

    while current is not None and remaining:
        current.dirty_axes |= remaining
        parent = current.parent

        if parent is None:
            return

        if current.constraints.has_tight_width:
            remaining &= ~WIDTH_AXIS

        if current.constraints.has_tight_height:
            remaining &= ~HEIGHT_AXIS

        current = parent


class LayoutPass:
    """Run one measure-and-place pass over a retained node tree."""

    def __init__(
        self,
        *,
        text_measurer: Any,
        direction: Direction,
        record_measure: Callable[[], None],
        image_store: Any,
    ) -> None:
        self._text_measurer = text_measurer
        self._direction = direction
        self._record_measure = record_measure
        self._image_store = image_store

    def layout(self, root: LayoutNode, constraints: BoxConstraints) -> Size:
        """Lay out dirty nodes and return the root size."""
        root.offset = Offset()
        candidates = self._dirty_candidates(root)
        root_result = root.measure_result
        root_needs_measure = (
            root.dirty_axes != 0 or root_result is None or root.constraints != constraints
        )

        if root_needs_measure:
            direction = self._effective_direction(root, self._direction)
            result = self._measure_node(root, constraints, direction)
            result.place(Offset())

        for candidate in candidates:
            if candidate is root or candidate.dirty_axes == 0:
                continue

            parent = candidate.parent
            inherited = parent.direction if parent is not None else self._direction
            direction = self._effective_direction(candidate, inherited)
            result = self._measure_node(candidate, candidate.constraints, direction)
            result.place(candidate.offset)

        return root.size

    def _dirty_candidates(self, root: LayoutNode) -> list[LayoutNode]:
        candidates: list[LayoutNode] = []

        def walk(node: LayoutNode) -> None:
            parent = node.parent

            if node.dirty_axes and (parent is None or parent.dirty_axes == 0):
                candidates.append(node)

            for child in node.children:
                walk(child)

        walk(root)
        return candidates

    def _effective_direction(self, node: LayoutNode, inherited: Direction) -> Direction:
        widget = node.widget

        if isinstance(widget, Directionality):
            return widget.direction

        return inherited

    def _request_measure(
        self,
        node: LayoutNode,
        constraints: BoxConstraints,
        inherited_direction: Direction,
    ) -> MeasureResult:
        direction = self._effective_direction(node, inherited_direction)
        cached = node.measure_result

        if (
            node.dirty_axes == 0
            and cached is not None
            and node.constraints == constraints
            and node.direction is direction
        ):
            return cached

        return self._measure_node(node, constraints, direction)

    def _validate_modifier_placement(self, node: LayoutNode) -> None:
        if any(isinstance(modifier, Weight) for modifier in node.widget.modifiers):
            parent = node.parent
            if parent is None or not isinstance(parent.widget, (Row, Column)):
                raise LayoutError("Weight is only valid as a direct child of Row or Column")

        positioned = [
            modifier for modifier in node.widget.modifiers if isinstance(modifier, Positioned)
        ]
        if len(positioned) > 1:
            raise LayoutError("child may have at most one Positioned modifier")
        if positioned:
            parent = node.parent
            if parent is None or not isinstance(parent.widget, Box):
                raise LayoutError("Positioned is only valid as a direct child of Box")

    def _measure_node(
        self,
        node: LayoutNode,
        constraints: BoxConstraints,
        direction: Direction,
    ) -> MeasureResult:
        self._validate_modifier_placement(node)

        if not isinstance(node.widget, Composite):
            self._record_measure()

        node.constraints = constraints
        node.direction = direction
        session = _MeasureSession(self, node)
        own_sizes: list[Size] = []

        def own_measure(inner_constraints: BoxConstraints) -> MeasureResult:
            ctx = MeasureContext(
                session,
                inner_constraints,
                text_measurer=self._text_measurer,
                direction=direction,
                image_store=self._image_store,
            )
            widget = node.widget

            if isinstance(widget, Composite):
                if not node.children:
                    raise LayoutError("Composite node has no composed child")

                child = node.children[0]
                size = session.measure(child, inner_constraints)
                session.place(child, Offset())

            elif isinstance(widget, Layout):
                size = widget.measure_policy(ctx)

                if not isinstance(size, Size):
                    raise LayoutError("Layout.measure_policy must return a Size")

                for child in node.children:
                    key = id(child)

                    if key not in session.measured:
                        raise LayoutError("Layout left a child unmeasured")

                    if key not in session.placed:
                        raise LayoutError("Layout left a child unplaced")

            else:
                assert isinstance(widget, Leaf)
                size = widget.measure(ctx)

                if not isinstance(size, Size):
                    raise LayoutError("Leaf.measure must return a Size")

            own_sizes.append(size)
            placements = dict(session.placements)
            child_nodes = dict(session.child_nodes)

            def place(offset: Offset) -> None:
                for key, local in placements.items():
                    absolute = Offset(offset.x + local.x, offset.y + local.y)
                    child = child_nodes[key]
                    child.offset = absolute
                    current = child.measure_result

                    if current is not None:
                        current.place(absolute)

            return MeasureResult(size, place)

        modifiers = typed_modifiers(node.widget)

        def run_chain(index: int, current_constraints: BoxConstraints) -> MeasureResult:
            if index >= len(modifiers):
                return own_measure(current_constraints)

            modifier = modifiers[index]
            ctx = MeasureContext(
                session,
                current_constraints,
                text_measurer=self._text_measurer,
                direction=direction,
                image_store=self._image_store,
            )
            called = False

            def next_measure(next_constraints: BoxConstraints) -> MeasureResult:
                nonlocal called

                if called:
                    raise LayoutError("next_measure called more than once")

                called = True

                if not isinstance(next_constraints, BoxConstraints):
                    raise LayoutError("next_measure requires BoxConstraints")

                return run_chain(index + 1, next_constraints)

            result = modifier.measure(next_measure, current_constraints, ctx)

            if not isinstance(result, MeasureResult):
                raise LayoutError("Modifier.measure must return a MeasureResult")

            return result

        result = run_chain(0, constraints)
        node.size = result.size
        node.content_size = own_sizes[0] if own_sizes else result.size
        node.measure_result = result

        if not isinstance(node.widget, Leaf):
            node.intrinsics = self._record_intrinsics(node)

        node.dirty_axes = 0
        return result

    def _record_intrinsics(self, node: LayoutNode) -> tuple[float, float, float, float]:
        size = node.content_size
        direction = node.direction
        return (
            self._compute_node_intrinsic(node, _MIN_WIDTH_INDEX, size.height, direction=direction),
            self._compute_node_intrinsic(node, _MAX_WIDTH_INDEX, size.height, direction=direction),
            self._compute_node_intrinsic(node, _MIN_HEIGHT_INDEX, size.width, direction=direction),
            self._compute_node_intrinsic(node, _MAX_HEIGHT_INDEX, size.width, direction=direction),
        )

    def _intrinsic(
        self,
        node: LayoutNode,
        index: int,
        argument: float,
        inherited_direction: Direction,
    ) -> float:
        direction = self._effective_direction(node, inherited_direction)

        if isinstance(node.widget, Leaf):
            return self._compute_node_intrinsic(node, index, argument, direction=direction)

        return node.intrinsics[index]

    def _compute_node_intrinsic(
        self,
        node: LayoutNode,
        index: int,
        argument: float,
        *,
        direction: Direction,
    ) -> float:
        name = _INTRINSIC_NAMES[index]
        widget = node.widget
        is_width = index in (_MIN_WIDTH_INDEX, _MAX_WIDTH_INDEX)
        ctx = MeasureContext(
            _IntrinsicSession(self, node, direction),
            _intrinsic_constraints(is_width, argument),
            text_measurer=self._text_measurer,
            direction=direction,
            image_store=self._image_store,
        )

        def base_fn(arg: float) -> float:
            return self._base_intrinsic(
                node,
                name,
                arg,
                ctx=ctx,
                is_width=is_width,
                direction=direction,
            )

        fn: Callable[[float], float] = base_fn
        for modifier in reversed(typed_modifiers(widget)):
            fn = _wrap_intrinsic_hook(getattr(modifier, name), fn, ctx)

        return float(fn(argument))

    def _base_intrinsic(
        self,
        node: LayoutNode,
        name: str,
        argument: float,
        *,
        ctx: MeasureContext,
        is_width: bool,
        direction: Direction,
    ) -> float:
        widget = node.widget
        method = getattr(type(widget), name, None)
        base_method = getattr(Widget, name)

        if method is not None and method is not base_method:
            return float(method(widget, argument, ctx))

        if isinstance(widget, Leaf):
            leaf_ctx = MeasureContext(
                _IntrinsicSession(self, node, direction),
                _intrinsic_constraints(is_width, argument),
                text_measurer=self._text_measurer,
                direction=direction,
                image_store=self._image_store,
            )
            measured = widget.measure(leaf_ctx)

            if not isinstance(measured, Size):
                raise LayoutError("Leaf.measure must return a Size")

            return measured.width if is_width else measured.height

        return node.content_size.width if is_width else node.content_size.height


class _MeasureSession:
    """Track one layout node's child measures, placements, and intrinsic queries."""

    def __init__(self, layout_pass: LayoutPass, node: LayoutNode) -> None:
        self._layout_pass = layout_pass
        self._node = node
        self.child_nodes = {id(child): child for child in node.children}
        self.measured: set[int] = set()
        self.placed: set[int] = set()
        self.placements: dict[int, Offset] = {}

    @property
    def children(self) -> tuple[Any, ...]:
        return tuple(self._node.children)

    def measure(self, child: Any, constraints: BoxConstraints) -> Size:
        key = id(child)

        if key not in self.child_nodes:
            raise LayoutError("measure called for a non-child node")

        if key in self.measured:
            raise LayoutError("child measured more than once in one layout pass")

        self.measured.add(key)
        result = self._layout_pass._request_measure(
            cast(LayoutNode, child),
            constraints,
            self._node.direction,
        )
        return result.size

    def place(self, child: Any, offset: Offset) -> None:
        key = id(child)

        if key not in self.child_nodes:
            raise LayoutError("place called for a non-child node")

        if key not in self.measured:
            raise LayoutError("place called before measure")

        if key in self.placed:
            raise LayoutError("child placed more than once in one layout pass")

        self.placed.add(key)
        self.placements[key] = offset

    def intrinsic_width(self, child: Any, height: float = 0.0, *, minimum: bool) -> float:
        return _query_child_intrinsic(
            self._layout_pass,
            child,
            width=True,
            minimum=minimum,
            argument=height,
            direction=self._node.direction,
        )

    def intrinsic_height(self, child: Any, width: float = 0.0, *, minimum: bool) -> float:
        return _query_child_intrinsic(
            self._layout_pass,
            child,
            width=False,
            minimum=minimum,
            argument=width,
            direction=self._node.direction,
        )

    def record_shaped_paragraph(self, handle: object) -> None:
        self._node.shaped_paragraph = handle

    def record_image(self, handle: object) -> None:
        self._node.image = handle


class _IntrinsicSession:
    """Read-only session used while a leaf computes an intrinsic on demand."""

    def __init__(self, layout_pass: LayoutPass, node: LayoutNode, direction: Direction) -> None:
        self._layout_pass = layout_pass
        self._node = node
        self._direction = direction

    @property
    def children(self) -> tuple[Any, ...]:
        return tuple(self._node.children)

    def measure(self, child: Any, constraints: BoxConstraints) -> Size:
        raise LayoutError("measure is not available during intrinsic queries")

    def place(self, child: Any, offset: Offset) -> None:
        raise LayoutError("place is not available during intrinsic queries")

    def intrinsic_width(self, child: Any, height: float = 0.0, *, minimum: bool) -> float:
        return _query_child_intrinsic(
            self._layout_pass,
            child,
            width=True,
            minimum=minimum,
            argument=height,
            direction=self._direction,
        )

    def intrinsic_height(self, child: Any, width: float = 0.0, *, minimum: bool) -> float:
        return _query_child_intrinsic(
            self._layout_pass,
            child,
            width=False,
            minimum=minimum,
            argument=width,
            direction=self._direction,
        )

    def record_shaped_paragraph(self, handle: object) -> None:
        raise LayoutError("cannot record a shaped paragraph during intrinsic queries")

    def record_image(self, handle: object) -> None:
        raise LayoutError("cannot record an image during intrinsic queries")
