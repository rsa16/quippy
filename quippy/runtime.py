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

import dataclasses
import math
from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable

from .geometry import BoxConstraints, Direction, LayoutError, Offset, Rect, Size
from .paint import Fill
from .reactive import (
    Effect,
    _assert_ui_thread,
    build_scope,
    flush_effects,
    has_pending_effects,
    hook_scope,
    layout_scope,
    paint_scope,
    values_equal,
)
from .semantics import SemanticsNode, SemanticsTree
from .style import Style, SurfaceStyle
from .widget import Box, Composite, Layout, Leaf, MeasureContext, State, Widget, consume_composition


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
    turns: int = 0
    frames: int = 0
    presents: int = 0
    layout_passes: int = 0
    paint_passes: int = 0
    builds: int = 0
    rebuilds: int = 0
    measure_calls: int = 0


class _Node:
    __slots__ = (
        "widget",
        "parent",
        "children",
        "state",
        "composition_effect",
        "size",
        "offset",
        "constraints",
        "_composed_once",
        "mounted",
        "disposed",
    )

    def __init__(self, widget: Widget, parent: _Node | None) -> None:
        self.widget = widget
        self.parent = parent
        self.children: list[_Node] = []
        self.state: State | None = None
        self.composition_effect: Effect | None = None
        self.size = Size()
        self.offset = Offset()
        self.constraints = BoxConstraints()
        self._composed_once = False
        self.mounted = False
        self.disposed = False


_BASE_FIELDS = ("modifiers", "behaviors", "style", "hit_slop", "semantics")


def _fields_equal(old: Any, new: Any, *, exclude: tuple[str, ...] = ()) -> bool:
    if not dataclasses.is_dataclass(new):
        return True

    for item in dataclasses.fields(new):
        if item.name in exclude:
            continue
        if not values_equal(getattr(old, item.name), getattr(new, item.name)):
            return False

    return True


def _append_error(primary: BaseException | None, error: BaseException) -> BaseException:
    if primary is None:
        return error

    if hasattr(primary, "add_note"):
        primary.add_note(f"additional teardown error: {error!r}")

    return primary


class _ErrorCollector:
    """Run cleanup steps in order while preserving every failure."""

    __slots__ = ("first",)

    def __init__(self) -> None:
        self.first: BaseException | None = None

    def attempt(self, action: Callable[[], Any]) -> None:
        try:
            action()
        except BaseException as error:
            self.first = _append_error(self.first, error)

    def raise_if_any(self) -> None:
        if self.first is not None:
            raise self.first


def _cleanup_with_note(error: BaseException, cleanup: Callable[[], Any]) -> None:
    try:
        cleanup()
    except BaseException as cleanup_error:
        if hasattr(error, "add_note"):
            error.add_note(f"teardown error: {cleanup_error!r}")


def _style_measure_projection(style: Any) -> Any:
    if isinstance(style, Style):
        return style.measure_projection()

    return None


