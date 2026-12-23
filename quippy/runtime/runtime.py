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

from collections.abc import Callable
from typing import Any

from .._internal import (
    flush_effects,
    has_pending_effects,
    layout_scope,
    paint_scope,
    require_ui_thread,
)
from ..geometry import BoxConstraints, Direction, Offset, Rect, Size
from ..reactive import Signal, untrack
from ..rendering import (
    DropShadow,
    Fill,
    GlyphRun,
    PaintState,
    PresentOutcome,
    RenderOutcome,
    UniformBorder,
)
from ..semantics import SemanticsNode, SemanticsTree
from ..style import SurfaceStyle, TextStyle
from ..theme import ThemeData
from ..widgets import (
    Box,
    Clip,
    Composite,
    Layout,
    Modifier,
    Opacity,
    RepaintBoundary,
    Text,
    TextOverflow,
    Transform,
    Widget,
)
from ._layout import LayoutPass, mark_layout_dirty
from ._reconcile import (
    DirtyEffects,
    Node,
    Reconciler,
    _BoundaryFragment,
    _BoundaryPart,
    _CommandPart,
)
from ._scheduling import FrameCallback, FrameScheduling
from .snapshots import MutableCounters, NodeSnapshot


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
        theme: ThemeData | Signal[ThemeData] | None = None,
    ) -> None:
        self.platform = platform
        self.renderer = renderer
        self.text_measurer = text_measurer
        self.direction = direction
        self.viewport_size = Size(viewport_width, viewport_height)

        resolved_theme: ThemeData | Signal[ThemeData]

        if theme is None:
            resolved_theme = ThemeData.light()
        elif isinstance(theme, ThemeData):
            resolved_theme = theme
        elif isinstance(theme, Signal):
            if not isinstance(untrack(lambda: theme.value), ThemeData):
                raise TypeError("theme Signal must hold ThemeData")

            resolved_theme = theme
        else:
            raise TypeError("theme must be ThemeData or Signal[ThemeData]")

        self.theme: ThemeData | Signal[ThemeData] = resolved_theme

        self._reconciler = Reconciler(
            on_dirty=self._apply_effects,
            on_build=self._record_build,
            root_theme=self._theme_provider(),
        )
        self.counters = MutableCounters()
        self.build_log: list[str] = []
        self.current_display_list: tuple[Any, ...] = ()
        self.last_display_list: tuple[Any, ...] | None = None
        self._layout_dirty = False
        self._paint_dirty = False
        self._semantics_dirty = True
        self._dispatch_dirty = False
        self._semantics: SemanticsTree | None = None
        self._scheduling = FrameScheduling(self._now)

    def _theme_provider(self) -> Callable[[], object]:
        source = self.theme

        if isinstance(source, Signal):

            def read_signal() -> object:
                return source.value

            return read_signal

        def read_static() -> object:
            return source

        return read_static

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
            self._dispatch_dirty = False
            self._semantics_dirty = False
            self._semantics = None

    def _apply_effects(self, effects: DirtyEffects, node: Node | None = None) -> None:
        if effects.layout:
            self._mark_layout(node, axes=effects.layout_axes)

        elif effects.paint:
            self._mark_paint(node)

        if effects.semantics:
            self._mark_semantics(node)

        if effects.dispatch:
            self._mark_dispatch(node)

    def _mark_layout(self, node: Node | None, *, axes: int = 3) -> None:
        target = node if node is not None else self.root

        if target is not None:
            mark_layout_dirty(target, axes)
            self._invalidate_paint_caches(target)

        self._layout_dirty = True
        self._paint_dirty = True
        self._semantics_dirty = True

    def _record_build(self, composite: Composite, rebuilt: bool) -> None:
        name = type(composite).__name__

        if rebuilt:
            self.counters.rebuilds += 1
            self.build_log.append(f"{name}:rebuild")

        else:
            self.counters.builds += 1
            self.build_log.append(f"{name}:build")

    def _mark_paint(self, node: Node | None) -> None:
        self._paint_dirty = True
        self._invalidate_paint_caches(node)

    def _invalidate_paint_caches(self, node: Node | None) -> None:
        current = node

        while current is not None:
            if current.paint_caches:
                current.paint_caches.clear()
            if any(isinstance(modifier, RepaintBoundary) for modifier in current.widget.modifiers):
                return
            current = current.parent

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
                self._paint_node(self.root, PaintState(), Offset(), commands)

        result = tuple(commands)
        self.current_display_list = result
        return result

    def _node_rect(self, node: Node, frame_offset: Offset) -> Rect:
        return Rect(
            node.offset.x - frame_offset.x,
            node.offset.y - frame_offset.y,
            node.size.width,
            node.size.height,
        )

    def _paint_node(
        self,
        node: Node,
        state: PaintState,
        frame_offset: Offset,
        commands: list[Any],
        collected: dict[Node, PaintState] | None = None,
        parts: list[_CommandPart | _BoundaryPart] | None = None,
    ) -> None:
        self.counters.paint_nodes += 1
        self._paint_node_body(node, 0, state, frame_offset, commands, collected, parts)

    def _record_paint_state(
        self,
        node: Node,
        state: PaintState,
        collected: dict[Node, PaintState] | None,
    ) -> None:
        if collected is not None:
            collected[node] = state
        else:
            node.committed_transform = state.transform
            node.committed_clip = state.clip
            node.committed_opacity = state.opacity

    def _paint_node_body(
        self,
        node: Node,
        start_index: int,
        state: PaintState,
        frame_offset: Offset,
        commands: list[Any],
        collected: dict[Node, PaintState] | None = None,
        parts: list[_CommandPart | _BoundaryPart] | None = None,
    ) -> None:
        modifiers = tuple(
            modifier for modifier in node.widget.modifiers if isinstance(modifier, Modifier)
        )

        for index in range(start_index, len(modifiers)):
            modifier = modifiers[index]

            if isinstance(modifier, RepaintBoundary):
                if parts is not None:
                    parts.append(_BoundaryPart(node, index, state, frame_offset))
                else:
                    self._emit_boundary(
                        node,
                        index,
                        state,
                        frame_offset,
                        commands,
                        collected,
                    )
                return

            if isinstance(modifier, Opacity):
                state = state.apply_opacity(modifier.opacity)

            elif isinstance(modifier, Transform):
                matrix = self._transform_matrix(modifier, self._node_rect(node, frame_offset))
                state = state.apply_transform(*matrix)

            elif isinstance(modifier, Clip):
                state = state.apply_clip(self._node_rect(node, frame_offset))

        self._record_paint_state(node, state, collected)

        self._paint_own_widget(node, state, frame_offset, commands, parts)

        for child in node.children:
            self._paint_node(child, state, frame_offset, commands, collected, parts)

    def _transform_matrix(
        self,
        modifier: Transform,
        rect: Rect,
    ) -> tuple[float, float, float, float]:
        scale_x, scale_y = modifier.scale
        effective_x = modifier.translation.x + modifier.translation_fraction.x * rect.width
        effective_y = modifier.translation.y + modifier.translation_fraction.y * rect.height
        origin_x = rect.x + (modifier.origin.x + 1.0) / 2.0 * rect.width
        origin_y = rect.y + (modifier.origin.y + 1.0) / 2.0 * rect.height
        return (
            scale_x,
            scale_y,
            origin_x * (1.0 - scale_x) + effective_x,
            origin_y * (1.0 - scale_y) + effective_y,
        )

    def _emit_boundary(
        self,
        node: Node,
        index: int,
        state: PaintState,
        frame_offset: Offset,
        commands: list[Any],
        collected: dict[Node, PaintState] | None,
    ) -> None:
        fragment = self._boundary_fragment(node, index)
        delta = Offset(node.offset.x - frame_offset.x, node.offset.y - frame_offset.y)
        self._emit_fragment(fragment, state, delta, commands, collected)

    def _boundary_fragment(self, node: Node, index: int) -> _BoundaryFragment:
        signature = self._boundary_signature(node)
        cache = node.paint_caches.get(index)

        if cache is not None and cache.signature == signature:
            self.counters.repaint_boundary_reuses += 1
            return cache

        self.counters.repaint_boundary_rebuilds += 1
        parts: list[_CommandPart | _BoundaryPart] = []
        local_states: dict[Node, PaintState] = {}
        self._paint_node_body(
            node,
            index + 1,
            PaintState(),
            node.offset,
            [],
            local_states,
            parts,
        )
        fragment = _BoundaryFragment(tuple(parts), signature, tuple(local_states.items()))
        node.paint_caches[index] = fragment
        return fragment

    def _emit_fragment(
        self,
        fragment: _BoundaryFragment,
        state: PaintState,
        delta: Offset,
        commands: list[Any],
        collected: dict[Node, PaintState] | None,
    ) -> None:
        for child_node, child_state in fragment.states:
            mapped_state = state.map_child_state(child_state, delta)
            self._record_paint_state(child_node, mapped_state, collected)

        for part in fragment.parts:
            if isinstance(part, _CommandPart):
                commands.append(state.flatten_command(part.command, delta=delta))
                continue

            nested_commands: list[Any] = []
            nested_states: dict[Node, PaintState] = {}
            self._emit_boundary(
                part.node,
                part.index,
                part.state,
                part.frame_offset,
                nested_commands,
                nested_states,
            )
            for command in nested_commands:
                commands.append(state.flatten_command(command, delta=delta))
            for child_node, child_state in nested_states.items():
                mapped_state = state.map_child_state(child_state, delta)
                self._record_paint_state(child_node, mapped_state, collected)

    def _boundary_signature(self, node: Node) -> tuple[Any, ...]:
        base = node.offset
        entries: list[tuple[Any, ...]] = []

        def walk(current: Node) -> None:
            entries.append(
                (
                    id(current),
                    current.offset.x - base.x,
                    current.offset.y - base.y,
                    current.size.width,
                    current.size.height,
                )
            )
            for child in current.children:
                walk(child)

        walk(node)
        return tuple(entries)

    def _emit_primitive(
        self,
        commands: list[Any],
        parts: list[_CommandPart | _BoundaryPart] | None,
        command: Any,
    ) -> None:
        if parts is not None:
            parts.append(_CommandPart(command))
        else:
            commands.append(command)

    def _paint_own_widget(
        self,
        node: Node,
        state: PaintState,
        frame_offset: Offset,
        commands: list[Any],
        parts: list[_CommandPart | _BoundaryPart] | None = None,
    ) -> None:
        widget = node.widget

        if isinstance(widget, Box):
            style = widget.style

            if isinstance(style, SurfaceStyle):
                rect = self._node_rect(node, frame_offset)
                radius = min(style.radius, min(rect.width, rect.height) / 2.0)

                if style.shadow is not None and style.shadow.color.a > 0.0:
                    command = state.apply_opacity(style.shadow.color.a).flatten_command(
                        DropShadow(
                            rect,
                            radius,
                            style.shadow.offset,
                            style.shadow.blur,
                            style.shadow.color,
                        )
                    )
                    self._emit_primitive(commands, parts, command)

                if style.fill is not None and style.fill.a > 0.0:
                    command = state.apply_opacity(style.fill.a).flatten_command(
                        Fill(rect, radius, style.fill)
                    )
                    self._emit_primitive(commands, parts, command)

                if style.border is not None and style.border.color.a > 0.0:
                    command = state.apply_opacity(style.border.color.a).flatten_command(
                        UniformBorder(
                            rect,
                            radius,
                            style.border.width,
                            style.border.color,
                        )
                    )
                    self._emit_primitive(commands, parts, command)

        elif isinstance(widget, Text):
            style = widget.style

            if not isinstance(style, TextStyle) or style.color is None or style.font is None:
                raise TypeError("Text requires a complete TextStyle")

            paragraph = node.shaped_paragraph

            if paragraph is None:
                raise RuntimeError("Text node has no shaped paragraph; layout must run first")

            clip = None

            if widget.overflow is TextOverflow.CLIP and widget.max_lines is not None:
                clip = self._node_rect(node, frame_offset)
                line_box_height = getattr(paragraph, "line_box_height", None)

                if not isinstance(line_box_height, (int, float)) or isinstance(
                    line_box_height, bool
                ):
                    line_box_height = widget.max_lines * style.font.size * style.font.line_height

                clip = Rect(
                    clip.x,
                    clip.y,
                    clip.width,
                    min(clip.height, max(float(line_box_height), 0.0)),
                )

            origin = Offset(node.offset.x - frame_offset.x, node.offset.y - frame_offset.y)
            command = state.apply_opacity(style.color.a).flatten_command(
                GlyphRun(
                    paragraph=paragraph,
                    origin=origin,
                    color=style.color,
                    clip=clip,
                )
            )

            self._emit_primitive(commands, parts, command)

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
