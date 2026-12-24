"""Ordered layout modifiers and their measure/intrinsic and paint-state hooks."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass, field

from .._internal import finite, non_negative
from ..geometry import (
    Alignment,
    BoxConstraints,
    EdgeInsets,
    EdgeInsetsDirectional,
    Offset,
    Rect,
)
from ..geometry import Size as GeometrySize
from ..rendering import PaintState
from .measure import MeasureContext, MeasureResult

NextMeasure = Callable[[BoxConstraints], MeasureResult]
IntrinsicFn = Callable[[float], float]

_UNSET = object()


def _deflate_axis(minimum: float, maximum: float, amount: float) -> tuple[float, float]:
    if amount <= 0.0:
        return minimum, maximum

    new_minimum = max(0.0, minimum - amount)
    new_maximum = math.inf if math.isinf(maximum) else max(0.0, maximum - amount)

    return new_minimum, new_maximum


def _subtract_axis(extent: float, amount: float) -> float:
    if amount <= 0.0:
        return extent

    if math.isinf(extent):
        return math.inf

    return max(0.0, extent - amount)


@dataclass(frozen=True, slots=True)
class Modifier:
    """An immutable interceptor evaluated outside-in around a widget's measure."""

    def measure(
        self,
        next_measure: NextMeasure,
        constraints: BoxConstraints,
        ctx: MeasureContext,
    ) -> MeasureResult:
        return next_measure(constraints)

    def min_intrinsic_width(
        self, next_fn: IntrinsicFn, height: float, ctx: MeasureContext
    ) -> float:
        return next_fn(height)

    def max_intrinsic_width(
        self, next_fn: IntrinsicFn, height: float, ctx: MeasureContext
    ) -> float:
        return next_fn(height)

    def min_intrinsic_height(
        self, next_fn: IntrinsicFn, width: float, ctx: MeasureContext
    ) -> float:
        return next_fn(width)

    def max_intrinsic_height(
        self, next_fn: IntrinsicFn, width: float, ctx: MeasureContext
    ) -> float:
        return next_fn(width)

    def _apply_paint_state(self, state: PaintState, rect: Rect) -> PaintState:
        return state


@dataclass(frozen=True, slots=True, init=False)
class Padding(Modifier):
    """Add non-negative insets around the inner widget."""

    insets: EdgeInsets | EdgeInsetsDirectional

    def __init__(
        self,
        insets: EdgeInsets | EdgeInsetsDirectional | object = _UNSET,
        *,
        padding: EdgeInsets | EdgeInsetsDirectional | object = _UNSET,
    ) -> None:
        if insets is not _UNSET and padding is not _UNSET:
            raise TypeError("pass either insets or padding, not both")

        value = padding if insets is _UNSET else insets

        if value is _UNSET:
            raise TypeError("Padding requires insets")

        if not isinstance(value, (EdgeInsets, EdgeInsetsDirectional)):
            raise TypeError("insets must be EdgeInsets or EdgeInsetsDirectional")

        object.__setattr__(self, "insets", value)

    @property
    def padding(self) -> EdgeInsets | EdgeInsetsDirectional:
        return self.insets

    def _resolved(self, ctx: MeasureContext) -> EdgeInsets:
        insets = self.insets

        if isinstance(insets, EdgeInsetsDirectional):
            return insets.resolve(ctx.direction)

        return insets

    def measure(
        self,
        next_measure: NextMeasure,
        constraints: BoxConstraints,
        ctx: MeasureContext,
    ) -> MeasureResult:
        insets = self._resolved(ctx)
        horizontal = insets.horizontal
        vertical = insets.vertical

        min_width, max_width = _deflate_axis(
            constraints.min_width, constraints.max_width, horizontal
        )
        min_height, max_height = _deflate_axis(
            constraints.min_height, constraints.max_height, vertical
        )
        inner = next_measure(BoxConstraints(min_width, max_width, min_height, max_height))
        size = constraints.constrain(
            GeometrySize(inner.size.width + horizontal, inner.size.height + vertical)
        )

        def place(offset: Offset) -> None:
            inner.place(Offset(offset.x + insets.left, offset.y + insets.top))

        return MeasureResult(size, place)

    def _intrinsic_width(self, next_fn: IntrinsicFn, height: float, ctx: MeasureContext) -> float:
        insets = self._resolved(ctx)
        return next_fn(_subtract_axis(height, insets.vertical)) + insets.horizontal

    def _intrinsic_height(self, next_fn: IntrinsicFn, width: float, ctx: MeasureContext) -> float:
        insets = self._resolved(ctx)
        return next_fn(_subtract_axis(width, insets.horizontal)) + insets.vertical

    def min_intrinsic_width(
        self, next_fn: IntrinsicFn, height: float, ctx: MeasureContext
    ) -> float:
        return self._intrinsic_width(next_fn, height, ctx)

    def max_intrinsic_width(
        self, next_fn: IntrinsicFn, height: float, ctx: MeasureContext
    ) -> float:
        return self._intrinsic_width(next_fn, height, ctx)

    def min_intrinsic_height(
        self, next_fn: IntrinsicFn, width: float, ctx: MeasureContext
    ) -> float:
        return self._intrinsic_height(next_fn, width, ctx)

    def max_intrinsic_height(
        self, next_fn: IntrinsicFn, width: float, ctx: MeasureContext
    ) -> float:
        return self._intrinsic_height(next_fn, width, ctx)


