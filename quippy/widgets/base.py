"""Immutable widget specs and lifecycle base classes."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, fields
from typing import ClassVar

from .._internal import WidgetSpec, finite, in_composition, require_ui_thread
from ..geometry import Size
from ..reactive import Signal
from ..semantics import Semantics
from ..style import Style, TextStyle
from ..theme import ThemeData, theme
from .measure import MeasureContext
from .state import State


@dataclass(frozen=True, slots=True)
class Widget(WidgetSpec):
    """An immutable description of a widget."""

    modifiers: tuple[object, ...] = ()
    behaviors: tuple[object, ...] = ()
    style: Style | None = None
    hit_slop: float = 0.0
    semantics: Semantics | None = None

    _signal_fields: ClassVar[frozenset[str]] = frozenset()

    def __post_init__(self) -> None:
        require_ui_thread()
        object.__setattr__(self, "modifiers", tuple(self.modifiers))
        object.__setattr__(self, "behaviors", tuple(self.behaviors))
        object.__setattr__(self, "hit_slop", finite(self.hit_slop, "hit_slop"))

        if self.semantics is not None and not isinstance(self.semantics, Semantics):
            raise TypeError("semantics must be a Semantics or None")

        if self.style is not None:
            if not isinstance(self.style, Style):
                raise TypeError("style must be a Style or None")
            if isinstance(self.style, TextStyle) and (
                self.style.font is None or self.style.color is None
            ):
                active_theme = theme() if in_composition() else ThemeData.light()
                object.__setattr__(
                    self,
                    "style",
                    TextStyle(
                        font=(
                            active_theme.typography.body
                            if self.style.font is None
                            else self.style.font
                        ),
                        color=(
                            active_theme.colors.text
                            if self.style.color is None
                            else self.style.color
                        ),
                    ),
                )

        if not isinstance(self, Composite):
            for item in fields(self):
                if item.name in self._signal_fields:
                    continue
                if isinstance(getattr(self, item.name), Signal):
                    raise TypeError(
                        f"{type(self).__name__}.{item.name} must be a plain value, not a Signal"
                    )

    def _derived_semantics(self) -> Semantics | None:
        """Let simple widgets such as Text derive semantics from their content."""
        return None

    def min_intrinsic_width(self, height: float, ctx: MeasureContext) -> float:
        """Return the minimum natural width at the given height, if known."""
        return 0.0

    def max_intrinsic_width(self, height: float, ctx: MeasureContext) -> float:
        """Return the maximum natural width at the given height, if known."""
        return 0.0

    def min_intrinsic_height(self, width: float, ctx: MeasureContext) -> float:
        """Return the minimum natural height at the given width, if known."""
        return 0.0

    def max_intrinsic_height(self, width: float, ctx: MeasureContext) -> float:
        """Return the maximum natural height at the given width, if known."""
        return 0.0


@dataclass(frozen=True, slots=True)
class Leaf(Widget):
    """A basic widget that reports its size when measured."""

    def measure(self, ctx: MeasureContext) -> Size:
        raise NotImplementedError


@dataclass(frozen=True, slots=True)
class Layout(Widget):
    """A container that measures and places its children."""

    children: tuple[Widget, ...] = ()

    def measure_policy(self, ctx: MeasureContext) -> Size:
        raise NotImplementedError

    def _with_children(self, children: tuple[Widget, ...]) -> Layout:
        raise NotImplementedError


@dataclass(frozen=True, slots=True)
class Composite(Widget):
    """A stateful widget that rebuilds its children through composition."""

    def create_state(self) -> State:
        return State()

    def build(self, state: State) -> Widget:
        raise NotImplementedError

    def compose(self, state: State) -> Iterator[Widget]:
        yield self.build(state)

    def on_mount(self) -> None:
        """Run once when the subtree is attached, before its first layout."""

    def on_update(self, prev: Composite) -> None:
        """Run before rebuilding when a new spec of the same type replaces this node."""

    def on_unmount(self) -> None:
        """Run once when the widget is removed or the app shuts down.

        Child hooks run before this one, while the widget is still attached.
        """
