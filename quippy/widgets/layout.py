"""Box, Row, and Column layout containers, flex placement, and layout errors."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, NamedTuple, Protocol

from .._internal import non_negative
from ..geometry import (
    Alignment,
    BoxConstraints,
    CrossAxisAlignment,
    Direction,
    MainAxisAlignment,
    MainAxisSize,
    Offset,
    Size,
)
from ..rendering import DropShadow, Fill, UniformBorder
from ..semantics import Semantics
from ..style import Style, SurfaceStyle
from ._compose import emit_composition, pop_composition, push_composition
from ._paint import PaintContext
from .base import Layout, Widget
from .measure import MeasureContext
from .modifiers import Positioned, Weight


class LayoutError(RuntimeError):
    """Raised when a layout rule is broken."""


class _LayoutChild(Protocol):
    widget: Widget


class _AxisPlacement(NamedTuple):
    min_extent: float
    max_extent: float
    offset: float | None
    trailing: float


def _enter_composition[T](container: T) -> T:
    push_composition(container)
    return container


def _exit_composition(exc_type: Any, exc: Any, tb: Any) -> None:
    container = pop_composition()
    if exc_type is None:
        emit_composition(container)


def _single_modifier[T](child: _LayoutChild, modifier_type: type[T], message: str) -> T | None:
    matches = [
        modifier for modifier in child.widget.modifiers if isinstance(modifier, modifier_type)
    ]

    if len(matches) > 1:
        raise LayoutError(message)

    return matches[0] if matches else None


def _total_gap(gap: float, child_count: int) -> float:
    return gap * max(0, child_count - 1)


def _sum_main_intrinsic(
    ctx: MeasureContext,
    gap: float,
    query: Callable[[Any], float],
) -> float:
    return _total_gap(gap, len(ctx.children)) + sum(query(child) for child in ctx.children)


def _max_cross_intrinsic(ctx: MeasureContext, query: Callable[[Any], float]) -> float:
    return max((query(child) for child in ctx.children), default=0.0)


@dataclass(frozen=True, slots=True, init=False)
class Box(Layout):
    """A container that overlays children within a styled surface.

    Use it directly as a widget or inside ``compose`` as a context manager.
    """

    alignment: Alignment = field(init=False)

    def __init__(
        self,
        *children: Widget,
        alignment: Alignment = Alignment.top_left,
        modifiers: tuple[object, ...] = (),
        behaviors: tuple[object, ...] = (),
        style: SurfaceStyle | None = None,
        hit_slop: float = 0.0,
        semantics: Semantics | None = None,
    ) -> None:
        if not isinstance(alignment, Alignment):
            raise TypeError("alignment must be an Alignment")
        if style is not None and not isinstance(style, SurfaceStyle):
            raise TypeError("Box style must be SurfaceStyle or None")

        for child in children:
            if not isinstance(child, Widget):
                raise TypeError("Box children must be Widget instances")

        concrete_style = SurfaceStyle() if style is None else style

        object.__setattr__(self, "modifiers", modifiers)
        object.__setattr__(self, "behaviors", behaviors)
        object.__setattr__(self, "style", concrete_style)
        object.__setattr__(self, "hit_slop", hit_slop)
        object.__setattr__(self, "semantics", semantics)
        object.__setattr__(self, "children", tuple(children))
        object.__setattr__(self, "alignment", alignment)

        Widget.__post_init__(self)

    def _with_children(self, children: tuple[Widget, ...]) -> Box:
        style = self.style
        assert isinstance(style, SurfaceStyle)
        return Box(
            *children,
            alignment=self.alignment,
            modifiers=self.modifiers,
            behaviors=self.behaviors,
            style=style,
            hit_slop=self.hit_slop,
            semantics=self.semantics,
        )

    def __enter__(self) -> Box:
        return _enter_composition(self)

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        _exit_composition(exc_type, exc, tb)

    def _paint(self, ctx: PaintContext) -> None:
        style = self.style

        if not isinstance(style, SurfaceStyle):
            return

        rect = ctx.rect()
        radius = min(style.radius, min(rect.width, rect.height) / 2.0)

        if style.shadow is not None and style.shadow.color.a > 0.0:
            ctx.emit(
                DropShadow(
                    rect,
                    radius,
                    style.shadow.offset,
                    style.shadow.blur,
                    style.shadow.color,
                ),
                opacity=style.shadow.color.a,
            )

        if style.fill is not None and style.fill.a > 0.0:
            ctx.emit(Fill(rect, radius, style.fill), opacity=style.fill.a)

        if style.border is not None and style.border.color.a > 0.0:
            ctx.emit(
                UniformBorder(
                    rect,
                    radius,
                    style.border.width,
                    style.border.color,
                ),
                opacity=style.border.color.a,
            )

    def measure_policy(self, ctx: MeasureContext) -> Size:
        constraints = ctx.constraints
        non_positioned: list[tuple[Any, Size]] = []
        positioned: list[tuple[Any, Positioned]] = []
        child_constraints = BoxConstraints(
            0.0,
            constraints.max_width,
            0.0,
            constraints.max_height,
        )

        for child in ctx.children:
            marker = _positioned_modifier(child)

            if marker is None:
                non_positioned.append((child, ctx.measure(child, child_constraints)))
            else:
                positioned.append((child, marker))

        width = max((size.width for _, size in non_positioned), default=0.0)
        height = max((size.height for _, size in non_positioned), default=0.0)
        size = constraints.constrain(Size(width, height))
        x_fraction = (self.alignment.x + 1.0) / 2.0
        y_fraction = (self.alignment.y + 1.0) / 2.0

        for child, child_size in non_positioned:
            dx = (size.width - child_size.width) * x_fraction
            dy = (size.height - child_size.height) * y_fraction
            ctx.place(child, Offset(dx, dy))

        for child, marker in positioned:
            left, right = _horizontal_positioned_edges(marker, ctx.direction)
            horizontal = _positioned_axis(
                leading=left,
                trailing=right,
                explicit=marker.width,
                box_extent=size.width,
                max_extent=constraints.max_width,
            )
            vertical = _positioned_axis(
                leading=marker.top,
                trailing=marker.bottom,
                explicit=marker.height,
                box_extent=size.height,
                max_extent=constraints.max_height,
            )
            child_size = ctx.measure(
                child,
                BoxConstraints(
                    horizontal.min_extent,
                    horizontal.max_extent,
                    vertical.min_extent,
                    vertical.max_extent,
                ),
            )
            dx = (
                horizontal.offset
                if horizontal.offset is not None
                else size.width - horizontal.trailing - child_size.width
            )
            dy = (
                vertical.offset
                if vertical.offset is not None
                else size.height - vertical.trailing - child_size.height
            )
            ctx.place(child, Offset(dx, dy))

        return size


def _positioned_modifier(child: _LayoutChild) -> Positioned | None:
    return _single_modifier(child, Positioned, "child may have at most one Positioned modifier")


def _horizontal_positioned_edges(
    marker: Positioned,
    direction: Direction,
) -> tuple[float | None, float | None]:
    if direction is Direction.RTL:
        if marker.left is not None and marker.end is not None:
            raise LayoutError("Positioned left and end both resolve to the left edge under RTL")
        if marker.right is not None and marker.start is not None:
            raise LayoutError("Positioned right and start both resolve to the right edge under RTL")
        left = marker.left if marker.left is not None else marker.end
        right = marker.right if marker.right is not None else marker.start
    else:
        left = marker.left if marker.left is not None else marker.start
        right = marker.right if marker.right is not None else marker.end

    return left, right


def _positioned_axis(
    *,
    leading: float | None,
    trailing: float | None,
    explicit: float | None,
    box_extent: float,
    max_extent: float,
) -> _AxisPlacement:
    if leading is not None and trailing is not None:
        child_extent = max(0.0, box_extent - leading - trailing)
        return _AxisPlacement(child_extent, child_extent, leading, trailing)

    if explicit is not None:
        if leading is not None:
            offset = leading
        elif trailing is not None:
            offset = box_extent - trailing - explicit
        else:
            offset = 0.0
        return _AxisPlacement(explicit, explicit, offset, trailing or 0.0)

    if leading is not None:
        available = max(0.0, box_extent - leading)
        return _AxisPlacement(0.0, available, leading, 0.0)

    if trailing is not None:
        available = max(0.0, box_extent - trailing)
        return _AxisPlacement(0.0, available, None, trailing)

    return _AxisPlacement(0.0, max_extent, 0.0, 0.0)


def _init_flex_widget(
    widget: Widget,
    children: tuple[Widget, ...],
    *,
    type_name: str,
    gap: float,
    main_axis_alignment: MainAxisAlignment,
    cross_axis_alignment: CrossAxisAlignment,
    main_axis_size: MainAxisSize,
    modifiers: tuple[object, ...],
    behaviors: tuple[object, ...],
    hit_slop: float,
    semantics: Semantics | None,
) -> None:
    gap = non_negative(gap, "gap")

    if not isinstance(main_axis_alignment, MainAxisAlignment):
        raise TypeError("main_axis_alignment must be a MainAxisAlignment")

    if not isinstance(cross_axis_alignment, CrossAxisAlignment):
        raise TypeError("cross_axis_alignment must be a CrossAxisAlignment")

    if not isinstance(main_axis_size, MainAxisSize):
        raise TypeError("main_axis_size must be a MainAxisSize")

    for child in children:
        if not isinstance(child, Widget):
            raise TypeError(f"{type_name} children must be Widget instances")

    object.__setattr__(widget, "modifiers", modifiers)
    object.__setattr__(widget, "behaviors", behaviors)
    object.__setattr__(widget, "style", None)
    object.__setattr__(widget, "hit_slop", hit_slop)
    object.__setattr__(widget, "semantics", semantics)
    object.__setattr__(widget, "children", children)
    object.__setattr__(widget, "gap", gap)
    object.__setattr__(widget, "main_axis_alignment", main_axis_alignment)
    object.__setattr__(widget, "cross_axis_alignment", cross_axis_alignment)
    object.__setattr__(widget, "main_axis_size", main_axis_size)

    Widget.__post_init__(widget)


def _main_axis_spacing(
    alignment: MainAxisAlignment,
    free_space: float,
    count: int,
) -> tuple[float, float]:
    if count <= 0:
        return 0.0, 0.0

    if alignment is MainAxisAlignment.START:
        return 0.0, 0.0

    if alignment is MainAxisAlignment.CENTER:
        return free_space / 2.0, 0.0

    if alignment is MainAxisAlignment.END:
        return free_space, 0.0

    if alignment is MainAxisAlignment.SPACE_BETWEEN:
        if count == 1:
            return 0.0, 0.0
        return 0.0, free_space / (count - 1)

    if alignment is MainAxisAlignment.SPACE_AROUND:
        unit = free_space / count
        return unit / 2.0, unit

    if alignment is MainAxisAlignment.SPACE_EVENLY:
        unit = free_space / (count + 1)
        return unit, unit

    raise ValueError(f"unsupported main axis alignment: {alignment}")


def _cross_offset(
    alignment: CrossAxisAlignment,
    own_cross: float,
    child_cross: float,
    *,
    horizontal: bool,
    direction: Direction,
) -> float:
    if alignment is CrossAxisAlignment.STRETCH:
        return 0.0

    if alignment is CrossAxisAlignment.START:
        if not horizontal and direction is Direction.RTL:
            return own_cross - child_cross
        return 0.0

    if alignment is CrossAxisAlignment.CENTER:
        return (own_cross - child_cross) / 2.0

    if alignment is CrossAxisAlignment.END:
        if not horizontal and direction is Direction.RTL:
            return 0.0
        return own_cross - child_cross

    raise ValueError(f"unsupported cross axis alignment: {alignment}")


def _child_weight_flex(child: _LayoutChild) -> float | None:
    weight = _single_modifier(child, Weight, "child may have at most one Weight modifier")
    return weight.flex if weight is not None else None


def _flex_child_constraints(
    *,
    horizontal: bool,
    main_min: float,
    main_max: float,
    cross_min: float,
    cross_max: float,
) -> BoxConstraints:
    if horizontal:
        return BoxConstraints(main_min, main_max, cross_min, cross_max)
    return BoxConstraints(cross_min, cross_max, main_min, main_max)


def _measure_flex(
    ctx: MeasureContext,
    *,
    horizontal: bool,
    gap: float,
    main_axis_alignment: MainAxisAlignment,
    cross_axis_alignment: CrossAxisAlignment,
    main_axis_size: MainAxisSize,
) -> Size:
    constraints = ctx.constraints
    main_max = constraints.max_width if horizontal else constraints.max_height
    cross_max = constraints.max_height if horizontal else constraints.max_width

    if cross_axis_alignment is CrossAxisAlignment.STRETCH and math.isinf(cross_max):
        raise LayoutError("CrossAxisAlignment.stretch requires a bounded cross axis")

    child_cross_min = cross_max if cross_axis_alignment is CrossAxisAlignment.STRETCH else 0.0
    child_cross_max = cross_max

    children = ctx.children
    weights = [_child_weight_flex(child) for child in children]
    has_weights = any(weight is not None for weight in weights)

    if has_weights and math.isinf(main_max):
        raise LayoutError("Weight requires a bounded main axis")

    pending_sizes: list[Size | None] = [None] * len(children)

    for index, (child, weight) in enumerate(zip(children, weights, strict=True)):
        if weight is not None:
            continue
        child_constraints = _flex_child_constraints(
            horizontal=horizontal,
            main_min=0.0,
            main_max=main_max,
            cross_min=child_cross_min,
            cross_max=child_cross_max,
        )
        pending_sizes[index] = ctx.measure(child, child_constraints)

    gaps_total = _total_gap(gap, len(children))

    if has_weights:
        fixed_main = sum(
            size.width if horizontal else size.height for size in pending_sizes if size is not None
        )
        remaining = max(0.0, main_max - fixed_main - gaps_total)
        total_flex = sum(weight for weight in weights if weight is not None)

        for index, (child, weight) in enumerate(zip(children, weights, strict=True)):
            if weight is None:
                continue
            share = remaining * weight / total_flex
            child_constraints = _flex_child_constraints(
                horizontal=horizontal,
                main_min=share,
                main_max=share,
                cross_min=child_cross_min,
                cross_max=child_cross_max,
            )
            pending_sizes[index] = ctx.measure(child, child_constraints)

    sizes: list[Size] = []
    for size in pending_sizes:
        assert size is not None
        sizes.append(size)

    content_main = sum(size.width if horizontal else size.height for size in sizes) + gaps_total
    content_cross = max(
        (size.height if horizontal else size.width for size in sizes),
        default=0.0,
    )

    if main_axis_size is MainAxisSize.MAX and math.isfinite(main_max):
        raw_main = main_max
    else:
        raw_main = content_main

    if horizontal:
        own = constraints.constrain(Size(raw_main, content_cross))
        own_main, own_cross = own.width, own.height
    else:
        own = constraints.constrain(Size(content_cross, raw_main))
        own_cross, own_main = own.width, own.height

    free_space = max(0.0, own_main - content_main)
    leading, extra_between = _main_axis_spacing(main_axis_alignment, free_space, len(children))
    logical_main = leading

    for child, child_size in zip(children, sizes, strict=True):
        child_main = child_size.width if horizontal else child_size.height
        child_cross = child_size.height if horizontal else child_size.width
        cross_offset = _cross_offset(
            cross_axis_alignment,
            own_cross,
            child_cross,
            horizontal=horizontal,
            direction=ctx.direction,
        )

        if horizontal:
            if ctx.direction is Direction.RTL:
                main_offset = own_main - logical_main - child_main
            else:
                main_offset = logical_main
            offset = Offset(main_offset, cross_offset)
        else:
            offset = Offset(cross_offset, logical_main)

        ctx.place(child, offset)
        logical_main += child_main + gap + extra_between

    return Size(own_main, own_cross) if horizontal else Size(own_cross, own_main)


@dataclass(frozen=True, slots=True)
class CustomLayout(Layout):
    """A pure, stateless layout implemented by ``measure_policy(ctx)``.

    Each direct child is measured at most once and placed exactly once before
    returning the layout's size. Signal reads and writes are forbidden during
    layout. The four intrinsic methods default to the last measured size on
    their axis (``0.0`` before the first measure) and may be overridden.
    """


@dataclass(frozen=True, slots=True, init=False)
class Row(Layout):
    """Lay children out horizontally with optional flex weights.

    Construction raises ``TypeError`` for wrong argument types and ``ValueError``
    for an invalid ``gap``. Measuring raises ``LayoutError`` for duplicate or
    misplaced ``Weight`` modifiers, weighted children in an unbounded main axis,
    or ``STRETCH`` under an unbounded cross maximum.
    """

    gap: float = 0.0
    main_axis_alignment: MainAxisAlignment = MainAxisAlignment.START
    cross_axis_alignment: CrossAxisAlignment = CrossAxisAlignment.START
    main_axis_size: MainAxisSize = MainAxisSize.MAX

    def __init__(
        self,
        *children: Widget,
        gap: float = 0.0,
        main_axis_alignment: MainAxisAlignment = MainAxisAlignment.START,
        cross_axis_alignment: CrossAxisAlignment = CrossAxisAlignment.START,
        main_axis_size: MainAxisSize = MainAxisSize.MAX,
        modifiers: tuple[object, ...] = (),
        behaviors: tuple[object, ...] = (),
        hit_slop: float = 0.0,
        semantics: Semantics | None = None,
    ) -> None:
        _init_flex_widget(
            self,
            tuple(children),
            type_name="Row",
            gap=gap,
            main_axis_alignment=main_axis_alignment,
            cross_axis_alignment=cross_axis_alignment,
            main_axis_size=main_axis_size,
            modifiers=modifiers,
            behaviors=behaviors,
            hit_slop=hit_slop,
            semantics=semantics,
        )

    def _with_children(self, children: tuple[Widget, ...]) -> Row:
        return Row(
            *children,
            gap=self.gap,
            main_axis_alignment=self.main_axis_alignment,
            cross_axis_alignment=self.cross_axis_alignment,
            main_axis_size=self.main_axis_size,
            modifiers=self.modifiers,
            behaviors=self.behaviors,
            hit_slop=self.hit_slop,
            semantics=self.semantics,
        )

    def __enter__(self) -> Row:
        return _enter_composition(self)

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        _exit_composition(exc_type, exc, tb)

    def measure_policy(self, ctx: MeasureContext) -> Size:
        return _measure_flex(
            ctx,
            horizontal=True,
            gap=self.gap,
            main_axis_alignment=self.main_axis_alignment,
            cross_axis_alignment=self.cross_axis_alignment,
            main_axis_size=self.main_axis_size,
        )

    def min_intrinsic_width(self, height: float, ctx: MeasureContext) -> float:
        return _sum_main_intrinsic(
            ctx,
            self.gap,
            lambda child: ctx.min_intrinsic_width(child, height),
        )

    def max_intrinsic_width(self, height: float, ctx: MeasureContext) -> float:
        return _sum_main_intrinsic(
            ctx,
            self.gap,
            lambda child: ctx.max_intrinsic_width(child, height),
        )

    def min_intrinsic_height(self, width: float, ctx: MeasureContext) -> float:
        return _max_cross_intrinsic(
            ctx,
            lambda child: ctx.min_intrinsic_height(child, width),
        )

    def max_intrinsic_height(self, width: float, ctx: MeasureContext) -> float:
        return _max_cross_intrinsic(
            ctx,
            lambda child: ctx.max_intrinsic_height(child, width),
        )


@dataclass(frozen=True, slots=True, init=False)
class Column(Layout):
    """Lay children out vertically with optional flex weights.

    Construction raises ``TypeError`` for wrong argument types and ``ValueError``
    for an invalid ``gap``. Measuring raises ``LayoutError`` for duplicate or
    misplaced ``Weight`` modifiers, weighted children in an unbounded main axis,
    or ``STRETCH`` under an unbounded cross maximum.
    """

    gap: float = 0.0
    main_axis_alignment: MainAxisAlignment = MainAxisAlignment.START
    cross_axis_alignment: CrossAxisAlignment = CrossAxisAlignment.START
    main_axis_size: MainAxisSize = MainAxisSize.MAX

    def __init__(
        self,
        *children: Widget,
        gap: float = 0.0,
        main_axis_alignment: MainAxisAlignment = MainAxisAlignment.START,
        cross_axis_alignment: CrossAxisAlignment = CrossAxisAlignment.START,
        main_axis_size: MainAxisSize = MainAxisSize.MAX,
        modifiers: tuple[object, ...] = (),
        behaviors: tuple[object, ...] = (),
        hit_slop: float = 0.0,
        semantics: Semantics | None = None,
    ) -> None:
        _init_flex_widget(
            self,
            tuple(children),
            type_name="Column",
            gap=gap,
            main_axis_alignment=main_axis_alignment,
            cross_axis_alignment=cross_axis_alignment,
            main_axis_size=main_axis_size,
            modifiers=modifiers,
            behaviors=behaviors,
            hit_slop=hit_slop,
            semantics=semantics,
        )

    def _with_children(self, children: tuple[Widget, ...]) -> Column:
        return Column(
            *children,
            gap=self.gap,
            main_axis_alignment=self.main_axis_alignment,
            cross_axis_alignment=self.cross_axis_alignment,
            main_axis_size=self.main_axis_size,
            modifiers=self.modifiers,
            behaviors=self.behaviors,
            hit_slop=self.hit_slop,
            semantics=self.semantics,
        )

    def __enter__(self) -> Column:
        return _enter_composition(self)

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        _exit_composition(exc_type, exc, tb)

    def measure_policy(self, ctx: MeasureContext) -> Size:
        return _measure_flex(
            ctx,
            horizontal=False,
            gap=self.gap,
            main_axis_alignment=self.main_axis_alignment,
            cross_axis_alignment=self.cross_axis_alignment,
            main_axis_size=self.main_axis_size,
        )

    def min_intrinsic_width(self, height: float, ctx: MeasureContext) -> float:
        return _max_cross_intrinsic(
            ctx,
            lambda child: ctx.min_intrinsic_width(child, height),
        )

    def max_intrinsic_width(self, height: float, ctx: MeasureContext) -> float:
        return _max_cross_intrinsic(
            ctx,
            lambda child: ctx.max_intrinsic_width(child, height),
        )

    def min_intrinsic_height(self, width: float, ctx: MeasureContext) -> float:
        return _sum_main_intrinsic(
            ctx,
            self.gap,
            lambda child: ctx.min_intrinsic_height(child, width),
        )

    def max_intrinsic_height(self, width: float, ctx: MeasureContext) -> float:
        return _sum_main_intrinsic(
            ctx,
            self.gap,
            lambda child: ctx.max_intrinsic_height(child, width),
        )


@dataclass(frozen=True, slots=True, init=False)
class Directionality(Layout):
    """Provide a committed layout direction to a single-child subtree."""

    direction: Direction = Direction.LTR

    @property
    def child(self) -> Widget | None:
        return self.children[0] if self.children else None

    def __init__(
        self,
        direction: Direction = Direction.LTR,
        child: Widget | None = None,
        *,
        children: tuple[Widget, ...] | None = None,
        modifiers: tuple[object, ...] = (),
        behaviors: tuple[object, ...] = (),
        style: Style | None = None,
        hit_slop: float = 0.0,
        semantics: Semantics | None = None,
    ) -> None:
        if not isinstance(direction, Direction):
            raise TypeError("direction must be a Direction")

        if child is not None and children is not None:
            raise TypeError("pass either child or children, not both")

        if children is not None:
            child_widgets = tuple(children)

            if len(child_widgets) > 1:
                raise ValueError("Directionality accepts at most one child")

            resolved_child = child_widgets[0] if child_widgets else None

        else:
            resolved_child = child

        if resolved_child is not None and not isinstance(resolved_child, Widget):
            raise TypeError("child must be a Widget or None")

        object.__setattr__(self, "direction", direction)
        object.__setattr__(self, "children", () if resolved_child is None else (resolved_child,))
        object.__setattr__(self, "modifiers", modifiers)
        object.__setattr__(self, "behaviors", behaviors)
        object.__setattr__(self, "style", style)
        object.__setattr__(self, "hit_slop", hit_slop)
        object.__setattr__(self, "semantics", semantics)
        Widget.__post_init__(self)

    def _with_children(self, children: tuple[Widget, ...]) -> Directionality:
        if len(children) > 1:
            raise ValueError("Directionality accepts at most one child")

        return Directionality(
            direction=self.direction,
            child=children[0] if children else None,
            modifiers=self.modifiers,
            behaviors=self.behaviors,
            style=self.style,
            hit_slop=self.hit_slop,
            semantics=self.semantics,
        )

    def measure_policy(self, ctx: MeasureContext) -> Size:
        if not ctx.children:
            return ctx.constraints.constrain(Size())

        child = ctx.children[0]
        size = ctx.measure(child, ctx.constraints)
        ctx.place(child, Offset())
        return size
