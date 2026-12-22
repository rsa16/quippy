"""Ambient theme provider widget."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import ClassVar

from ..geometry import Offset, Size
from ..reactive import Signal, untrack
from ..semantics import Semantics
from ..style import Style
from ..theme import ThemeData
from .base import Layout, Widget
from .measure import MeasureContext


@dataclass(frozen=True, slots=True, init=False)
class Theme(Layout):
    """Apply a theme to a child and its descendants.

    Pass either a ``ThemeData`` value or a signal that provides one.
    """

    theme: ThemeData | Signal[ThemeData] = field(default_factory=ThemeData.light)
    _signal_fields: ClassVar[frozenset[str]] = frozenset({"theme"})

    @property
    def child(self) -> Widget | None:
        return self.children[0] if self.children else None

    def __init__(
        self,
        theme: ThemeData | Signal[ThemeData],
        child: Widget | None = None,
        *,
        children: tuple[Widget, ...] | None = None,
        modifiers: tuple[object, ...] = (),
        behaviors: tuple[object, ...] = (),
        style: Style | None = None,
        hit_slop: float = 0.0,
        semantics: Semantics | None = None,
    ) -> None:
        if not isinstance(theme, (ThemeData, Signal)):
            raise TypeError("theme must be ThemeData or Signal[ThemeData]")
        if isinstance(theme, Signal) and not isinstance(untrack(lambda: theme.value), ThemeData):
            raise TypeError("theme Signal must hold ThemeData")

        if child is not None and children is not None:
            raise TypeError("pass either child or children, not both")

        if children is not None:
            child_widgets = tuple(children)
            if len(child_widgets) > 1:
                raise ValueError("Theme accepts at most one child")
            resolved_child = child_widgets[0] if child_widgets else None
        else:
            resolved_child = child

        if resolved_child is not None and not isinstance(resolved_child, Widget):
            raise TypeError("child must be a Widget or None")

        object.__setattr__(self, "theme", theme)
        object.__setattr__(self, "children", () if resolved_child is None else (resolved_child,))
        object.__setattr__(self, "modifiers", modifiers)
        object.__setattr__(self, "behaviors", behaviors)
        object.__setattr__(self, "style", style)
        object.__setattr__(self, "hit_slop", hit_slop)
        object.__setattr__(self, "semantics", semantics)
        Widget.__post_init__(self)

    def _with_children(self, children: tuple[Widget, ...]) -> Theme:
        if len(children) > 1:
            raise ValueError("Theme accepts at most one child")

        return Theme(
            theme=self.theme,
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