def _change_flags(
    old: Any,
    new: Any,
    *,
    include: tuple[str, ...] | None = None,
    exclude: tuple[str, ...] = (),
) -> tuple[bool, bool, bool, bool]:
    """Return which parts need layout, paint, semantics, or dispatch work."""
    if not dataclasses.is_dataclass(new):
        return False, False, False, False

    layout = False
    paint = False
    semantics = False
    dispatch = False
    included = None if include is None else set(include)

    for item in dataclasses.fields(new):
        if included is not None and item.name not in included:
            continue

        if item.name in exclude:
            continue

        old_value = getattr(old, item.name)
        new_value = getattr(new, item.name)

        if values_equal(old_value, new_value):
            continue

        if item.name == "semantics":
            semantics = True
            paint = True
        elif item.name in ("behaviors", "hit_slop"):
            dispatch = True
        elif item.name == "style":
            paint = True
            if not values_equal(
                _style_measure_projection(old_value),
                _style_measure_projection(new_value),
            ):
                layout = True
        else:
            layout = True
            paint = True

    return layout, paint, semantics, dispatch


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
        self.root: _Node | None = None
        self.counters = MutableCounters()
        self.build_log: list[str] = []
        self.current_display_list: tuple[Any, ...] = ()
        self.last_display_list: tuple[Any, ...] | None = None
        self._layout_dirty = False
        self._paint_dirty = False
        self._semantics_dirty = True
        self._dispatch_dirty = False
        self._pending_mounts: list[_Node] = []
        self._semantics: SemanticsTree | None = None
        self._frame_requested = False
        self._frame_deadline: float | None = None
        self._frame_callback: Any = None
        self._last_frame_time: float | None = None

    def mount(self, widget: Widget) -> None:
        """Create the root widget tree and schedule its first layout and paint."""
        _assert_ui_thread()
        if self.root is not None:
            raise RuntimeError("runtime already mounted")

        self._semantics_dirty = True

        try:
            root = self._instantiate(widget, None)
            self.root = root
            self._flush_mounts()
            self._mark_layout(root)
            self._rebuild_semantics()
        except BaseException as error:
            target = self.root
            self.root = None
            self._pending_mounts.clear()
            if target is not None:
                _cleanup_with_note(error, lambda: self._unmount_subtree(target))
            self._semantics = None
            self._semantics_dirty = True
            raise

    def unmount(self) -> None:
        """Remove the mounted tree and dispose its effects and state."""
        _assert_ui_thread()
        root = self.root
        self._pending_mounts.clear()
        self._frame_requested = False
        self._frame_deadline = None
        self._frame_callback = None
        self._last_frame_time = None

        try:
            if root is not None:
                self._unmount_subtree(root)
        finally:
            self.root = None
            self._layout_dirty = False
            self._paint_dirty = False
            self._dispatch_dirty = False
            self._semantics_dirty = False
            self._semantics = None

    def _dispose_subtree(self, node: _Node) -> None:
        if node.disposed:
            return

        node.disposed = True
        children = tuple(node.children)
        node.children.clear()
        node.parent = None
        effect = node.composition_effect
        node.composition_effect = None
        state = node.state
        node.state = None

        collector = _ErrorCollector()

        for child in children:
            collector.attempt(lambda: self._dispose_subtree(child))

        if effect is not None:
            collector.attempt(effect.dispose)

        if state is not None:
            collector.attempt(state.dispose)

        collector.raise_if_any()

    def _unmount_subtree(self, node: _Node) -> None:
        """Run unmount hooks from the leaves up, then detach and dispose the subtree."""
        collector = _ErrorCollector()

        def run_hooks(current: _Node) -> None:
            if current.disposed:
                return

            for child in tuple(current.children):
                run_hooks(child)

            if isinstance(current.widget, Composite) and current.mounted:
                widget = current.widget

                def run_unmount_hook() -> None:
                    with hook_scope():
                        widget.on_unmount()

                collector.attempt(run_unmount_hook)

        run_hooks(node)

        collector.attempt(lambda: self._dispose_subtree(node))

        collector.raise_if_any()

    def _flush_mounts(self) -> None:
        if not self._pending_mounts:
            return

        pending = self._pending_mounts
        self._pending_mounts = []

        for node in pending:
            if node.disposed or node.mounted:
                continue

            if isinstance(node.widget, Composite):
                node.mounted = True
                with hook_scope():
                    node.widget.on_mount()

    def _instantiate(self, widget: Widget, parent: _Node | None) -> _Node:
        if not isinstance(widget, Widget):
            raise TypeError("widget tree nodes must be Widget instances")

        node = _Node(widget, parent)

        try:
            if isinstance(widget, Composite):
                self._pending_mounts.append(node)
                state = widget.create_state()
                if not isinstance(state, State):
                    raise TypeError("Composite.create_state() must return a State")

                node.state = state

                def run_composition() -> None:
                    first = not node._composed_once

                    with build_scope():
                        new_root = consume_composition(node.widget, state)

                        if first:
                            child = self._instantiate(new_root, node)
                            node.children.append(child)
                            self.counters.builds += 1
                            self.build_log.append(f"{type(node.widget).__name__}:build")
                        else:
                            old_child = node.children[0]
                            new_child = self._reconcile(old_child, new_root)
                            node.children[0] = new_child
                            self.counters.rebuilds += 1
                            self.build_log.append(f"{type(node.widget).__name__}:rebuild")

                        node._composed_once = True

                node.composition_effect = Effect(run_composition)

            elif isinstance(widget, Layout):
                for child_widget in widget.children:
                    node.children.append(self._instantiate(child_widget, node))
        except BaseException as error:
            _cleanup_with_note(error, lambda: self._dispose_subtree(node))
            raise

        return node

    def _reconcile(self, node: _Node, new_widget: Widget) -> _Node:
        old_widget = node.widget
        if type(old_widget) is not type(new_widget):
            parent = node.parent
            self._unmount_subtree(node)
            replacement = self._instantiate(new_widget, parent)
            self._mark_layout(replacement)
            return replacement

        if old_widget is new_widget:
            return node

        if isinstance(new_widget, Composite):
            assert isinstance(old_widget, Composite)
            prop_changed = not _fields_equal(old_widget, new_widget, exclude=_BASE_FIELDS)
            flags = _change_flags(old_widget, new_widget, include=_BASE_FIELDS)
            base_changed = any(flags)

            if not prop_changed and not base_changed:
                return node

            node.widget = new_widget

            if prop_changed:
                with hook_scope():
                    new_widget.on_update(old_widget)

            self._apply_change_flags(node, flags)

            if prop_changed:
                assert node.composition_effect is not None
                node.composition_effect.run()

            return node

        if isinstance(new_widget, Layout):
            assert isinstance(old_widget, Layout)
            flags = _change_flags(old_widget, new_widget, exclude=("children",))
            node.widget = new_widget
            self._apply_change_flags(node, flags)

            old_count = len(node.children)
            new_children = new_widget.children
            new_count = len(new_children)
            common = min(old_count, new_count)

            for index in range(common):
                child = self._reconcile(node.children[index], new_children[index])
                node.children[index] = child

            if old_count > new_count:
                collector = _ErrorCollector()

                for child in node.children[new_count:]:
                    collector.attempt(lambda: self._unmount_subtree(child))

                del node.children[new_count:]
                self._mark_layout(node)

                collector.raise_if_any()
            elif new_count > old_count:
                for child_widget in new_children[old_count:]:
                    node.children.append(self._instantiate(child_widget, node))

                self._mark_layout(node)

            return node

        assert isinstance(new_widget, Leaf)
        assert isinstance(old_widget, Leaf)
        flags = _change_flags(old_widget, new_widget)
        node.widget = new_widget
        self._apply_change_flags(node, flags)

        return node

    def _apply_change_flags(self, node: _Node, flags: tuple[bool, bool, bool, bool]) -> None:
        layout_changed, paint_changed, semantics_changed, dispatch_changed = flags

        if layout_changed:
            self._mark_layout(node)
        elif paint_changed:
            self._mark_paint(node)

        if semantics_changed:
            self._mark_semantics(node)

        if dispatch_changed:
            self._mark_dispatch(node)

    # Dirty flags are global for this milestone; node arguments keep the call sites stable.
    def _mark_layout(self, _node: _Node) -> None:
        self._layout_dirty = True
        self._paint_dirty = True
        self._semantics_dirty = True

    def _mark_paint(self, _node: _Node) -> None:
        self._paint_dirty = True

    def _mark_semantics(self, _node: _Node) -> None:
        self._semantics_dirty = True
        self._paint_dirty = True

    def _mark_dispatch(self, _node: _Node) -> None:
        self._dispatch_dirty = True

    def set_viewport(self, width: float, height: float) -> None:
        _assert_ui_thread()
        size = Size(width, height)
        if size == self.viewport_size:
            return

        self.viewport_size = size
        if self.root is not None:
            self._mark_layout(self.root)

    def _measure_node(self, node: _Node, constraints: BoxConstraints) -> Size:
        node.constraints = constraints
        if isinstance(node.widget, Composite):
            if not node.children:
                raise LayoutError("Composite node has no composed child")

            child = node.children[0]
            child.offset = Offset()
            size = self._measure_node(child, constraints)
            node.size = size
            return size

        self.counters.measure_calls += 1
        ctx = MeasureContext(
            self,
            node,
            constraints,
            text_measurer=self.text_measurer,
            direction=self.direction,
        )
        if isinstance(node.widget, Layout):
            size = node.widget.measure_policy(ctx)

            if not isinstance(size, Size):
                raise LayoutError("Layout.measure_policy must return a Size")

            for child in node.children:
                key = id(child)

                if key not in ctx._measured:
                    raise LayoutError("Layout left a child unmeasured")

                if key not in ctx._placed:
                    raise LayoutError("Layout left a child unplaced")

        else:
            assert isinstance(node.widget, Leaf)
            size = node.widget.measure(ctx)

            if not isinstance(size, Size):
                raise LayoutError("Leaf.measure must return a Size")

        node.size = size
        return size

    def invalidate_paint(self) -> None:
        """Mark committed output paint-dirty without invalidating layout."""
        _assert_ui_thread()
        self._paint_dirty = True

    def layout(self) -> None:
        _assert_ui_thread()
        if self.root is None:
            return

        self.counters.layout_passes += 1
        constraints = BoxConstraints.tight(self.viewport_size.width, self.viewport_size.height)
        self.root.offset = Offset()
        with layout_scope():
            self._measure_node(self.root, constraints)

        self._semantics_dirty = True

    # Intrinsics fall back to the last measured size until layout protocols need true queries.
    def _intrinsic_width(self, node: _Node, height: float, *, minimum: bool) -> float:
        return node.size.width

    def _intrinsic_height(self, node: _Node, width: float, *, minimum: bool) -> float:
        return node.size.height

    def paint(self) -> tuple[Any, ...]:
        """Create and save a display list for the current layout."""
        _assert_ui_thread()
        self.counters.paint_passes += 1
        commands: list[Any] = []
        if self.root is not None:
            with paint_scope():
                self._paint_node(self.root, Offset(), commands)

        result = tuple(commands)
        self.current_display_list = result
        return result

    def _paint_node(self, node: _Node, origin: Offset, commands: list[Any]) -> None:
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
        _assert_ui_thread()
        return self._frame_deadline

    def request_frame(self) -> None:
        """Request one on-demand frame on the next turn."""
        _assert_ui_thread()
        self._frame_requested = True

    def schedule_frame(self, deadline: float | None) -> None:
        """Schedule the next frame deadline on the backend monotonic clock."""
        _assert_ui_thread()
        self._frame_deadline = None if deadline is None else self._validate_deadline(deadline)

    def set_frame_callback(self, callback: Any) -> None:
        """Register at most one frame callback invoked before the reactive flush."""
        _assert_ui_thread()
        if callback is not None and not callable(callback):
            raise TypeError("frame callback must be callable or None")
        self._frame_callback = callback

    def frame_due(self) -> bool:
        _assert_ui_thread()
        if self._layout_dirty or self._paint_dirty or has_pending_effects():
            return True
        if self._frame_requested:
            return True
        if self._frame_deadline is not None and self._now() >= self._frame_deadline:
            return True
        return False

    def commit_boundary(self) -> None:
        """Apply queued signal changes at an event or callback boundary."""
        _assert_ui_thread()
        flush_effects()
        self._flush_mounts()

        if self._semantics_dirty:
            self._rebuild_semantics()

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
        _assert_ui_thread()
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
        _assert_ui_thread()
        self.platform = None
        self.renderer = None
        self.text_measurer = None

    def node_snapshot(self) -> NodeSnapshot | None:
        """Return a read-only snapshot of the mounted tree, or None before mount."""
        _assert_ui_thread()
        if self.root is None:
            return None

        return self._snapshot_node(self.root)

    def semantics_snapshot(self) -> SemanticsTree | None:
        """Return a read-only snapshot of the semantics tree."""
        _assert_ui_thread()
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

    def _build_semantics_node(self, node: _Node) -> SemanticsNode:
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

    def _snapshot_node(self, node: _Node) -> NodeSnapshot:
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
