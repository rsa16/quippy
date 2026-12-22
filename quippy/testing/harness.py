"""Test harness that runs an app one turn at a time with fake backends."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..app import App
from ..platform.events import ResizeEvent, ScaleEvent
from ..runtime import NodeSnapshot, Runtime
from ..semantics import SemanticsTree
from ..widgets import Widget
from .fakes import FakePlatformBackend, RecordingRendererBackend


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
    paint_nodes: int = 0
    repaint_boundary_rebuilds: int = 0
    repaint_boundary_reuses: int = 0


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
            paint_nodes=source.paint_nodes,
            repaint_boundary_rebuilds=source.repaint_boundary_rebuilds,
            repaint_boundary_reuses=source.repaint_boundary_reuses,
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
