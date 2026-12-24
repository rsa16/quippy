"""Compare widget specs and reconcile retained nodes.

For specs of the same widget type, this module determines which invalidation
scopes need updating: layout, paint, semantics, or pointer dispatch. It also
manages child slots and the lifecycle transitions for mounting, reconciliation,
unmounting, and disposal.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, fields, is_dataclass
from functools import partial
from typing import Any, cast

from .._internal import (
    ErrorCollector,
    build_scope,
    consume_composition,
    hook_scope,
    theme_scope,
    values_equal,
)
from ..geometry import (
    Alignment,
    BoxConstraints,
    Direction,
    EdgeInsets,
    EdgeInsetsDirectional,
    Offset,
    Size,
)
from ..reactive import Effect, Signal
from ..rendering import PaintState
from ..style import Style
from ..widgets import (
    Clip,
    Composite,
    Layout,
    Leaf,
    MeasureResult,
    Opacity,
    Positioned,
    RepaintBoundary,
    State,
    Theme,
    Transform,
    Weight,
    Widget,
)
from ._layout import BOTH_AXES, HEIGHT_AXIS, WIDTH_AXIS

_BASE_FIELDS = ("modifiers", "behaviors", "style", "hit_slop", "semantics")
_LAYOUT_EXCLUDED_FIELDS = ("children",)


def _weight_modifiers(widget: Widget) -> tuple[Weight, ...]:
    return tuple(modifier for modifier in widget.modifiers if isinstance(modifier, Weight))


def _positioned_modifiers(widget: Widget) -> tuple[Positioned, ...]:
    return tuple(modifier for modifier in widget.modifiers if isinstance(modifier, Positioned))


def theme_provider(source: object) -> Callable[[], object]:
    """Return a provider reading a Signal theme dynamically or a static theme."""
    if isinstance(source, Signal):

        def read_signal() -> object:
            return source.value

        return read_signal

    def read_static() -> object:
        return source

    return read_static


def _theme_source_changed(old_source: object, new_source: object) -> bool:
    if old_source is new_source:
        return False
    if isinstance(old_source, Signal) or isinstance(new_source, Signal):
        return old_source is not new_source

    return not values_equal(old_source, new_source)


@dataclass(frozen=True, slots=True)
class DirtyEffects:
    """Flags for the parts of a widget that need to be invalidated."""

    layout: bool = False
    paint: bool = False
    semantics: bool = False
    dispatch: bool = False
    layout_axes: int = BOTH_AXES

    def __bool__(self) -> bool:
        return self.layout or self.paint or self.semantics or self.dispatch


@dataclass(frozen=True, slots=True)
class SpecChange:
    """The effects of changing between two widget specs of the same type."""

    effects: DirtyEffects = field(default_factory=DirtyEffects)
    props_changed: bool = False


@dataclass(frozen=True, slots=True)
class _CommandPart:
    command: Any


@dataclass(frozen=True, slots=True)
class _BoundaryPart:
    node: Node
    index: int
    state: PaintState
    frame_offset: Offset


@dataclass(frozen=True, slots=True)
class _BoundaryFragment:
    parts: tuple[_CommandPart | _BoundaryPart, ...]
    signature: tuple[Any, ...]
    states: tuple[tuple[Node, PaintState], ...]


class Node:
    """The retained runtime identity for one widget spec in the tree."""

    __slots__ = (
        "_composed_once",
        "children",
        "composition_effect",
        "constraints",
        "content_size",
        "direction",
        "dirty_axes",
        "disposed",
        "intrinsics",
        "measure_result",
        "mounted",
        "offset",
        "paint_caches",
        "parent",
        "shaped_paragraph",
        "size",
        "state",
        "theme_used",
        "widget",
    )

    def __init__(self, widget: Widget, parent: Node | None) -> None:
        self.widget = widget
        self.parent = parent
        self.children: list[Node] = []
        self.state: State | None = None
        self.theme_used = False
        self.composition_effect: Effect | None = None
        self.size = Size()
        self.content_size = Size()
        self.offset = Offset()
        self.constraints = BoxConstraints()
        self.direction = Direction.LTR
        self.dirty_axes = BOTH_AXES
        self.intrinsics = (0.0, 0.0, 0.0, 0.0)
        self.measure_result: MeasureResult | None = None
        self.shaped_paragraph: object | None = None
        self.paint_caches: dict[int, _BoundaryFragment] = {}
        self._composed_once = False
        self.mounted = False
        self.disposed = False


def _cleanup_with_note(error: BaseException, cleanup: Callable[[], Any]) -> None:
    try:
        cleanup()
    except BaseException as cleanup_error:
        error.add_note(f"teardown error: {cleanup_error!r}")


class Reconciler:
    """Own retained nodes and apply tree and lifecycle transitions."""

    def __init__(
        self,
        *,
        on_dirty: Callable[[DirtyEffects, Node | None], None],
        on_build: Callable[[Composite, bool], None],
        root_theme: Callable[[], object],
    ) -> None:
        self.root: Node | None = None
        self._on_dirty = on_dirty
        self._on_build = on_build
        self._root_theme = root_theme
        self._pending_mounts: list[Node] = []

    def _theme_provider_for(self, node: Node) -> Callable[[], object]:
        current = node.parent
        while current is not None:
            widget = current.widget
            if isinstance(widget, Theme):
                return theme_provider(widget.theme)

            current = current.parent
        return self._root_theme

    def _theme_readers_under(self, node: Node) -> list[Node]:
        readers: list[Node] = []

        def walk(current: Node) -> None:
            for child in current.children:
                if isinstance(child.widget, Theme):
                    continue

                if isinstance(child.widget, Composite) and child.theme_used:
                    readers.append(child)

                walk(child)

        walk(node)
        return readers

    def _recompose_theme_readers(self, readers: list[Node]) -> None:
        for reader in readers:
            if reader.disposed or reader.composition_effect is None:
                continue
            reader.composition_effect.run()

    def mount(self, widget: Widget) -> Node:
        """Instantiate a root tree, attach it, and run pending mount hooks."""
        root = self._instantiate(widget, None)
        self.root = root
        self.flush_mounts()
        return root

    def abort_mount(self, error: BaseException) -> None:
        """Clear a failed mount and finish teardown, noting cleanup errors on ``error``."""
        target = self.root
        self.root = None
        self._pending_mounts.clear()
        if target is not None:
            _cleanup_with_note(error, lambda: self._unmount_subtree(target))

    def unmount(self) -> None:
        """Remove the mounted tree and dispose its effects and state."""
        root = self.root
        self._pending_mounts.clear()
        try:
            if root is not None:
                self._unmount_subtree(root)
        finally:
            self.root = None

    def flush_mounts(self) -> None:
        """Run parent-first mount hooks for pending Composite nodes."""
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

    def _dispose_subtree(self, node: Node) -> None:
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

        collector = ErrorCollector()

        for child in children:
            collector.attempt(partial(self._dispose_subtree, child))

        if effect is not None:
            collector.attempt(effect.dispose)

        if state is not None:
            collector.attempt(state.dispose)

        collector.raise_if_any()

    def _unmount_subtree(self, node: Node) -> None:
        """Run unmount hooks from the leaves up, then detach and dispose the subtree."""
        collector = ErrorCollector()

        def run_hooks(current: Node) -> None:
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

    def _instantiate(self, widget: Widget, parent: Node | None) -> Node:
        if not isinstance(widget, Widget):
            raise TypeError("widget tree nodes must be Widget instances")

        node = Node(widget, parent)

        try:
            if isinstance(widget, Composite):
                self._pending_mounts.append(node)
                state = widget.create_state()
                if not isinstance(state, State):
                    raise TypeError("Composite.create_state() must return a State")

                node.state = state

                def run_composition() -> None:
                    first = not node._composed_once
                    provider = self._theme_provider_for(node)
                    used_theme = False

                    def tracked_provider() -> object:
                        nonlocal used_theme
                        used_theme = True
                        return provider()

                    with theme_scope(tracked_provider), build_scope():
                        current = node.widget
                        assert isinstance(current, Composite)
                        new_root = cast(Widget, consume_composition(current, state))

                        if first:
                            child = self._instantiate(new_root, node)
                            node.children.append(child)
                            self._on_build(current, False)
                        else:
                            old_child = node.children[0]
                            new_child = self._reconcile(old_child, new_root)
                            node.children[0] = new_child
                            self._on_build(current, True)

                        node._composed_once = True
                    node.theme_used = used_theme

                node.composition_effect = Effect(run_composition)

            elif isinstance(widget, Layout):
                for child_widget in widget.children:
                    node.children.append(self._instantiate(child_widget, node))
        except BaseException as error:
            _cleanup_with_note(error, lambda: self._dispose_subtree(node))
            raise

        return node

    def _reconcile(self, node: Node, new_widget: Widget) -> Node:
        old_widget = node.widget
        parent_layout_changed = _weight_modifiers(old_widget) != _weight_modifiers(
            new_widget
        ) or _positioned_modifiers(old_widget) != _positioned_modifiers(new_widget)

        if type(old_widget) is not type(new_widget):
            parent = node.parent
            replacement = self._instantiate(new_widget, parent)
            try:
                self._unmount_subtree(node)
            except BaseException as error:
                _cleanup_with_note(error, lambda: self._dispose_subtree(replacement))
                raise
            self._on_dirty(DirtyEffects(layout=True), replacement)

            if parent_layout_changed and parent is not None:
                self._on_dirty(DirtyEffects(layout=True), parent)

            return replacement

        if old_widget is new_widget:
            return node

        if isinstance(new_widget, Composite):
            assert isinstance(old_widget, Composite)
            return self._reconcile_composite(
                node,
                old_widget,
                new_widget,
                parent_layout_changed=parent_layout_changed,
            )

        if isinstance(new_widget, Layout):
            assert isinstance(old_widget, Layout)
            return self._reconcile_layout(
                node,
                old_widget,
                new_widget,
                parent_layout_changed=parent_layout_changed,
            )

        assert isinstance(new_widget, Leaf)
        assert isinstance(old_widget, Leaf)
        return self._reconcile_leaf(
            node,
            old_widget,
            new_widget,
            parent_layout_changed=parent_layout_changed,
        )

    def _reconcile_composite(
        self,
        node: Node,
        old_widget: Composite,
        new_widget: Composite,
        *,
        parent_layout_changed: bool,
    ) -> Node:
        change = classify_widget_change(old_widget, new_widget)

        if not change.props_changed and not change.effects:
            return node

        node.widget = new_widget

        if change.props_changed:
            with hook_scope():
                new_widget.on_update(old_widget)

        self._emit_effects(change.effects, node)

        if parent_layout_changed and node.parent is not None:
            self._on_dirty(DirtyEffects(layout=True), node.parent)

        if change.props_changed:
            assert node.composition_effect is not None
            node.composition_effect.run()

        return node

    def _reconcile_layout(
        self,
        node: Node,
        old_widget: Layout,
        new_widget: Layout,
        *,
        parent_layout_changed: bool,
    ) -> Node:
        theme_changed = isinstance(old_widget, Theme) and (
            isinstance(new_widget, Theme)
            and _theme_source_changed(old_widget.theme, new_widget.theme)
        )
        change = classify_widget_change(old_widget, new_widget)
        node.widget = new_widget
        self._emit_effects(change.effects, node)
        theme_readers = self._theme_readers_under(node) if theme_changed else []

        if parent_layout_changed and node.parent is not None:
            self._on_dirty(DirtyEffects(layout=True), node.parent)

        old_count = len(node.children)
        new_children = new_widget.children
        new_count = len(new_children)
        common = min(old_count, new_count)

        for index in range(common):
            child = self._reconcile(node.children[index], new_children[index])
            node.children[index] = child

        if old_count > new_count:
            collector = ErrorCollector()

            for child in node.children[new_count:]:
                collector.attempt(partial(self._unmount_subtree, child))

            del node.children[new_count:]
            self._on_dirty(DirtyEffects(layout=True), node)

            collector.raise_if_any()
        elif new_count > old_count:
            for child_widget in new_children[old_count:]:
                node.children.append(self._instantiate(child_widget, node))

            self._on_dirty(DirtyEffects(layout=True), node)

        if theme_changed:
            self._recompose_theme_readers(theme_readers)

        return node

    def _reconcile_leaf(
        self,
        node: Node,
        old_widget: Leaf,
        new_widget: Leaf,
        *,
        parent_layout_changed: bool,
    ) -> Node:
        change = classify_widget_change(old_widget, new_widget)
        node.widget = new_widget
        self._emit_effects(change.effects, node)

        if parent_layout_changed and node.parent is not None:
            self._on_dirty(DirtyEffects(layout=True), node.parent)

        return node

    def _emit_effects(self, effects: DirtyEffects, node: Node) -> None:

        if effects:
            self._on_dirty(effects, node)


def _widget_fields_equal(
    old: Widget,
    new: Widget,
    *,
    exclude: tuple[str, ...] = (),
) -> bool:
    if not is_dataclass(new):
        return True

    for item in fields(new):
        if item.name in exclude:
            continue
        if not values_equal(getattr(old, item.name), getattr(new, item.name)):
            return False

    return True


def _style_measure_projection(style: Style | None) -> object:
    if isinstance(style, Style):
        return style.measure_projection()

    return None


def _axes_from_changes(width_changed: bool, height_changed: bool) -> int:
    axes = 0
    if width_changed:
        axes |= WIDTH_AXIS
    if height_changed:
        axes |= HEIGHT_AXIS
    return axes or BOTH_AXES


def _value_axes(name: str, old_value: object, new_value: object) -> int:
    lower = name.lower()

    if any(token in lower for token in ("width", "left", "right", "horizontal")):
        return WIDTH_AXIS

    if any(token in lower for token in ("height", "top", "bottom", "vertical")):
        return HEIGHT_AXIS

    if "start" in lower or "end" in lower:
        return WIDTH_AXIS

    if isinstance(old_value, EdgeInsets) and isinstance(new_value, EdgeInsets):
        return _axes_from_changes(
            old_value.left != new_value.left or old_value.right != new_value.right,
            old_value.top != new_value.top or old_value.bottom != new_value.bottom,
        )

    if isinstance(old_value, EdgeInsetsDirectional) and isinstance(
        new_value, EdgeInsetsDirectional
    ):
        return _axes_from_changes(
            old_value.start != new_value.start or old_value.end != new_value.end,
            old_value.top != new_value.top or old_value.bottom != new_value.bottom,
        )

    if isinstance(old_value, Alignment) and isinstance(new_value, Alignment):
        return _axes_from_changes(old_value.x != new_value.x, old_value.y != new_value.y)

    if isinstance(old_value, Size) and isinstance(new_value, Size):
        return _axes_from_changes(
            old_value.width != new_value.width,
            old_value.height != new_value.height,
        )

    if (
        isinstance(old_value, (tuple, list))
        and isinstance(new_value, (tuple, list))
        and len(old_value) == len(new_value)
    ):
        axes = 0

        for old_item, new_item in zip(old_value, new_value, strict=True):
            if values_equal(old_item, new_item):
                continue

            item_axes = _object_axes(old_item, new_item)

            if item_axes == 0:
                return BOTH_AXES

            axes |= item_axes

        return axes or BOTH_AXES

    return BOTH_AXES


def _object_axes(old_value: object, new_value: object) -> int:
    if is_dataclass(old_value) and is_dataclass(new_value) and type(old_value) is type(new_value):
        axes = 0

        for item in fields(old_value):
            old_item = getattr(old_value, item.name)
            new_item = getattr(new_value, item.name)

            if values_equal(old_item, new_item):
                continue

            item_axes = _value_axes(item.name, old_item, new_item)

            if item_axes == BOTH_AXES:
                return BOTH_AXES

            axes |= item_axes

        return axes

    return 0


_PAINT_ONLY_MODIFIERS = (Opacity, Transform, Clip, RepaintBoundary)
_PAINT_HIT_MODIFIERS = (Transform, Clip)


def _classify_modifiers(old_modifiers: object, new_modifiers: object) -> DirtyEffects:
    old_tuple = old_modifiers if isinstance(old_modifiers, tuple) else ()
    new_tuple = new_modifiers if isinstance(new_modifiers, tuple) else ()
    layout = False
    paint = False
    dispatch = False
    count = max(len(old_tuple), len(new_tuple))

    for index in range(count):
        old_modifier = old_tuple[index] if index < len(old_tuple) else None
        new_modifier = new_tuple[index] if index < len(new_tuple) else None

        if values_equal(old_modifier, new_modifier):
            continue

        paint = True
        if isinstance(old_modifier, _PAINT_HIT_MODIFIERS) or isinstance(
            new_modifier, _PAINT_HIT_MODIFIERS
        ):
            dispatch = True

        old_is_paint = old_modifier is None or isinstance(old_modifier, _PAINT_ONLY_MODIFIERS)
        new_is_paint = new_modifier is None or isinstance(new_modifier, _PAINT_ONLY_MODIFIERS)
        if not (old_is_paint and new_is_paint):
            layout = True

    return DirtyEffects(
        layout=layout,
        paint=paint,
        dispatch=dispatch,
        layout_axes=BOTH_AXES if layout else 0,
    )


def _classify_fields(
    old: Widget,
    new: Widget,
    *,
    include: tuple[str, ...] | None = None,
    exclude: tuple[str, ...] = (),
) -> DirtyEffects:
    if not is_dataclass(new):
        return DirtyEffects()

    layout = False
    paint = False
    semantics = False
    dispatch = False
    layout_axes = 0
    included = None if include is None else set(include)

    for item in fields(new):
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

        elif item.name == "modifiers":
            modifier_effects = _classify_modifiers(old_value, new_value)
            layout = layout or modifier_effects.layout
            paint = paint or modifier_effects.paint
            dispatch = dispatch or modifier_effects.dispatch
            if modifier_effects.layout:
                layout_axes |= BOTH_AXES

        elif item.name == "style":
            paint = True

            if not values_equal(
                _style_measure_projection(old_value),
                _style_measure_projection(new_value),
            ):
                layout = True
                layout_axes |= BOTH_AXES

        elif item.name == "theme" and isinstance(new, Theme):
            continue

        else:
            layout = True
            paint = True
            layout_axes |= _value_axes(item.name, old_value, new_value)

    return DirtyEffects(
        layout=layout,
        paint=paint,
        semantics=semantics,
        dispatch=dispatch,
        layout_axes=layout_axes if layout and layout_axes else BOTH_AXES,
    )


def classify_widget_change(old: Widget, new: Widget) -> SpecChange:
    """Compare two same-type widget specs and report their update effects."""
    if isinstance(new, Composite):
        props_changed = not _widget_fields_equal(old, new, exclude=_BASE_FIELDS)
        effects = _classify_fields(old, new, include=_BASE_FIELDS)
        return SpecChange(effects=effects, props_changed=props_changed)

    if isinstance(new, Layout):
        effects = _classify_fields(old, new, exclude=_LAYOUT_EXCLUDED_FIELDS)
        return SpecChange(effects=effects)

    effects = _classify_fields(old, new)
    return SpecChange(effects=effects)
