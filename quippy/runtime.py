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
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .geometry import BoxConstraints, Direction, LayoutError, Offset, Rect, Size
from .paint import Fill
from .reactive import (
    Effect,
    build_scope,
    flush_effects,
    has_pending_effects,
    layout_scope,
    paint_scope,
    values_equal,
)
from .style import SurfaceStyle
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


def _fields_equal(old: Any, new: Any, *, exclude: tuple[str, ...] = ()) -> bool:
    if not dataclasses.is_dataclass(new):
        return True

    for item in dataclasses.fields(new):
        if item.name in exclude:
            continue
        if not values_equal(getattr(old, item.name), getattr(new, item.name)):
            return False

    return True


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

    def mount(self, widget: Widget) -> None:
        """Create the root widget tree and schedule its first layout and paint."""
        if self.root is not None:
            raise RuntimeError("runtime already mounted")

        self.root = self._instantiate(widget, None)
        self._mark_layout(self.root)

    def unmount(self) -> None:
        """Remove the mounted tree and dispose its effects and state."""
        if self.root is None:
            return

        root = self.root
        self.root = None
        self._dispose_subtree(root)

    def _dispose_subtree(self, node: _Node) -> None:
        for child in tuple(node.children):
            self._dispose_subtree(child)
        node.children.clear()

        if node.composition_effect is not None:
            node.composition_effect.dispose()
            node.composition_effect = None
        if node.state is not None:
            node.state.dispose()
            node.state = None

        node.parent = None

    def _instantiate(self, widget: Widget, parent: _Node | None) -> _Node:
        if not isinstance(widget, Widget):
            raise TypeError("widget tree nodes must be Widget instances")

        node = _Node(widget, parent)
        if isinstance(widget, Composite):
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

        return node

    def _reconcile(self, node: _Node, new_widget: Widget) -> _Node:
        old_widget = node.widget
        if type(old_widget) is not type(new_widget):
            parent = node.parent
            self._dispose_subtree(node)
            replacement = self._instantiate(new_widget, parent)
            self._mark_layout(replacement)
            return replacement
        if old_widget is new_widget:
            return node

        if isinstance(new_widget, Composite):
            assert isinstance(old_widget, Composite)
            if _fields_equal(old_widget, new_widget):
                return node
            node.widget = new_widget
            assert node.composition_effect is not None
            node.composition_effect.run()
            return node

        if isinstance(new_widget, Layout):
            assert isinstance(old_widget, Layout)
            style_changed = not values_equal(old_widget.style, new_widget.style)
            layout_changed = not _fields_equal(
                old_widget, new_widget, exclude=("children", "style")
            )
            node.widget = new_widget
            if layout_changed:
                self._mark_layout(node)
            elif style_changed:
                self._mark_paint(node)

            old_count = len(node.children)
            new_children = new_widget.children
            new_count = len(new_children)
            common = min(old_count, new_count)
            for index in range(common):
                child = self._reconcile(node.children[index], new_children[index])
                node.children[index] = child

            if old_count > new_count:
                for child in node.children[new_count:]:
                    self._dispose_subtree(child)
                del node.children[new_count:]
                self._mark_layout(node)
            elif new_count > old_count:
                for child_widget in new_children[old_count:]:
                    node.children.append(self._instantiate(child_widget, node))
                self._mark_layout(node)

            return node

        assert isinstance(new_widget, Leaf)
        assert isinstance(old_widget, Leaf)
        style_changed = not values_equal(old_widget.style, new_widget.style)
        layout_changed = not _fields_equal(old_widget, new_widget, exclude=("style",))
        node.widget = new_widget
        if layout_changed:
            self._mark_layout(node)
        elif style_changed:
            self._mark_paint(node)

        return node

    # Dirty flags are global for this milestone; node arguments keep the call sites stable.
    def _mark_layout(self, _node: _Node) -> None:
        self._layout_dirty = True
        self._paint_dirty = True

    def _mark_paint(self, _node: _Node) -> None:
        self._paint_dirty = True

    def set_viewport(self, width: float, height: float) -> None:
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

    def layout(self) -> None:
        if self.root is None:
            return

        self.counters.layout_passes += 1
        constraints = BoxConstraints.tight(
            self.viewport_size.width, self.viewport_size.height
        )
        self.root.offset = Offset()
        with layout_scope():
            self._measure_node(self.root, constraints)

    # Intrinsics fall back to the last measured size until layout protocols need true queries.
    def _intrinsic_width(self, node: _Node, height: float, *, minimum: bool) -> float:
        return node.size.width

    def _intrinsic_height(self, node: _Node, width: float, *, minimum: bool) -> float:
        return node.size.height

    def paint(self) -> tuple[Any, ...]:
        """Create and save a display list for the current layout."""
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

    def frame_due(self) -> bool:
        return self._layout_dirty or self._paint_dirty or has_pending_effects()

    def commit_boundary(self) -> None:
        """Apply queued signal changes at an event or callback boundary."""
        flush_effects()

    def run_frame(self) -> bool:
        """Lay out and paint if needed, and return whether a frame was rendered.

        If the renderer skips or asks for another paint, keep the paint work
        pending so the next turn retries.
        """
        flush_effects()
        if not (self._layout_dirty or self._paint_dirty):
            return False

        if self._layout_dirty:
            self.layout()
            self._layout_dirty = False
            self._paint_dirty = True
        if self._paint_dirty:
            display_list = self.paint()
            outcome = self.renderer.render(display_list)
            if outcome == RenderOutcome.SKIPPED:
                self._paint_dirty = True
                return True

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

        return True

    def node_snapshot(self) -> NodeSnapshot | None:
        """Return a read-only snapshot of the mounted tree, or None before mount."""
        if self.root is None:
            return None

        return self._snapshot_node(self.root)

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
