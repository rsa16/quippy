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
from typing import Any, Callable

from .geometry import Direction
from .reactive import discard_effects
from .runtime import Runtime
from .style import Color
from .widget import Widget


class App:
    """Runs a widget tree through its platform and renderer backends.

    Backends can be passed in at creation or replaced before the app starts,
    as TestHarness does.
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
        background: Color = Color(1.0, 1.0, 1.0, 1.0),
        direction: Direction = Direction.LTR,
    ) -> None:
        if not isinstance(root, Widget):
            raise TypeError("root must be a Widget")

        self.root = root
        self.platform = platform
        self.renderer = renderer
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

    @property
    def closing(self) -> bool:
        return self._closing

    def _wake_platform(self) -> None:
        platform = self.platform
        wake = getattr(platform, "wake", None)
        if callable(wake):
            wake()

    def _start(self) -> None:
        if self._started:
            raise RuntimeError("an App cannot be restarted")
        if self.platform is None or self.renderer is None:
            raise RuntimeError("platform and renderer backends must be configured")

        self._started = True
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
        width, height = platform.logical_size
        physical_width, physical_height = platform.physical_size
        self._runtime = Runtime(
            platform=platform,
            renderer=renderer,
            text_measurer=self.text_measurer,
            direction=self.direction,
            viewport_width=width,
            viewport_height=height,
        )
        renderer.create(
            platform.surface_descriptor(),
            width_px=int(round(physical_width)),
            height_px=int(round(physical_height)),
            scale=platform.scale,
            vsync=self.vsync,
            background=self.background,
        )
        self._runtime.mount(self.root)

    def _take_posted(self) -> list[tuple[Callable[..., Any], tuple[Any, ...]]]:
        with self._lock:
            posted = self._posted
            self._posted = []
            return posted

    def _has_posted(self) -> bool:
        with self._lock:
            return bool(self._posted)

    def _drop_pending(self) -> None:
        with self._lock:
            self._posted = []

        discard_effects()
        if self.platform is not None and hasattr(self.platform, "poll_events"):
            self.platform.poll_events()

    def _dispatch_event(self, event: Any) -> None:
        # Platform events may be callables, close signals, or objects exposing run().
        if callable(event):
            event()
        elif isinstance(event, dict) and event.get("kind") == "close":
            self.close()
        elif hasattr(event, "kind") and getattr(event, "kind") == "close":
            self.close()
        elif hasattr(event, "run") and callable(event.run):
            event.run()

    def _turn(self) -> None:
        """Handle events and callbacks, run effects and a frame, then wait if idle."""
        if not self._started:
            self._start()
        if self._closing:
            self._shutdown()
            return

        runtime = self._runtime
        assert runtime is not None
        runtime.counters.turns += 1

        try:
            events = self.platform.poll_events()
            callbacks = self._take_posted()
            for event in events:
                if self._closing:
                    break
                self._dispatch_event(event)
                if self._closing:
                    break
                runtime.commit_boundary()

            if not self._closing:
                for callback, args in callbacks:
                    if self._closing:
                        break
                    callback(*args)
                    if self._closing:
                        break
                    runtime.commit_boundary()

            if self._closing:
                self._drop_pending()
                self._shutdown()
                return

            if runtime.frame_due():
                runtime.run_frame()

            next_work = (
                self.platform.has_queued_events()
                or self._has_posted()
                or runtime.frame_due()
            )
            if not next_work and not self._closing:
                deadline = getattr(self.platform, "nearest_deadline", None)
                self.platform.wait_for_event(deadline)
        except BaseException as exc:
            try:
                self._shutdown()
            except BaseException as teardown_error:
                raise exc from teardown_error
            raise

    def _shutdown(self) -> None:
        """Shut down the runtime, renderer, and platform in that order,
        keeping the first error.
        """
        if self._shutdown_done:
            return

        self._shutdown_done = True
        first_error: BaseException | None = None

        def record(error: BaseException) -> None:
            nonlocal first_error
            if first_error is None:
                first_error = error
            elif hasattr(first_error, "add_note"):
                first_error.add_note(f"additional teardown error: {error!r}")

        runtime = self._runtime
        try:
            if runtime is not None:
                runtime.unmount()
        except BaseException as error:
            record(error)

        try:
            if self.renderer is not None:
                self.renderer.close()
        except BaseException as error:
            record(error)
        finally:
            try:
                if self.platform is not None:
                    self.platform.destroy_window()
            except BaseException as error:
                record(error)

        if first_error is not None:
            raise first_error

    def run(self) -> None:
        try:
            self._start()
            while not self._closing:
                self._turn()
        finally:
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
