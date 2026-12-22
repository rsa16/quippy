"""Box layout container and layout errors."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..geometry import Alignment, BoxConstraints, Direction, Offset, Size
from ..semantics import Semantics
from ..style import Style, SurfaceStyle
from ._compose import emit_composition, pop_composition, push_composition
from .base import Layout, Widget
from .measure import MeasureContext


class LayoutError(RuntimeError):
    """Raised when a layout rule is broken."""


@dataclass(frozen=True, slots=True, init=False)
class Box(Layout):
    """A container that overlays children within a styled surface.

    Use it directly as a widget or inside ``compose`` as a context manager.
    """

    alignment: Alignment = field(default_factory=lambda: Alignment.top_left)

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
        push_composition(self)
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        container = pop_composition()
        if exc_type is None:
            emit_composition(container)

    def measure_policy(self, ctx: MeasureContext) -> Size:
        constraints = ctx.constraints
        child_sizes: list[Size] = []
        for child in ctx.children:
            child_constraints = BoxConstraints(
                0.0,
                constraints.max_width,
                0.0,
                constraints.max_height,
            )
            child_sizes.append(ctx.measure(child, child_constraints))

        if child_sizes:
            width = max(size.width for size in child_sizes)
            height = max(size.height for size in child_sizes)
        else:
            width = 0.0
            height = 0.0

        size = constraints.constrain(Size(width, height))
        fx = (self.alignment.x + 1.0) / 2.0
        fy = (self.alignment.y + 1.0) / 2.0
        for child, child_size in zip(ctx.children, child_sizes, strict=True):
            dx = (size.width - child_size.width) * fx
            dy = (size.height - child_size.height) * fy
            ctx.place(child, Offset(dx, dy))

        return size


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