@dataclass(frozen=True, slots=True)
class Size(Modifier):
    """Clamp the inner widget to fixed width and/or height."""

    width: float | None = None
    height: float | None = None

    def __post_init__(self) -> None:
        if self.width is not None:
            object.__setattr__(self, "width", non_negative(self.width, "width"))

        if self.height is not None:
            object.__setattr__(self, "height", non_negative(self.height, "height"))

    def measure(
        self,
        next_measure: NextMeasure,
        constraints: BoxConstraints,
        ctx: MeasureContext,
    ) -> MeasureResult:
        tightened = constraints

        if self.width is not None:
            tightened = tightened.tighten(width=self.width)

        if self.height is not None:
            tightened = tightened.tighten(height=self.height)

        inner = next_measure(tightened)
        size = tightened.constrain(inner.size)

        if size == inner.size:
            return inner

        return MeasureResult(size, inner.place)

    def _intrinsic_width(self, next_fn: IntrinsicFn, height: float) -> float:
        if self.width is not None:
            return self.width

        return next_fn(height)

    def _intrinsic_height(self, next_fn: IntrinsicFn, width: float) -> float:
        if self.height is not None:
            return self.height

        return next_fn(width)

    def min_intrinsic_width(
        self, next_fn: IntrinsicFn, height: float, ctx: MeasureContext
    ) -> float:
        return self._intrinsic_width(next_fn, height)

    def max_intrinsic_width(
        self, next_fn: IntrinsicFn, height: float, ctx: MeasureContext
    ) -> float:
        return self._intrinsic_width(next_fn, height)

    def min_intrinsic_height(
        self, next_fn: IntrinsicFn, width: float, ctx: MeasureContext
    ) -> float:
        return self._intrinsic_height(next_fn, width)

    def max_intrinsic_height(
        self, next_fn: IntrinsicFn, width: float, ctx: MeasureContext
    ) -> float:
        return self._intrinsic_height(next_fn, width)


@dataclass(frozen=True, slots=True)
class Align(Modifier):
    """Fill bounded space and align the inner widget within it."""

    alignment: Alignment = Alignment.center

    def __post_init__(self) -> None:

        if not isinstance(self.alignment, Alignment):
            raise TypeError("alignment must be an Alignment")

    def measure(
        self,
        next_measure: NextMeasure,
        constraints: BoxConstraints,
        ctx: MeasureContext,
    ) -> MeasureResult:
        inner = next_measure(constraints.loosen())
        width = constraints.max_width if math.isfinite(constraints.max_width) else inner.size.width
        height = (
            constraints.max_height if math.isfinite(constraints.max_height) else inner.size.height
        )
        size = constraints.constrain(GeometrySize(width, height))
        x_fraction = (self.alignment.x + 1.0) / 2.0
        y_fraction = (self.alignment.y + 1.0) / 2.0
        dx = (size.width - inner.size.width) * x_fraction
        dy = (size.height - inner.size.height) * y_fraction

        def place(offset: Offset) -> None:
            inner.place(Offset(offset.x + dx, offset.y + dy))

        return MeasureResult(size, place)


