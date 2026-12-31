"""Run a Quippy application.

``App`` holds three core things: its root widget, the platform, and the renderer.
Events and updates get processed one at a time. Call ``run()`` to start a
windowed app, or use ``TestHarness`` in tests that do not open a window. You
can pass the platform and renderer to ``App`` or set them before it starts.

Usage:
    app = App(MyWidget(), platform=platform, renderer=renderer)
    app.run()
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, NoReturn

from ._internal import ErrorCollector, discard_effects, require_ui_thread
from .geometry import Direction
from .reactive import Signal
from .runtime import Runtime
from .runtime.runtime import resolve_theme
from .style import Color
from .theme import ThemeData
from .widgets import FontConfig, NativeTextMeasurer, TextMeasurer, Widget

_WHITE = Color(1.0, 1.0, 1.0, 1.0)


def _event_field(event: Any, *names: str) -> Any:
    """Read the first present field from a dict- or attribute-based event."""
    if isinstance(event, dict):
        for name in names:
            if name in event:
                return event[name]
    else:
        for name in names:
            if hasattr(event, name):
                return getattr(event, name)
    return None


@dataclass(frozen=True, slots=True)
class _SurfaceMetrics:
    width: float
    height: float
    scale: float
    physical_width: float
    physical_height: float


def _resolve_surface_metrics(
    event: Any,
    *,
    default_logical: tuple[float, float],
    default_scale: float,
) -> _SurfaceMetrics:
    """Normalize resize/scale event shapes into logical, scale, and physical values."""
    width = _event_field(event, "width", "logical_width")
    height = _event_field(event, "height", "logical_height")
    logical_size = _event_field(event, "logical_size")

    if width is None and logical_size is not None:
        width = logical_size[0]
    if height is None and logical_size is not None:
        height = logical_size[1]
    if width is None:
        width = default_logical[0]
    if height is None:
        height = default_logical[1]

    scale = _event_field(event, "scale")
    if scale is None:
        scale = default_scale
    scale = float(scale)

    physical_width = _event_field(event, "physical_width")
    physical_height = _event_field(event, "physical_height")
    physical_size = _event_field(event, "physical_size")

    if physical_width is None and physical_size is not None:
        physical_width = physical_size[0]
    if physical_height is None and physical_size is not None:
        physical_height = physical_size[1]

    if physical_width is None:
        physical_width = float(width) * scale
    if physical_height is None:
        physical_height = float(height) * scale

    return _SurfaceMetrics(
        width=float(width),
        height=float(height),
        scale=scale,
        physical_width=float(physical_width),
        physical_height=float(physical_height),
    )


class App:
    """Runs a widget tree through its platform and renderer backends.

    Backends can be passed in at creation or replaced before the app starts,
    as TestHarness does. ``fonts`` configures the default native text engine;
    explicit ``text_measurer`` injection bypasses it. Font files are validated
    when configured, raising ``OSError`` for missing files and ``ValueError``
    for unparseable data.
    """

    def __init__(
        self,
        root: Widget,
        *,
        platform: Any = None,
        renderer: Any = None,
        text_measurer: Any = None,
        title: str = "Quippy",
        width: int = 800,
        height: int = 600,
        resizable: bool = True,
        min_size: tuple[int, int] | None = None,
        vsync: bool = True,
        background: Color = _WHITE,
        direction: Direction = Direction.LTR,
        theme: ThemeData | Signal[ThemeData] | None = None,
        fonts: FontConfig | None = None,
    ) -> None:
        if not isinstance(root, Widget):
            raise TypeError("root must be a Widget")
        if fonts is not None and not isinstance(fonts, FontConfig):
            raise TypeError("fonts must be FontConfig or None")

        self.root = root
        self.theme = resolve_theme(theme)
        self.platform = platform
        self.renderer = renderer
        self.fonts = fonts if fonts is not None else FontConfig()
        self.text_measurer: TextMeasurer | None

        if text_measurer is None:
            measurer = NativeTextMeasurer(self.fonts)
            if fonts is not None:
                measurer.ensure_engine()
            self.text_measurer = measurer
        else:
            self.text_measurer = text_measurer

        self.title = title
        self.width = width
        self.height = height
        self.resizable = resizable
        self.min_size = min_size
        self.vsync = vsync
        self.background = background
        self.direction = direction
        self._lock = threading.Lock()
        self._posted: list[tuple[Callable[..., Any], tuple[Any, ...]]] = []
        self._closing = False
        self._started = False
        self._shutdown_done = False
        self._runtime: Runtime | None = None
        self._scheduled_deadline: float | None = None
        self._last_scale: float | None = None

    @property
    def closing(self) -> bool:
        return self._closing

    def _wake_platform(self) -> None:
        platform = self.platform
        wake = getattr(platform, "wake", None)

        if callable(wake):
            wake()

    def _start(self) -> None:
        require_ui_thread()
        if self._started:
            raise RuntimeError("an App cannot be restarted")
        if self.platform is None or self.renderer is None:
            raise RuntimeError("platform and renderer backends must be configured")

        self._started = True
        try:
            self._start_backends()
        except BaseException as exc:
            self._raise_after_shutdown(exc)

    def _start_backends(self) -> None:
        platform = self.platform
        renderer = self.renderer
        platform.create_window(
            title=self.title,
            width=self.width,
            height=self.height,
            resizable=self.resizable,
            min_size=self.min_size,
        )
        platform.show_window()

        self._last_scale = float(platform.scale)
        width, height = platform.logical_size
        physical_width, physical_height = platform.physical_size

        runtime = Runtime(
            platform=platform,
            renderer=renderer,
            text_measurer=self.text_measurer,
            direction=self.direction,
            viewport_width=width,
            viewport_height=height,
            theme=self.theme,
        )
        self._runtime = runtime

        renderer.create(
            platform.surface_descriptor(),
            width_px=round(physical_width),
            height_px=round(physical_height),
            scale=platform.scale,
            vsync=self.vsync,
            background=self.background,
        )
        runtime.mount(self.root)

    def _raise_after_shutdown(self, exc: BaseException) -> NoReturn:
        try:
            self._shutdown()
        except BaseException as teardown_error:
            raise exc from teardown_error
        raise exc

    def _take_posted(self) -> list[tuple[Callable[..., Any], tuple[Any, ...]]]:
        with self._lock:
            posted = self._posted
            self._posted = []
            return posted

    def _has_posted(self) -> bool:
        with self._lock:
            return bool(self._posted)

    def _sync_deadline(self) -> None:
        runtime = self._runtime
        deadline = runtime.nearest_deadline if runtime is not None else None
        if deadline == self._scheduled_deadline:
            return

        platform = self.platform
        schedule = getattr(platform, "schedule_deadline", None)
        if callable(schedule):
            schedule(deadline)
        self._scheduled_deadline = deadline

    def _configure_surface(self, metrics: _SurfaceMetrics) -> None:
        self.renderer.resize(
            width_px=round(metrics.physical_width),
            height_px=round(metrics.physical_height),
            scale=metrics.scale,
        )

    def _handle_resize(self, event: Any) -> None:
        runtime = self._runtime
        assert runtime is not None
        platform = self.platform

        metrics = _resolve_surface_metrics(
            event,
            default_logical=platform.logical_size,
            default_scale=platform.scale,
        )
        old_size = runtime.viewport_size
        runtime.set_viewport(metrics.width, metrics.height)
        logical_changed = runtime.viewport_size != old_size
        scale_changed = self._last_scale is None or metrics.scale != self._last_scale

        self._configure_surface(metrics)
        self._last_scale = metrics.scale
        if scale_changed and not logical_changed:
            runtime.invalidate_paint()

    def _handle_scale(self, event: Any) -> None:
        runtime = self._runtime
        assert runtime is not None
        platform = self.platform

        metrics = _resolve_surface_metrics(
            event,
            default_logical=(runtime.viewport_size.width, runtime.viewport_size.height),
            default_scale=platform.scale,
        )
        self._configure_surface(metrics)
        runtime.invalidate_paint()
        self._last_scale = metrics.scale

    def _dispatch_event(self, event: Any) -> None:
        # Platform events may be callables, close/resize/scale events, or objects exposing run().
        if callable(event):
            event()
            return

        kind = _event_field(event, "kind")

        if kind in ("close", "quit"):
            self.close()
        elif kind == "resize":
            self._handle_resize(event)
        elif kind in ("scale", "scale_changed", "display_scale_changed"):
            self._handle_scale(event)
        else:
            runner = getattr(event, "run", None)
            if callable(runner):
                runner()

    def _drain(self, runtime: Runtime, items: Any, invoke: Callable[[Any], None]) -> None:
        for item in items:
            if self._closing:
                return
            invoke(item)
            if self._closing:
                return
            runtime.commit_boundary()

    def _dispatch_events(self, runtime: Runtime, events: tuple[Any, ...]) -> None:
        self._drain(runtime, events, self._dispatch_event)

    def _run_posted(
        self,
        runtime: Runtime,
        callbacks: list[tuple[Callable[..., Any], tuple[Any, ...]]],
    ) -> None:
        self._drain(runtime, callbacks, lambda callback: callback[0](*callback[1]))

    def _wait_if_idle(self, runtime: Runtime) -> None:
        self._sync_deadline()
        has_next_work = (
            self.platform.has_queued_events()
            or self._has_posted()
            or runtime.frame_due()
            or self._closing
        )

        if not has_next_work:
            self.platform.wait_for_event(runtime.nearest_deadline)

    def _stop_if_closing(self) -> bool:
        if not self._closing:
            return False

        self._shutdown()
        return True

    def _process_turn(self, runtime: Runtime) -> None:
        events = self.platform.poll_events()
        callbacks = self._take_posted()

        self._dispatch_events(runtime, events)
        if self._stop_if_closing():
            return

        self._run_posted(runtime, callbacks)
        if self._stop_if_closing():
            return

        if runtime.frame_due():
            runtime.run_frame()
            if self._stop_if_closing():
                return

        self._wait_if_idle(runtime)

    def _turn(self) -> None:
        """Handle events and callbacks, run effects and a frame, then wait if idle."""
        require_ui_thread()
        if not self._started:
            self._start()
        if self._closing:
            self._shutdown()
            return

        runtime = self._runtime
        assert runtime is not None
        runtime.counters.turns += 1
        try:
            self._process_turn(runtime)
        except BaseException as exc:
            self._raise_after_shutdown(exc)

    def _shutdown(self) -> None:
        """Shut down the runtime, renderer, and platform in that order.

        Keep the first error when more than one teardown step fails.
        """
        require_ui_thread()
        if self._shutdown_done:
            return

        self._shutdown_done = True
        with self._lock:
            self._closing = True
            self._posted.clear()

        runtime = self._runtime
        collector = ErrorCollector()
        collector.attempt(discard_effects)

        if self._started:
            if runtime is not None:
                collector.attempt(runtime.unmount)

            collector.attempt(discard_effects)
            collector.attempt(self._sync_deadline)

            platform = self.platform
            if platform is not None:
                poll = getattr(platform, "poll_events", None)
                if callable(poll):
                    collector.attempt(poll)

            renderer = self.renderer
            if renderer is not None:
                collector.attempt(renderer.close)

            if platform is not None:
                collector.attempt(platform.destroy_window)

        if runtime is not None:
            collector.attempt(runtime.release)

        self._drop_references()
        collector.raise_if_any()

    def _drop_references(self) -> None:
        self._runtime = None
        self.platform = None
        self.renderer = None
        self.text_measurer = None
        self._scheduled_deadline = None

    def run(self) -> None:
        require_ui_thread()
        if self._started:
            raise RuntimeError("an App cannot be restarted")
        if self._closing:
            self._shutdown()
            return

        try:
            self._start()

            while not self._closing:
                self._turn()
        except BaseException as exc:
            self._raise_after_shutdown(exc)
        else:
            self._shutdown()

    def post(self, fn: Callable[..., Any], *args: Any) -> None:
        """Schedule a callback for the next turn. Safe to call from another thread."""
        with self._lock:
            if self._closing:
                raise RuntimeError("cannot post after close is requested")
            self._posted.append((fn, args))

        self._wake_platform()

    def close(self) -> None:
        """Request shutdown. Safe to call more than once or from another thread."""
        with self._lock:
            was_closing = self._closing
            self._closing = True

        if not was_closing:
            self._wake_platform()
