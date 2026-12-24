"""Turn the current UI tree into drawing commands.

This module walks the UI tree, applies paint modifiers, and creates the
commands needed to draw the current frame. It also caches drawing work where
possible and clears that cache when the UI changes. The names here are
internal and aren't exported from ``quippy``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ..geometry import Offset, Rect
from ..rendering import (
    DropShadow,
    Fill,
    GlyphRun,
    PaintState,
    UniformBorder,
)
from ..style import SurfaceStyle, TextStyle
from ..widgets import (
    Box,
    Clip,
    Opacity,
    RepaintBoundary,
    Text,
    TextOverflow,
    Transform,
)
from ._layout import typed_modifiers
from ._reconcile import Node
from .snapshots import MutableCounters


@dataclass(frozen=True, slots=True)
class CommandPart:
    """One flattened command stored in a cacheable boundary fragment."""

    command: Any


@dataclass(frozen=True, slots=True)
class BoundaryPart:
    """A nested repaint boundary captured while building a fragment."""

    node: Node
    index: int
    state: PaintState
    frame_offset: Offset


@dataclass(frozen=True, slots=True)
class BoundaryFragment:
    """A cached repaint-boundary fragment and its mapped paint states."""

    parts: tuple[CommandPart | BoundaryPart, ...]
    signature: tuple[Any, ...]
    states: tuple[tuple[Node, PaintState], ...]


def node_offset(node: Node, frame_offset: Offset) -> Offset:
    """Return ``node``'s paint offset relative to its frame offset."""
    return Offset(node.offset.x - frame_offset.x, node.offset.y - frame_offset.y)


def node_rect(node: Node, frame_offset: Offset) -> Rect:
    """Return ``node``'s paint rectangle relative to its frame offset."""
    offset = node_offset(node, frame_offset)
    return Rect(offset.x, offset.y, node.size.width, node.size.height)


def invalidate_paint_caches(node: Node | None) -> None:
    """Clear paint caches from ``node`` up to the nearest repaint boundary."""
    current = node

    while current is not None:
        if current.paint_caches:
            current.paint_caches.clear()
        if any(isinstance(modifier, RepaintBoundary) for modifier in current.widget.modifiers):
            return
        current = current.parent


class PaintPass:
    """Run one paint pass over a retained node tree."""

    def __init__(
        self,
        *,
        counters: MutableCounters,
        record_paint_node: Callable[[], None],
    ) -> None:
        self._counters = counters
        self._record_paint_node = record_paint_node

    def paint(self, root: Node) -> tuple[Any, ...]:
        """Paint ``root`` and return the resulting display list."""
        commands: list[Any] = []
        self._paint_node(root, PaintState(), Offset(), commands)
        return tuple(commands)

    def _paint_node(
        self,
        node: Node,
        state: PaintState,
        frame_offset: Offset,
        commands: list[Any],
        collected: dict[Node, PaintState] | None = None,
        parts: list[CommandPart | BoundaryPart] | None = None,
    ) -> None:
        self._record_paint_node()
        self._paint_node_body(node, 0, state, frame_offset, commands, collected, parts)

    def _record_paint_state(
        self,
        node: Node,
        state: PaintState,
        collected: dict[Node, PaintState] | None,
    ) -> None:
        if collected is not None:
            collected[node] = state

    def _paint_node_body(
        self,
        node: Node,
        start_index: int,
        state: PaintState,
        frame_offset: Offset,
        commands: list[Any],
        collected: dict[Node, PaintState] | None = None,
        parts: list[CommandPart | BoundaryPart] | None = None,
    ) -> None:
        modifiers = typed_modifiers(node.widget)

        for index in range(start_index, len(modifiers)):
            modifier = modifiers[index]

            if isinstance(modifier, RepaintBoundary):
                if parts is not None:
                    parts.append(BoundaryPart(node, index, state, frame_offset))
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
                matrix = self._transform_matrix(modifier, node_rect(node, frame_offset))
                state = state.apply_transform(*matrix)

            elif isinstance(modifier, Clip):
                state = state.apply_clip(node_rect(node, frame_offset))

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
        delta = node_offset(node, frame_offset)
        self._emit_fragment(fragment, state, delta, commands, collected)

    def _boundary_fragment(self, node: Node, index: int) -> BoundaryFragment:
        signature = self._boundary_signature(node)
        cache = node.paint_caches.get(index)

        if isinstance(cache, BoundaryFragment) and cache.signature == signature:
            self._counters.repaint_boundary_reuses += 1
            return cache

        self._counters.repaint_boundary_rebuilds += 1
        parts: list[CommandPart | BoundaryPart] = []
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
        fragment = BoundaryFragment(tuple(parts), signature, tuple(local_states.items()))
        node.paint_caches[index] = fragment
        return fragment

    def _emit_fragment(
        self,
        fragment: BoundaryFragment,
        state: PaintState,
        delta: Offset,
        commands: list[Any],
        collected: dict[Node, PaintState] | None,
    ) -> None:
        for child_node, child_state in fragment.states:
            mapped_state = state.map_child_state(child_state, delta)
            self._record_paint_state(child_node, mapped_state, collected)

        for part in fragment.parts:
            if isinstance(part, CommandPart):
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
        parts: list[CommandPart | BoundaryPart] | None,
        command: Any,
    ) -> None:
        if parts is not None:
            parts.append(CommandPart(command))
        else:
            commands.append(command)

    def _paint_own_widget(
        self,
        node: Node,
        state: PaintState,
        frame_offset: Offset,
        commands: list[Any],
        parts: list[CommandPart | BoundaryPart] | None = None,
    ) -> None:
        widget = node.widget

        if isinstance(widget, Box):
            style = widget.style

            if isinstance(style, SurfaceStyle):
                rect = node_rect(node, frame_offset)
                radius = min(style.radius, min(rect.width, rect.height) / 2.0)

                def emit_layer(alpha: float, command: Any) -> None:
                    flattened = state.apply_opacity(alpha).flatten_command(command)
                    self._emit_primitive(commands, parts, flattened)

                if style.shadow is not None and style.shadow.color.a > 0.0:
                    emit_layer(
                        style.shadow.color.a,
                        DropShadow(
                            rect,
                            radius,
                            style.shadow.offset,
                            style.shadow.blur,
                            style.shadow.color,
                        ),
                    )

                if style.fill is not None and style.fill.a > 0.0:
                    emit_layer(style.fill.a, Fill(rect, radius, style.fill))

                if style.border is not None and style.border.color.a > 0.0:
                    emit_layer(
                        style.border.color.a,
                        UniformBorder(
                            rect,
                            radius,
                            style.border.width,
                            style.border.color,
                        ),
                    )

        elif isinstance(widget, Text):
            style = widget.style

            if not isinstance(style, TextStyle) or style.color is None or style.font is None:
                raise TypeError("Text requires a complete TextStyle")

            paragraph = node.shaped_paragraph

            if paragraph is None:
                raise RuntimeError("Text node has no shaped paragraph; layout must run first")

            clip = None

            if widget.overflow is TextOverflow.CLIP and widget.max_lines is not None:
                clip = node_rect(node, frame_offset)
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

            origin = node_offset(node, frame_offset)
            command = state.apply_opacity(style.color.a).flatten_command(
                GlyphRun(
                    paragraph=paragraph,
                    origin=origin,
                    color=style.color,
                    clip=clip,
                )
            )

            self._emit_primitive(commands, parts, command)