@dataclass(frozen=True, slots=True)
class Positioned(Modifier):
    """Position a direct child of a ``Box`` relative to the Box edges.

    Edges and sizes are finite, non-negative distances or extents. Construction
    rejects conflicting specs: at most one of ``left``/``start`` and one of
    ``right``/``end``, no ``width`` with both horizontal edges, and no
    ``height`` with both vertical edges.

    Raises:
        TypeError: If an edge or size is not a number.
        ValueError: If an edge or size is negative or non-finite, or specs conflict.
    """

    left: float | None = None
    top: float | None = None
    right: float | None = None
    bottom: float | None = None
    start: float | None = None
    end: float | None = None
    width: float | None = None
    height: float | None = None

    def __post_init__(self) -> None:
        for name in ("left", "top", "right", "bottom", "start", "end", "width", "height"):
            value = getattr(self, name)
            if value is not None:
                object.__setattr__(self, name, non_negative(value, name))

        if self.left is not None and self.start is not None:
            raise ValueError("Positioned cannot set both left and start")
        if self.right is not None and self.end is not None:
            raise ValueError("Positioned cannot set both right and end")

        has_left = self.left is not None or self.start is not None
        has_right = self.right is not None or self.end is not None
        if self.width is not None and has_left and has_right:
            raise ValueError("Positioned width cannot coexist with both horizontal edges")
        if self.height is not None and self.top is not None and self.bottom is not None:
            raise ValueError("Positioned height cannot coexist with both vertical edges")


@dataclass(frozen=True, slots=True)
class Weight(Modifier):
    """A structural flex weight consumed by a direct parent Row or Column.

    Raises:
        TypeError: If ``flex`` is not a number.
        ValueError: If ``flex`` is not finite or is not greater than ``0``.
    """

    flex: float = 1.0

    def __post_init__(self) -> None:
        flex = finite(self.flex, "flex")

        if flex <= 0.0:
            raise ValueError("flex must be greater than 0")

        object.__setattr__(self, "flex", flex)


@dataclass(frozen=True, slots=True)
class Opacity(Modifier):
    """Change the opacity of each painted item below this node, without flattening into a group.

    Raises:
        TypeError: If ``opacity`` is not a number.
        ValueError: If ``opacity`` is not finite or is outside 0 to 1.
    """

    opacity: float = 1.0

    def __post_init__(self) -> None:
        value = finite(self.opacity, "opacity")

        if not 0.0 <= value <= 1.0:
            raise ValueError("opacity must be in [0, 1]")

        object.__setattr__(self, "opacity", value)

    def _apply_paint_state(self, state: PaintState, rect: Rect) -> PaintState:
        return state.apply_opacity(self.opacity)


@dataclass(frozen=True, slots=True)
class Transform(Modifier):
    """Move and scale a node while it is being painted.

    ``translation`` is a fixed offset in logical pixels.
    ``translation_fraction`` is a fraction of the node's laid-out width and
    height. The final offset is::

        translation + translation_fraction * (width, height)

    Raises:
        TypeError: If a field has the wrong type.
        ValueError: If a number is not finite, or a scale is zero or negative.
    """

    translation: Offset = field(default_factory=Offset)
    translation_fraction: Offset = field(default_factory=Offset)
    scale: tuple[float, float] = (1.0, 1.0)
    origin: Alignment = Alignment.center

    def __post_init__(self) -> None:
        if not isinstance(self.translation, Offset):
            raise TypeError("translation must be an Offset")
        if not isinstance(self.translation_fraction, Offset):
            raise TypeError("translation_fraction must be an Offset")
        if not isinstance(self.origin, Alignment):
            raise TypeError("origin must be an Alignment")
        if not isinstance(self.scale, tuple) or len(self.scale) != 2:
            raise TypeError("scale must be a 2-tuple")

        scale_x = finite(self.scale[0], "scale_x")
        scale_y = finite(self.scale[1], "scale_y")

        if scale_x <= 0.0 or scale_y <= 0.0:
            raise ValueError("scale components must be strictly positive")

        object.__setattr__(self, "scale", (scale_x, scale_y))

    def _apply_paint_state(self, state: PaintState, rect: Rect) -> PaintState:
        scale_x, scale_y = self.scale
        effective_x = self.translation.x + self.translation_fraction.x * rect.width
        effective_y = self.translation.y + self.translation_fraction.y * rect.height
        origin_x = rect.x + (self.origin.x + 1.0) / 2.0 * rect.width
        origin_y = rect.y + (self.origin.y + 1.0) / 2.0 * rect.height
        return state.apply_transform(
            scale_x,
            scale_y,
            origin_x * (1.0 - scale_x) + effective_x,
            origin_y * (1.0 - scale_y) + effective_y,
        )


@dataclass(frozen=True, slots=True)
class Clip(Modifier):
    """Keep painting and hit testing inside the node's layout box."""

    def _apply_paint_state(self, state: PaintState, rect: Rect) -> PaintState:
        return state.apply_clip(rect)


@dataclass(frozen=True, slots=True)
class RepaintBoundary(Modifier):
    """Cache the painted output of this node's subtree."""
