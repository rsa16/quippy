"""Test an app without opening a window.

``FakePlatformBackend`` supplies a clock you control and events you queue.
``RecordingRendererBackend`` saves the paint commands it receives.
``TestHarness`` starts an app with these fakes and lets a test advance one turn
at a time.

Usage:
    harness = TestHarness(App(MyWidget()))
    harness.turn()
    assert harness.last_display_list == ()
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from .app import App
from .runtime import NodeSnapshot, PresentOutcome, RenderOutcome, Runtime
from .semantics import SemanticsTree
from .style import Color
from .widget import Widget


@dataclass(frozen=True, slots=True)
class ResizeEvent:
    """A decoded window resize carrying logical and physical sizes."""

    width: float
    height: float
    physical_width: float
    physical_height: float
    scale: float = 1.0
    kind: str = "resize"

    @property
    def logical_size(self) -> tuple[float, float]:
        return (self.width, self.height)

    @property
    def physical_size(self) -> tuple[float, float]:
        return (self.physical_width, self.physical_height)


@dataclass(frozen=True, slots=True)
class ScaleEvent:
    """A decoded scale-only window change."""

    scale: float
    physical_width: float
    physical_height: float
    kind: str = "scale"

    @property
    def physical_size(self) -> tuple[float, float]:
        return (self.physical_width, self.physical_height)


@dataclass(frozen=True, slots=True)
class CloseEvent:
    """A decoded close/quit request."""

    kind: str = "close"


def _physical_extent(
    width: float,
    height: float,
    scale: float,
    physical_width: float | None,
    physical_height: float | None,
) -> tuple[float, float]:
    resolved_width = float(physical_width) if physical_width is not None else width * scale
    resolved_height = float(physical_height) if physical_height is not None else height * scale
    return resolved_width, resolved_height


class FakePlatformBackend:
    """A fake platform with a manual clock and recorded wake-ups."""

    def __init__(self) -> None:
        self._now = 0.0
        self._events: list[Any] = []
        self._deadline: float | None = None
        self.deadline_requests: list[float | None] = []
        self.would_block_records: list[dict[str, Any]] = []
        self.would_block_count = 0
        self.lifecycle: list[str] = []
        self.wake_records: list[float] = []
        self.wake_count = 0
        self.logical_size: tuple[float, float] = (0.0, 0.0)
        self.physical_size: tuple[float, float] = (0.0, 0.0)
        self.scale = 1.0
        self.window_options: dict[str, Any] = {}

    @property
    def nearest_deadline(self) -> float | None:
        return self._deadline

    def set(self, seconds: float) -> None:
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
            raise TypeError("clock time must be a number")

        value = float(seconds)
        if not math.isfinite(value) or value < 0.0:
            raise ValueError("clock time must be finite and non-negative")

        self._now = value

    def advance(self, seconds: float) -> None:
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
            raise TypeError("clock delta must be a number")

        delta = float(seconds)
        if not math.isfinite(delta) or delta < 0.0:
            raise ValueError("clock delta must be finite and non-negative")

        self._now += delta

    def monotonic(self) -> float:
        return self._now

    def queue_event(self, event: Any) -> None:
        self._events.append(event)

    def queue_close(self) -> None:
        self.queue_event(CloseEvent())

    def _set_surface(
        self,
        *,
        logical_size: tuple[float, float] | None = None,
        scale: float | None = None,
        physical_width: float | None = None,
        physical_height: float | None = None,
    ) -> tuple[tuple[float, float], tuple[float, float]]:
        if logical_size is not None:
            self.logical_size = (float(logical_size[0]), float(logical_size[1]))
        if scale is not None:
            self.scale = float(scale)
        self.physical_size = _physical_extent(
            self.logical_size[0],
            self.logical_size[1],
            self.scale,
            physical_width,
            physical_height,
        )
        return self.logical_size, self.physical_size

    def resize(
        self,
        width: float,
        height: float,
        *,
        scale: float | None = None,
        physical_width: float | None = None,
        physical_height: float | None = None,
    ) -> ResizeEvent:
        logical_size, physical_size = self._set_surface(
            logical_size=(width, height),
            scale=scale,
            physical_width=physical_width,
            physical_height=physical_height,
        )
        event = ResizeEvent(
            width=logical_size[0],
            height=logical_size[1],
            physical_width=physical_size[0],
            physical_height=physical_size[1],
            scale=self.scale,
        )
        self.queue_event(event)
        return event

    def set_scale(
        self,
        scale: float,
        *,
        physical_width: float | None = None,
        physical_height: float | None = None,
    ) -> ScaleEvent:
        self.scale = float(scale)
        _, physical_size = self._set_surface(
            physical_width=physical_width,
            physical_height=physical_height,
        )
        event = ScaleEvent(
            scale=self.scale,
            physical_width=physical_size[0],
            physical_height=physical_size[1],
        )
        self.queue_event(event)
        return event

    def poll_events(self) -> tuple[Any, ...]:
        events = tuple(self._events)
        self._events.clear()
        return events

    def has_queued_events(self) -> bool:
        return bool(self._events)

    def schedule_deadline(self, deadline: float | None) -> None:
        if deadline is not None:
            if isinstance(deadline, bool) or not isinstance(deadline, (int, float)):
                raise TypeError("deadline must be a number or None")

            deadline = float(deadline)
            if not math.isfinite(deadline):
                raise ValueError("deadline must be finite")

        self._deadline = deadline
        self.deadline_requests.append(deadline)

    def wait_for_event(self, deadline: float | None = None) -> bool:
        """Return whether an event is waiting.

        If none is waiting, record that the call would have blocked.
        """
        if self._events:
            return True

        record = {
            "time": self._now,
            "deadline": deadline,
        }
        self.would_block_records.append(record)
        self.would_block_count += 1
        return False

    def wake(self) -> None:
        self.wake_count += 1
        self.wake_records.append(self._now)

    def create_window(
        self,
        title: str = "Quippy",
        width: int = 800,
        height: int = 600,
        resizable: bool = True,
        min_size: tuple[int, int] | None = None,
    ) -> None:
        self.window_options = {
            "title": title,
            "width": width,
            "height": height,
            "resizable": resizable,
            "min_size": min_size,
        }
        self.logical_size = (float(width), float(height))
        self.physical_size = (float(width) * self.scale, float(height) * self.scale)
        self.lifecycle.append("create")

    def show_window(self) -> None:
        self.lifecycle.append("show")

    def destroy_window(self) -> None:
        self.lifecycle.append("destroy")

    def surface_descriptor(self) -> str:
        return "fake-surface"


class RecordingRendererBackend:
    """A renderer fake that records display lists and lifecycle calls without a GPU."""

    def __init__(self) -> None:
        self.lifecycle: list[str] = []
        self._display_lists: list[tuple[Any, ...]] = []
        self.frame_count = 0
        self.present_count = 0
        self.close_count = 0
        self.create_args: dict[str, Any] | None = None
        self.resize_args: list[dict[str, Any]] = []

    @property
    def renderer_calls(self) -> int:
        return len(self.lifecycle)

    @property
    def display_lists(self) -> tuple[tuple[Any, ...], ...]:
        return tuple(self._display_lists)

    @property
    def last_display_list(self) -> tuple[Any, ...] | None:
        return self._display_lists[-1] if self._display_lists else None

    def create(
        self,
        descriptor: Any,
        *,
        width_px: int,
        height_px: int,
        scale: float,
        vsync: bool,
        background: Color,
    ) -> None:
        self.create_args = {
            "descriptor": descriptor,
            "width_px": width_px,
            "height_px": height_px,
            "scale": scale,
            "vsync": vsync,
            "background": background,
        }
        self.lifecycle.append("create")

    def resize(self, *, width_px: int, height_px: int, scale: float) -> None:
        self.resize_args.append({"width_px": width_px, "height_px": height_px, "scale": scale})
        self.lifecycle.append("resize")

    def render(self, display_list: tuple[Any, ...]) -> RenderOutcome:
        commands = tuple(display_list)
        self._display_lists.append(commands)
        self.frame_count += 1
        self.lifecycle.append("render")
        return RenderOutcome.DRAWN

    def present(self) -> PresentOutcome:
        self.present_count += 1
        self.lifecycle.append("present")
        return PresentOutcome.PRESENTED

    def close(self) -> None:
        self.close_count += 1
        self.lifecycle.append("close")


@dataclass(frozen=True, slots=True)
class HarnessCounters:
    """An immutable snapshot of runtime counters exposed to tests."""

    turns: int = 0
    frames: int = 0
    presents: int = 0
    layout_passes: int = 0
    paint_passes: int = 0
    builds: int = 0
    rebuilds: int = 0
    measure_calls: int = 0


def _resolve_harness_app(
    app_or_root: App | Widget | None,
    root: Widget | None,
    app_options: dict[str, Any],
) -> App:
    if isinstance(app_or_root, App):
        if root is not None:
            raise TypeError("pass either an App or a root Widget, not both")
        return app_or_root

    if app_or_root is not None and root is not None:
        raise TypeError("pass either a root Widget positionally or by keyword")
    resolved_root = app_or_root if app_or_root is not None else root
    if resolved_root is None:
        raise TypeError("TestHarness requires an App or root Widget")
    return App(resolved_root, **app_options)


def _install_harness_backends(
    app: App,
    platform: FakePlatformBackend | None,
    renderer: RecordingRendererBackend | None,
    text_measurer: Any,
) -> None:
    if platform is not None:
        app.platform = platform
    elif app.platform is None:
        app.platform = FakePlatformBackend()

    if renderer is not None:
        app.renderer = renderer
    elif app.renderer is None:
        app.renderer = RecordingRendererBackend()

    if text_measurer is not None:
        app.text_measurer = text_measurer


class TestHarness:
    """Runs an App one turn at a time with fake backends.

    It starts the app right away and supplies fake platform and renderer backends
    when they are missing. Call ``turn()`` to process queued events and one frame.
    """

    def __init__(
        self,
        app_or_root: App | Widget | None = None,
        *,
        root: Widget | None = None,
        platform: FakePlatformBackend | None = None,
        renderer: RecordingRendererBackend | None = None,
        text_measurer: Any = None,
        **app_options: Any,
    ) -> None:
        app = _resolve_harness_app(app_or_root, root, app_options)
        _install_harness_backends(app, platform, renderer, text_measurer)

        self.app = app
        self.platform: FakePlatformBackend = app.platform
        self.renderer: RecordingRendererBackend = app.renderer
        self.text_measurer = app.text_measurer
        app._start()
        runtime = app._runtime
        assert runtime is not None
        self._runtime: Runtime = runtime

    @property
    def counters(self) -> HarnessCounters:
        source = self._runtime.counters
        return HarnessCounters(
            turns=source.turns,
            frames=source.frames,
            presents=source.presents,
            layout_passes=source.layout_passes,
            paint_passes=source.paint_passes,
            builds=source.builds,
            rebuilds=source.rebuilds,
            measure_calls=source.measure_calls,
        )

    @property
    def node_tree(self) -> NodeSnapshot | None:
        return self._runtime.node_snapshot()

    @property
    def committed_tree(self) -> NodeSnapshot | None:
        return self.node_tree

    @property
    def semantics_tree(self) -> SemanticsTree | None:
        return self._runtime.semantics_snapshot()

    @property
    def current_display_list(self) -> tuple[Any, ...]:
        return self._runtime.current_display_list

    @property
    def last_display_list(self) -> tuple[Any, ...] | None:
        return self._runtime.last_display_list

    @property
    def nearest_deadline(self) -> float | None:
        return self.platform.nearest_deadline

    @property
    def frame_deadline(self) -> float | None:
        return self._runtime.nearest_deadline

    @property
    def deadline_requests(self) -> tuple[float | None, ...]:
        return tuple(self.platform.deadline_requests)

    @property
    def frame_due(self) -> bool:
        return self._runtime.frame_due()

    def set_time(self, seconds: float) -> None:
        self.platform.set(seconds)

    def advance(self, seconds: float) -> None:
        self.platform.advance(seconds)

    def turn(self) -> None:
        """Process one event, effect, and frame turn without waiting for input."""
        self.app._turn()

    def queue_event(self, event: Any) -> None:
        self.platform.queue_event(event)

    def queue_close(self) -> None:
        self.platform.queue_close()

    def resize(
        self,
        width: float,
        height: float,
        *,
        scale: float | None = None,
        physical_width: float | None = None,
        physical_height: float | None = None,
    ) -> ResizeEvent:
        return self.platform.resize(
            width,
            height,
            scale=scale,
            physical_width=physical_width,
            physical_height=physical_height,
        )

    def set_scale(
        self,
        scale: float,
        *,
        physical_width: float | None = None,
        physical_height: float | None = None,
    ) -> ScaleEvent:
        return self.platform.set_scale(
            scale,
            physical_width=physical_width,
            physical_height=physical_height,
        )

    def queue_resize(
        self,
        width: float,
        height: float,
        *,
        scale: float | None = None,
        physical_width: float | None = None,
        physical_height: float | None = None,
    ) -> ResizeEvent:
        return self.resize(
            width,
            height,
            scale=scale,
            physical_width=physical_width,
            physical_height=physical_height,
        )

    def queue_scale(
        self,
        value: float,
        *,
        physical_width: float | None = None,
        physical_height: float | None = None,
    ) -> ScaleEvent:
        return self.set_scale(
            value,
            physical_width=physical_width,
            physical_height=physical_height,
        )

    def scale(
        self,
        value: float,
        *,
        physical_width: float | None = None,
        physical_height: float | None = None,
    ) -> ScaleEvent:
        return self.set_scale(
            value,
            physical_width=physical_width,
            physical_height=physical_height,
        )

    def request_frame(self) -> None:
        self._runtime.request_frame()

    def schedule_frame(self, deadline: float | None) -> None:
        self._runtime.schedule_frame(deadline)
        self.app._sync_deadline()

    def set_frame_callback(self, callback: Callable[[float, float], float | None] | None) -> None:
        self._runtime.set_frame_callback(callback)

    def post(self, fn: Callable[..., Any], *args: Any) -> None:
        self.app.post(fn, *args)

    def close(self) -> None:
        """Request close and shut down right away, passing along teardown errors."""
        self.app.close()
        self.app._shutdown()
