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

from typing import Any

from .._internal import (
    LazyImageStore,
    flush_effects,
    has_pending_effects,
    layout_scope,
    paint_scope,
    require_ui_thread,
)
from ..geometry import BoxConstraints, Direction, Rect, Size
from ..reactive import Signal, untrack
from ..rendering import PresentOutcome, RenderOutcome
from ..semantics import SemanticsNode, SemanticsTree
from ..theme import ThemeData
from ..widgets import Composite, Layout, Widget
from ._layout import LayoutPass, mark_layout_dirty
from ._paint import PaintPass, invalidate_paint_caches
from ._reconcile import DirtyEffects, Node, Reconciler, theme_provider
from ._scheduling import FrameCallback, FrameScheduling
from .snapshots import MutableCounters, NodeSnapshot


def resolve_theme(theme: ThemeData | Signal[ThemeData] | None) -> ThemeData | Signal[ThemeData]:
    """Resolve and validate an App or Runtime theme option."""
    if theme is None:
        return ThemeData.light()
    if isinstance(theme, ThemeData):
        return theme
    if isinstance(theme, Signal):
        if not isinstance(untrack(lambda: theme.value), ThemeData):
            raise TypeError("theme Signal must hold ThemeData")
        return theme
    raise TypeError("theme must be ThemeData or Signal[ThemeData]")


class Runtime:
    """Manages a mounted widget tree and handles updates, layout, and paint.

    ``image_store`` decodes the sources of ``Image`` widgets. A renderer draws
    only the handles of its own store, so pass that store to share it. By
    default the runtime creates one on first use.
    """

    def __init__(
        self,
        *,
        platform: Any,
        renderer: Any,
        text_measurer: Any,
        direction: Direction = Direction.LTR,
        viewport_width: float = 800.0,
        viewport_height: float = 600.0,
        theme: ThemeData | Signal[ThemeData] | None = None,
        image_store: Any = None,
    ) -> None:
        self.platform = platform
        self.renderer = renderer
        self.text_measurer = text_measurer
        self.image_store: Any = LazyImageStore() if image_store is None else image_store
        self.direction = direction
        self.viewport_size = Size(viewport_width, viewport_height)

        self.theme: ThemeData | Signal[ThemeData] = resolve_theme(theme)

        self._reconciler = Reconciler(
            on_dirty=self._apply_effects,
            on_build=self._record_build,
            root_theme=theme_provider(self.theme),
        )
        self.counters = MutableCounters()
        self.current_display_list: tuple[Any, ...] = ()
        self.last_display_list: tuple[Any, ...] | None = None
        self._layout_dirty = False
        self._paint_dirty = False
        self._semantics_dirty = True
        self._semantics: SemanticsTree | None = None
        self._scheduling = FrameScheduling(self._now)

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
        self._scheduling.reset()

        try:
            self._reconciler.unmount()
        finally:
            self._layout_dirty = False
            self._paint_dirty = False
            self._semantics_dirty = False
            self._semantics = None

    def _apply_effects(self, effects: DirtyEffects, node: Node | None = None) -> None:
        if effects.layout:
            self._mark_layout(node, axes=effects.layout_axes)

        elif effects.paint:
            self._mark_paint(node)

        if effects.semantics:
            self._mark_semantics()

    def _mark_layout(self, node: Node | None, *, axes: int = 3) -> None:
        target = node if node is not None else self.root

        if target is not None:
            mark_layout_dirty(target, axes)
            self._invalidate_paint_caches(target)

        self._layout_dirty = True
        self._paint_dirty = True
        self._semantics_dirty = True

    def _record_build(self, composite: Composite, rebuilt: bool) -> None:
        if rebuilt:
            self.counters.rebuilds += 1
        else:
            self.counters.builds += 1

    def _record_paint_node(self) -> None:
        self.counters.paint_nodes += 1

    def _mark_paint(self, node: Node | None) -> None:
        self._paint_dirty = True
        self._invalidate_paint_caches(node)

    def _invalidate_paint_caches(self, node: Node | None) -> None:
        invalidate_paint_caches(node)

    def _mark_semantics(self) -> None:
        self._semantics_dirty = True
        self._paint_dirty = True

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
            image_store=self.image_store,
        )
        with layout_scope():
            layout_pass.layout(self.root, constraints)

        self._semantics_dirty = True

    def paint(self) -> tuple[Any, ...]:
        """Create and save a display list for the current layout."""
        require_ui_thread()
        self.counters.paint_passes += 1
        result: tuple[Any, ...] = ()
        if self.root is not None:
            paint_pass = PaintPass(
                counters=self.counters,
                record_paint_node=self._record_paint_node,
            )
            with paint_scope():
                result = paint_pass.paint(self.root)

        self.current_display_list = result
        return result

    def _now(self) -> float:
        monotonic = getattr(self.platform, "monotonic", None)

        return float(monotonic()) if callable(monotonic) else 0.0

    @property
    def nearest_deadline(self) -> float | None:
        require_ui_thread()
        return self._scheduling.nearest_deadline

    def request_frame(self) -> None:
        """Request one on-demand frame on the next turn."""
        require_ui_thread()
        self._scheduling.request_frame()

    def schedule_frame(self, deadline: float | None) -> None:
        """Schedule the next frame deadline on the backend monotonic clock."""
        require_ui_thread()
        self._scheduling.schedule_frame(deadline)

    def set_frame_callback(self, callback: FrameCallback | None) -> None:
        """Register at most one frame callback invoked before the reactive flush."""
        require_ui_thread()
        self._scheduling.set_frame_callback(callback)

    def frame_due(self) -> bool:
        require_ui_thread()
        work_pending = self._layout_dirty or self._paint_dirty or has_pending_effects()
        return self._scheduling.is_due(work_pending=work_pending)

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
        requested = self._scheduling.take_requested()
        self._scheduling.advance()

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
        self.image_store = None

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
