"""Manage a widget tree and draw frames.

``Runtime`` creates and updates a mounted widget tree, measures and places
children, and makes the paint commands for a frame. It also records counters
that tests and tools can read. ``App`` normally creates and runs a runtime;
use ``Runtime`` directly when writing a custom runner or test.

Usage:
    runtime = Runtime(platform=platform, renderer=renderer, text_measurer=None)
    runtime.mount(root)
    runtime.run_frame()
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum
from typing import Any

from ._layout import LayoutPass
from ._reconcile import DirtyEffects, Node, Reconciler
from ._threading import require_ui_thread
from .geometry import BoxConstraints, Direction, Offset, Rect, Size
from .paint import Fill
from .reactive import (
    flush_effects,
    has_pending_effects,
    layout_scope,
    paint_scope,
)
from .semantics import SemanticsNode, SemanticsTree
from .style import SurfaceStyle
from .widget import Box, Composite, Layout, Widget


class RenderOutcome(Enum):
    """Whether the renderer drew the display list."""

    DRAWN = "drawn"
    SKIPPED = "skipped"


class PresentOutcome(Enum):
    """Whether the surface was presented or needs another paint."""

    PRESENTED = "presented"
    REPAINT_REQUESTED = "repaint_requested"
    SKIPPED = "skipped"


@dataclass(frozen=True, slots=True)
class NodeSnapshot:
    """A read-only snapshot of a mounted widget tree."""

    kind: str
    widget: Widget
    size: Size
    offset: Offset
    children: tuple[NodeSnapshot, ...] = ()

    @property
    def rect(self) -> Rect:
        return Rect(self.offset.x, self.offset.y, self.size.width, self.size.height)


@dataclass(slots=True)
class MutableCounters:
    """Mutable counters for builds, layout, paint, frames, and turns."""

    turns: int = 0
    frames: int = 0
    presents: int = 0
    layout_passes: int = 0
    paint_passes: int = 0
    builds: int = 0
    rebuilds: int = 0
    measure_calls: int = 0


class Runtime:
    """Manages a mounted widget tree and handles updates, layout, and paint."""

    def __init__(
        self,
        *,
        platform: Any,
        renderer: Any,
        text_measurer: Any,
        direction: Direction = Direction.LTR,
        viewport_width: float = 800.0,
        viewport_height: float = 600.0,
    ) -> None:
        self.platform = platform
        self.renderer = renderer
        self.text_measurer = text_measurer
        self.direction = direction
        self.viewport_size = Size(viewport_width, viewport_height)
        self._reconciler = Reconciler(on_dirty=self._apply_effects, on_build=self._record_build)
        self.counters = MutableCounters()
        self.build_log: list[str] = []
        self.current_display_list: tuple[Any, ...] = ()
        self.last_display_list: tuple[Any, ...] | None = None
        self._layout_dirty = False
        self._paint_dirty = False
        self._semantics_dirty = True
        self._dispatch_dirty = False
        self._semantics: SemanticsTree | None = None
        self._frame_requested = False
        self._frame_deadline: float | None = None
        self._frame_callback: Any = None
        self._last_frame_time: float | None = None

    @property
    def root(self) -> Node | None:
        """The retained root node, or None before mount."""
        return self._reconciler.root

    def mount(self, widget: Widget) -> None:
        """Create the root widget tree and schedule its first layout and paint."""
        require_ui_thread()
        if self.root is not None:
            raise RuntimeError("runtime already mounted")

        self._semantics_dirty = True

        try:
            root = self._reconciler.mount(widget)
            self._mark_layout(root)
            self._rebuild_semantics()
        except BaseException as error:
            self._reconciler.abort_mount(error)
            self._semantics = None
            self._semantics_dirty = True
            raise

    def unmount(self) -> None:
        """Remove the mounted tree and dispose its effects and state."""
        require_ui_thread()
        self._frame_requested = False
        self._frame_deadline = None
        self._frame_callback = None
        self._last_frame_time = None

        try:
            self._reconciler.unmount()
        finally:
            self._layout_dirty = False
            self._paint_dirty = False
            self._dispatch_dirty = False
            self._semantics_dirty = False
            self._semantics = None

    def _record_build(self, composite: Composite, rebuilt: bool) -> None:
        name = type(composite).__name__
        if rebuilt:
            self.counters.rebuilds += 1
            self.build_log.append(f"{name}:rebuild")
        else:
            self.counters.builds += 1
            self.build_log.append(f"{name}:build")

    def _apply_effects(self, effects: DirtyEffects) -> None:
        if effects.layout:
            self._mark_layout(self.root)
        elif effects.paint:
            self._mark_paint(self.root)

        if effects.semantics:
            self._mark_semantics(self.root)

        if effects.dispatch:
            self._mark_dispatch(self.root)

    # Dirty flags are global for this milestone; node arguments keep the call sites stable.
    def _mark_layout(self, _node: Node | None) -> None:
        self._layout_dirty = True
        self._paint_dirty = True
        self._semantics_dirty = True

    def _mark_paint(self, _node: Node | None) -> None:
        self._paint_dirty = True

    def _mark_semantics(self, _node: Node | None) -> None:
        self._semantics_dirty = True
        self._paint_dirty = True

    def _mark_dispatch(self, _node: Node | None) -> None:
        self._dispatch_dirty = True

    def set_viewport(self, width: float, height: float) -> None:
        require_ui_thread()
        size = Size(width, height)
        if size == self.viewport_size:
            return

        self.viewport_size = size
        if self.root is not None:
            self._mark_layout(self.root)

    def _record_measure(self) -> None:
        self.counters.measure_calls += 1

    def invalidate_paint(self) -> None:
        """Mark committed output paint-dirty without invalidating layout."""
        require_ui_thread()
        self._paint_dirty = True

    def layout(self) -> None:
        require_ui_thread()
        if self.root is None:
            return

        self.counters.layout_passes += 1
        constraints = BoxConstraints.tight(self.viewport_size.width, self.viewport_size.height)
        layout_pass = LayoutPass(
            text_measurer=self.text_measurer,
            direction=self.direction,
            record_measure=self._record_measure,
        )
        with layout_scope():
            layout_pass.layout(self.root, constraints)

        self._semantics_dirty = True

    def paint(self) -> tuple[Any, ...]:
        """Create and save a display list for the current layout."""
        require_ui_thread()
        self.counters.paint_passes += 1
        commands: list[Any] = []
        if self.root is not None:
            with paint_scope():
                self._paint_node(self.root, Offset(), commands)

        result = tuple(commands)
        self.current_display_list = result
        return result

    def _paint_node(self, node: Node, origin: Offset, commands: list[Any]) -> None:
        widget = node.widget
        if isinstance(widget, Box):
            style = widget.style
            if isinstance(style, SurfaceStyle) and style.fill is not None:
                rect = Rect(
                    origin.x,
                    origin.y,
                    node.size.width,
                    node.size.height,
                )
                radius = min(style.radius, min(rect.width, rect.height) / 2.0)
                commands.append(Fill(rect, radius, style.fill))

        for child in node.children:
            child_origin = Offset(
                origin.x + child.offset.x,
                origin.y + child.offset.y,
            )
            self._paint_node(child, child_origin, commands)

    def _now(self) -> float:
        monotonic = getattr(self.platform, "monotonic", None)

        return float(monotonic()) if callable(monotonic) else 0.0

    @staticmethod
    def _validate_deadline(deadline: float) -> float:
        if isinstance(deadline, bool) or not isinstance(deadline, (int, float)):
            raise TypeError("frame deadline must be a number or None")
        value = float(deadline)
        if not math.isfinite(value):
            raise ValueError("frame deadline must be finite")

        return value

    @property
    def nearest_deadline(self) -> float | None:
        require_ui_thread()
        return self._frame_deadline

    def request_frame(self) -> None:
        """Request one on-demand frame on the next turn."""
        require_ui_thread()
        self._frame_requested = True

    def schedule_frame(self, deadline: float | None) -> None:
        """Schedule the next frame deadline on the backend monotonic clock."""
        require_ui_thread()
        self._frame_deadline = None if deadline is None else self._validate_deadline(deadline)

    def set_frame_callback(self, callback: Any) -> None:
        """Register at most one frame callback invoked before the reactive flush."""
        require_ui_thread()
        if callback is not None and not callable(callback):
            raise TypeError("frame callback must be callable or None")
        self._frame_callback = callback

    def frame_due(self) -> bool:
        require_ui_thread()
        if self._layout_dirty or self._paint_dirty or has_pending_effects():
            return True
        if self._frame_requested:
            return True
        return self._frame_deadline is not None and self._now() >= self._frame_deadline

    def commit_boundary(self) -> None:
        """Apply queued signal changes at an event or callback boundary."""
        require_ui_thread()
        flush_effects()
        self._flush_mounts()

        if self._semantics_dirty:
            self._rebuild_semantics()

    def _flush_mounts(self) -> None:
        try:
            self._reconciler.flush_mounts()
        except BaseException as error:
            self._reconciler.abort_mount(error)
            raise

    def _advance_frame_clock(self) -> None:
        now = self._now()
        callback = self._frame_callback
        if callback is not None:
            last = self._last_frame_time
            delta = 0.0 if last is None else max(0.0, now - last)
            self._last_frame_time = now
            next_deadline = callback(now, delta)
            self._frame_deadline = (
                None if next_deadline is None else self._validate_deadline(next_deadline)
            )
        elif self._frame_deadline is not None and now >= self._frame_deadline:
            self._frame_deadline = None

    def _paint_and_present(self) -> None:
        if not self._paint_dirty:
            return

        display_list = self.paint()
        if self.renderer.render(display_list) == RenderOutcome.SKIPPED:
            self._paint_dirty = True
            return

        present_outcome = self.renderer.present()
        self.counters.frames += 1
        self.last_display_list = display_list
        if present_outcome == PresentOutcome.PRESENTED:
            self.counters.presents += 1
            self._paint_dirty = False
        elif present_outcome in (
            PresentOutcome.REPAINT_REQUESTED,
            PresentOutcome.SKIPPED,
        ):
            self._paint_dirty = True
        else:
            self._paint_dirty = False

    def run_frame(self) -> bool:
        """Lay out and paint if needed, and return whether a frame was rendered.

        If the renderer skips or asks for another paint, keep the paint work
        pending so the next turn retries.
        """
        require_ui_thread()
        requested = self._frame_requested
        self._frame_requested = False
        self._advance_frame_clock()

        flush_effects()
        self._flush_mounts()
        if requested and self.root is not None:
            self._paint_dirty = True

        if not (self._layout_dirty or self._paint_dirty):
            if self._semantics_dirty:
                self._rebuild_semantics()
            return False

        if self._layout_dirty:
            self.layout()
            self._layout_dirty = False
            self._paint_dirty = True
        if self._semantics_dirty:
            self._rebuild_semantics()

        self._paint_and_present()
        return True

    def release(self) -> None:
        """Drop references to injected engines after teardown completes."""
        require_ui_thread()
        self.platform = None
        self.renderer = None
        self.text_measurer = None

    def node_snapshot(self) -> NodeSnapshot | None:
        """Return a read-only snapshot of the mounted tree, or None before mount."""
        require_ui_thread()
        if self.root is None:
            return None

        return self._snapshot_node(self.root)

    def semantics_snapshot(self) -> SemanticsTree | None:
        """Return a read-only snapshot of the semantics tree."""
        require_ui_thread()
        if self.root is None:
            return None

        if self._semantics_dirty:
            self._rebuild_semantics()

        return self._semantics

    def _rebuild_semantics(self) -> None:
        if self.root is None:
            self._semantics = None
        else:
            self._semantics = SemanticsTree(root=self._build_semantics_node(self.root))

        self._semantics_dirty = False

    def _build_semantics_node(self, node: Node) -> SemanticsNode:
        widget = node.widget
        semantics = widget.semantics
        if semantics is None:
            semantics = widget._derived_semantics()

        rect = Rect(node.offset.x, node.offset.y, node.size.width, node.size.height)

        if semantics is not None:
            return SemanticsNode(
                role=semantics.role,
                label=semantics.label,
                value=semantics.value,
                hint=semantics.hint,
                enabled=semantics.enabled,
                selected=semantics.selected,
                rect=rect,
                children=(),
            )

        return SemanticsNode(
            rect=rect,
            children=tuple(self._build_semantics_node(child) for child in node.children),
        )

    def _snapshot_node(self, node: Node) -> NodeSnapshot:
        if isinstance(node.widget, Composite):
            kind = "composite"
        elif isinstance(node.widget, Layout):
            kind = "layout"
        else:
            kind = "leaf"

        return NodeSnapshot(
            kind=kind,
            widget=node.widget,
            size=node.size,
            offset=node.offset,
            children=tuple(self._snapshot_node(child) for child in node.children),
        )
