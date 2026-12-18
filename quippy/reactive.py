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

import threading
from collections import deque
from contextlib import contextmanager
from typing import Any, Callable, Generator, Generic, TypeVar, final

T = TypeVar("T")

_ui_thread_id = threading.main_thread().ident


def _assert_ui_thread() -> None:
    if __debug__:
        assert threading.get_ident() == _ui_thread_id, "reactive access off the UI thread"


def _check_read_phase() -> None:
    if _state.phase == "paint":
        raise RuntimeError("reactive reads during paint are forbidden")


class _FlushState:
    def __init__(self) -> None:
        self.queue: deque[Effect] = deque()
        self.flushing = False
        self.build_depth = 0
        self.batch_depth = 0
        self.effect_depth = 0
        self.phase: str | None = None


_state = _FlushState()
_active_observers: list[Effect | Computed | None] = []


def _record_read(source: Signal[Any] | Computed[Any]) -> None:
    if not _active_observers:
        return

    observer = _active_observers[-1]
    if observer is None or observer._disposed:
        return

    observer._deps.add(source)
    source._effects[observer] = None


def _clear_dependencies(observer: Effect | Computed[Any]) -> None:
    for dep in tuple(observer._deps):
        dep._effects.pop(observer, None)
    observer._deps.clear()


def _remove_from_queue(effect: Effect) -> None:
    if not effect._queued:
        return
    try:
        _state.queue.remove(effect)
    except ValueError:
        pass
    effect._queued = False


def _invalidate_subscribers(subscribers: dict[Any, None], seen: set[Any] | None = None) -> None:
    if seen is None:
        seen = set()
    for subscriber in tuple(subscribers):
        if isinstance(subscriber, Computed):
            subscriber._invalidate(seen)
        else:
            subscriber._enqueue()


def values_equal(a: Any, b: Any, *, equals: Callable[[Any, Any], bool] | None = None) -> bool:
    if a is b:
        return True
    if equals is not None:
        return bool(equals(a, b))

    try:
        return bool(a == b)
    except Exception:
        return False


@final
class Signal(Generic[T]):
    """A value that queues its effects when it changes."""

    def __init__(self, value: T, *, equals: Callable[[T, T], bool] | None = None) -> None:
        _assert_ui_thread()
        self._value = value
        self._equals = equals
        self._effects: dict[Effect | Computed[Any], None] = {}

    @property
    def value(self) -> T:
        _assert_ui_thread()
        _check_read_phase()
        _record_read(self)
        return self._value

    @value.setter
    def value(self, new_value: T) -> None:
        self.set(new_value)

    def set(self, new_value: T) -> None:
        _assert_ui_thread()
        if _state.build_depth > 0:
            raise RuntimeError("signal write during composition/build is forbidden")
        if _state.phase in ("layout", "paint"):
            raise RuntimeError(f"signal write during {_state.phase} is forbidden")
        if self._values_equal(self._value, new_value):
            return

        self._value = new_value
        _invalidate_subscribers(self._effects)

    def _values_equal(self, old: T, new: T) -> bool:
        return values_equal(old, new, equals=self._equals)


@final
class Computed(Generic[T]):
    """A lazy cached value derived from other reactive values."""

    def __init__(self, fn: Callable[[], T]) -> None:
        _assert_ui_thread()
        self._fn = fn
        self._value: T | None = None
        self._dirty = True
        self._computing = False
        self._disposed = False
        self._deps: set[Signal[Any] | Computed[Any]] = set()
        self._effects: dict[Effect | Computed[Any], None] = {}

    @property
    def value(self) -> T:
        _assert_ui_thread()
        _check_read_phase()
        if self._disposed:
            raise RuntimeError("Computed has been disposed")
        if self._computing:
            raise RuntimeError("re-entrant read of Computed")
        _record_read(self)
        if not self._dirty:
            return self._value  # type: ignore[return-value]
        return self._compute()

    def _compute(self) -> T:
        _clear_dependencies(self)

        self._computing = True
        _active_observers.append(self)
        try:
            value = self._fn()
        except BaseException:
            self._dirty = True
            raise
        else:
            self._value = value
            self._dirty = False
            return value
        finally:
            _active_observers.pop()
            self._computing = False

    def _invalidate(self, seen: set[Any] | None = None) -> None:
        if self._disposed:
            return
        if seen is None:
            seen = set()
        if self in seen:
            return
        seen.add(self)
        self._dirty = True
        _invalidate_subscribers(self._effects, seen)

    def dispose(self) -> None:
        _assert_ui_thread()
        if self._disposed:
            return

        self._disposed = True
        _clear_dependencies(self)
        for subscriber in tuple(self._effects):
            subscriber._deps.discard(self)
        self._effects.clear()


