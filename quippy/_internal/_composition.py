"""Private composition context shared between widgets and the runtime."""

from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Any

from ._threading import require_ui_thread


class WidgetSpec:
    """Marker base class for immutable widget specs."""

    __slots__ = ()


class ComposeContext:
    """Tracks containers during composition and builds them from yielded widgets."""

    def __init__(self) -> None:
        self._stack: list[tuple[Any, list[WidgetSpec]]] = []
        self._root: WidgetSpec | None = None

    def push(self, container: Any) -> None:
        initial = list(container.children)
        self._stack.append((container, initial))

    def pop(self) -> Any:
        container, children = self._stack.pop()
        return container._with_children(tuple(children))

    def emit(self, widget: WidgetSpec | None) -> None:
        if widget is None:
            return
        if not isinstance(widget, WidgetSpec):
            raise TypeError("compose() must yield Widget instances")

        if self._stack:
            self._stack[-1][1].append(widget)
        elif self._root is None:
            self._root = widget
        else:
            raise RuntimeError("compose() yielded multiple roots; wrap in a container")

    def root(self) -> WidgetSpec:
        if self._root is None:
            raise RuntimeError("compose() yielded nothing")

        return self._root


_compose_context: ContextVar[ComposeContext | None] = ContextVar(
    "quippy_compose_context", default=None
)


def push_composition(container: Any) -> None:
    """Push a container onto the active composition stack."""
    ctx = _compose_context.get()
    if ctx is None:
        raise RuntimeError("container used outside composition")
    ctx.push(container)


def pop_composition() -> Any:
    """Pop the active composition container and rebuild it with its children."""
    ctx = _compose_context.get()
    if ctx is None:
        raise RuntimeError("container used outside composition")
    return ctx.pop()


def emit_composition(widget: WidgetSpec | None) -> None:
    """Emit a widget into the active composition."""
    ctx = _compose_context.get()
    if ctx is None:
        raise RuntimeError("container used outside composition")
    ctx.emit(widget)


def in_composition() -> bool:
    """Return whether a widget composition is currently active."""
    return _compose_context.get() is not None


def consume_composition(composite: Any, state: Any) -> WidgetSpec:
    """Run a Composite's composition and return its single root Widget spec."""
    require_ui_thread()
    ctx = ComposeContext()
    token: Token[ComposeContext | None] = _compose_context.set(ctx)
    try:
        produced = composite.compose(state)
        if isinstance(produced, WidgetSpec):
            ctx.emit(produced)
        else:
            for widget in produced:
                ctx.emit(widget)

        return ctx.root()
    finally:
        _compose_context.reset(token)
