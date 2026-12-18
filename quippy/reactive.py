"""Signals and effects.

``Signal`` holds a value and tells dependent ``Effect`` callbacks when that
value changes. ``flush_effects`` runs the queued callbacks. The build, layout,
and paint scopes keep signal reads and writes from happening at the wrong time.

Widget code usually creates effects with ``State.effect`` and lets ``App`` run
them. Use these classes directly when you need reactive behavior outside the
usual widget path.

Usage:
    signal = Signal(0)
    effect = Effect(lambda: print(signal.value))
    signal.set(1)
    flush_effects()
"""

from __future__ import annotations

from collections import deque
from contextlib import contextmanager
from typing import Any, Callable, Generator, Generic, TypeVar

T = TypeVar("T")


class _FlushState:
    def __init__(self) -> None:
        self.queue: deque[Effect] = deque()
        self.flushing = False
        self.build_depth = 0
        self.phase: str | None = None


_state = _FlushState()
_active_observers: list[Effect] = []


def values_equal(a: Any, b: Any, *, equals: Callable[[Any, Any], bool] | None = None) -> bool:
    if a is b:
        return True
    if equals is not None:
        return bool(equals(a, b))

    try:
        return bool(a == b)
    except Exception:
        return False


class Signal(Generic[T]):
    """A value that queues its effects when it changes."""

    def __init__(self, value: T, *, equals: Callable[[T, T], bool] | None = None) -> None:
        self._value = value
        self._equals = equals
        self._effects: set[Effect] = set()

    @property
    def value(self) -> T:
        if _state.phase == "paint":
            raise RuntimeError("reactive reads during paint are forbidden")

        if _active_observers:
            observer = _active_observers[-1]
            if not observer._disposed:
                observer._deps.add(self)
                self._effects.add(observer)

        return self._value

    @value.setter
    def value(self, new_value: T) -> None:
        self.set(new_value)

    def set(self, new_value: T) -> None:
        if _state.build_depth > 0:
            raise RuntimeError("signal write during composition/build is forbidden")
        if _state.phase in ("layout", "paint"):
            raise RuntimeError(f"signal write during {_state.phase} is forbidden")
        if self._values_equal(self._value, new_value):
            return

        self._value = new_value
        for effect in tuple(self._effects):
            effect._enqueue()

    def _values_equal(self, old: T, new: T) -> bool:
        return values_equal(old, new, equals=self._equals)


class Effect:
    """A function that tracks the signals it reads and reruns when they change."""

    def __init__(self, fn: Callable[[], Any]) -> None:
        self._fn = fn
        self._deps: set[Signal[Any]] = set()
        self._disposed = False
        self._queued = False
        self._running = False
        self.run()

    def run(self) -> None:
        if self._disposed:
            return

        if self._queued:
            try:
                _state.queue.remove(self)
            except ValueError:
                pass
            self._queued = False

        for dep in tuple(self._deps):
            dep._effects.discard(self)
        self._deps.clear()
        self._running = True
        _active_observers.append(self)
        try:
            self._fn()
        finally:
            _active_observers.pop()
            self._running = False

    def _enqueue(self) -> None:
        if self._disposed or self._queued:
            return

        self._queued = True
        _state.queue.append(self)

    def dispose(self) -> None:
        if self._disposed:
            return

        self._disposed = True
        for dep in tuple(self._deps):
            dep._effects.discard(self)
        self._deps.clear()
        if self._queued:
            try:
                _state.queue.remove(self)
            except ValueError:
                pass
            self._queued = False

    def _run_from_queue(self) -> None:
        self._queued = False
        self.run()


def has_pending_effects() -> bool:
    return bool(_state.queue)


def _discard_queue() -> None:
    while _state.queue:
        effect = _state.queue.popleft()
        effect._queued = False


def flush_effects(*, max_runs: int = 1000) -> None:
    """Run queued effects until none remain. Discard the queue if one raises."""
    if _state.flushing:
        raise RuntimeError("re-entrant effect flush")

    _state.flushing = True
    runs = 0
    try:
        while _state.queue:
            runs += 1
            if runs > max_runs:
                raise RuntimeError("effect cycle detected: exceeded per-flush run cap")

            effect = _state.queue.popleft()
            effect._run_from_queue()
    except Exception:
        _discard_queue()
        raise
    finally:
        _state.flushing = False


def discard_effects() -> None:
    """Discard queued effects without running them, for example during teardown."""
    _discard_queue()


@contextmanager
def build_scope() -> Generator[None]:
    """Block signal writes while widgets are being composed."""
    _state.build_depth += 1
    try:
        yield
    finally:
        _state.build_depth -= 1


@contextmanager
def layout_scope() -> Generator[None]:
    """Mark the layout phase and block signal writes."""
    previous = _state.phase
    _state.phase = "layout"
    try:
        yield
    finally:
        _state.phase = previous


@contextmanager
def paint_scope() -> Generator[None]:
    """Mark the paint phase and block signal reads and writes."""
    previous = _state.phase
    _state.phase = "paint"
    try:
        yield
    finally:
        _state.phase = previous