@final
class Effect:
    """A function that tracks the signals it reads and reruns when they change."""

    def __init__(self, fn: Callable[[], Any]) -> None:
        _assert_ui_thread()
        self._fn = fn
        self._deps: set[Signal[Any] | Computed[Any]] = set()
        self._disposed = False
        self._queued = False
        self._running = False
        try:
            self.run()
        except BaseException:
            self.dispose()
            raise

    def run(self) -> None:
        _assert_ui_thread()
        if self._disposed:
            return

        _remove_from_queue(self)
        _clear_dependencies(self)
        self._running = True
        _active_observers.append(self)
        _state.effect_depth += 1
        try:
            self._fn()
        finally:
            _state.effect_depth -= 1
            _active_observers.pop()
            self._running = False

    def _enqueue(self) -> None:
        if self._disposed or self._queued:
            return

        self._queued = True
        _state.queue.append(self)

    def dispose(self) -> None:
        _assert_ui_thread()
        if self._disposed:
            return

        self._disposed = True
        _clear_dependencies(self)
        _remove_from_queue(self)

    def _run_from_queue(self) -> None:
        self._queued = False
        self.run()


def has_pending_effects() -> bool:
    _assert_ui_thread()
    return bool(_state.queue)


def untrack(fn: Callable[[], T]) -> T:
    """Run ``fn`` without subscribing the active observer to reads inside it."""
    _assert_ui_thread()
    _active_observers.append(None)
    try:
        return fn()
    finally:
        _active_observers.pop()


@contextmanager
def batch() -> Generator[None]:
    """Defer effect flushing until the outermost batch exits."""
    _assert_ui_thread()
    _state.batch_depth += 1
    body_error: BaseException | None = None
    try:
        yield
    except BaseException as error:
        body_error = error
        raise
    finally:
        _state.batch_depth -= 1
        if _state.batch_depth == 0:
            try:
                flush_effects()
            except BaseException as flush_error:
                if body_error is not None:
                    raise flush_error from body_error
                raise


def _discard_queue() -> None:
    while _state.queue:
        effect = _state.queue.popleft()
        effect._queued = False


def flush_effects(*, max_runs: int = 1000) -> None:
    """Run queued effects until none remain. Discard the queue if one raises."""
    _assert_ui_thread()
    if _state.flushing or _state.effect_depth > 0:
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
    except BaseException:
        _discard_queue()
        raise
    finally:
        _state.flushing = False


def discard_effects() -> None:
    """Discard queued effects without running them, for example during teardown."""
    _assert_ui_thread()
    _discard_queue()


@contextmanager
def build_scope() -> Generator[None]:
    """Block signal writes while widgets are being composed."""
    _assert_ui_thread()
    _state.build_depth += 1
    try:
        yield
    finally:
        _state.build_depth -= 1


@contextmanager
def hook_scope() -> Generator[None]:
    """Let lifecycle hooks write signals and queue effects.

    Hooks never run during a widget build, even when a rebuild is triggered by
    a composition effect.
    """
    _assert_ui_thread()
    previous = _state.build_depth
    _state.build_depth = 0

    try:
        yield
    finally:
        _state.build_depth = previous


@contextmanager
def layout_scope() -> Generator[None]:
    """Mark the layout phase and block signal writes."""
    _assert_ui_thread()
    previous = _state.phase
    _state.phase = "layout"
    try:
        yield
    finally:
        _state.phase = previous


@contextmanager
def paint_scope() -> Generator[None]:
    """Mark the paint phase and block signal reads and writes."""
    _assert_ui_thread()
    previous = _state.phase
    _state.phase = "paint"
    try:
        yield
    finally:
        _state.phase = previous
