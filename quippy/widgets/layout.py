"""Box layout container and layout errors."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..geometry import Alignment, BoxConstraints, Offset, Size
from ..semantics import Semantics
from ..style import SurfaceStyle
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
