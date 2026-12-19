"""Widget types and layout helpers.

The classes here describe widgets and manage their state and layout. Subclass
``Leaf`` for a widget that measures itself, ``Layout`` for a container, or
``Composite`` for a widget that builds other widgets. ``State`` keeps effects
owned by one widget node. Inside ``Composite.compose``, use ``Box`` with
``with`` to collect the widgets you yield.

Usage:
    from quippy import Box, Color, SurfaceStyle

    with Box(style=SurfaceStyle(fill=Color.hex("#fff"))):
        yield Box()
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextvars import ContextVar, Token
from dataclasses import dataclass, field, fields
from typing import Any

from ._threading import require_ui_thread
from ._validation import finite
from .geometry import Alignment, BoxConstraints, LayoutError, Offset, Size
from .reactive import Effect, Signal
from .semantics import Semantics
from .style import Style, SurfaceStyle


class State:
    """A node's local signals and effects."""

    def __init__(self) -> None:
        require_ui_thread()
        self._effects: list[Effect] = []
        self._disposed = False

    def effect(self, fn: Callable[[], Any]) -> Effect:
        """Create an effect owned by this node. It is disposed with the node."""
        require_ui_thread()
        effect = Effect(fn)
        self._effects.append(effect)
        return effect

    def dispose(self) -> None:
        require_ui_thread()
        if self._disposed:
            return

        self._disposed = True
        effects = self._effects
        self._effects = []
        for effect in effects:
            effect.dispose()


@dataclass(frozen=True, slots=True)
class Widget:
    """An immutable description of a widget."""

    modifiers: tuple[object, ...] = ()
    behaviors: tuple[object, ...] = ()
    style: Style | None = None
    hit_slop: float = 0.0
    semantics: Semantics | None = None

    def __post_init__(self) -> None:
        require_ui_thread()
        object.__setattr__(self, "modifiers", tuple(self.modifiers))
        object.__setattr__(self, "behaviors", tuple(self.behaviors))
        object.__setattr__(self, "hit_slop", finite(self.hit_slop, "hit_slop"))

        if self.semantics is not None and not isinstance(self.semantics, Semantics):
            raise TypeError("semantics must be a Semantics or None")

        if not isinstance(self, Composite):
            for item in fields(self):
                if isinstance(getattr(self, item.name), Signal):
                    raise TypeError(
                        f"{type(self).__name__}.{item.name} must be a plain value, not a Signal"
                    )

    def _derived_semantics(self) -> Semantics | None:
        """Let simple widgets such as Text derive semantics from their content."""
        return None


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


class MeasureContext:
    """The layout API used to measure and place each child once."""

    def __init__(
        self,
        runtime: Any,
        node: Any,
        constraints: BoxConstraints,
        *,
        text_measurer: Any,
        direction: Any,
    ) -> None:
        self._runtime = runtime
        self._node = node
        self.constraints = constraints
        self.text_measurer = text_measurer
        self.direction = direction
        self._measured: set[int] = set()
        self._placed: set[int] = set()

    @property
    def children(self) -> tuple[Any, ...]:
        return tuple(self._node.children)

    def measure(self, child: Any, constraints: BoxConstraints) -> Size:
        if not any(child is item for item in self._node.children):
            raise LayoutError("measure called for a non-child node")
        key = id(child)
        if key in self._measured:
            raise LayoutError("child measured more than once in one layout pass")

        self._measured.add(key)
        return self._runtime._measure_node(child, constraints)

    def place(self, child: Any, offset: Any) -> None:
        if not any(child is item for item in self._node.children):
            raise LayoutError("place called for a non-child node")
        key = id(child)
        if key not in self._measured:
            raise LayoutError("place called before measure")
        if key in self._placed:
            raise LayoutError("child placed more than once in one layout pass")

        self._placed.add(key)
        child.offset = offset

    def min_intrinsic_width(self, child: Any, height: float = 0.0) -> float:
        return self._runtime._intrinsic_width(child, height, minimum=True)

    def max_intrinsic_width(self, child: Any, height: float = 0.0) -> float:
        return self._runtime._intrinsic_width(child, height, minimum=False)

    def min_intrinsic_height(self, child: Any, width: float = 0.0) -> float:
        return self._runtime._intrinsic_height(child, width, minimum=True)

    def max_intrinsic_height(self, child: Any, width: float = 0.0) -> float:
        return self._runtime._intrinsic_height(child, width, minimum=False)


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
        ctx = _compose_context.get()
        if ctx is None:
            raise RuntimeError("container used outside composition")

        ctx.push(self)
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        ctx = _compose_context.get()
        if ctx is None:
            raise RuntimeError("container used outside composition")

        container = ctx.pop()
        if exc_type is None:
            ctx.emit(container)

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


class ComposeContext:
    """Tracks containers during composition and builds them from yielded widgets."""

    def __init__(self) -> None:
        self._stack: list[tuple[Layout, list[Widget]]] = []
        self._root: Widget | None = None

    def push(self, container: Layout) -> None:
        initial = list(container.children)
        self._stack.append((container, initial))

    def pop(self) -> Layout:
        container, children = self._stack.pop()
        return container._with_children(tuple(children))

    def emit(self, widget: Widget | None) -> None:
        if widget is None:
            return
        if not isinstance(widget, Widget):
            raise TypeError("compose() must yield Widget instances")

        if self._stack:
            self._stack[-1][1].append(widget)
        elif self._root is None:
            self._root = widget
        else:
            raise RuntimeError("compose() yielded multiple roots; wrap in a container")

    def root(self) -> Widget:
        if self._root is None:
            raise RuntimeError("compose() yielded nothing")

        return self._root


_compose_context: ContextVar[ComposeContext | None] = ContextVar(
    "quippy_compose_context", default=None
)


def consume_composition(composite: Composite, state: State) -> Widget:
    """Run a Composite's composition and return its single root Widget spec."""
    require_ui_thread()
    ctx = ComposeContext()
    token: Token[ComposeContext | None] = _compose_context.set(ctx)
    try:
        produced = composite.compose(state)
        if isinstance(produced, Widget):
            ctx.emit(produced)
        else:
            for widget in produced:
                ctx.emit(widget)

        return ctx.root()
    finally:
        _compose_context.reset(token)
