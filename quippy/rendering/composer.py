"""Build display lists from retained scene updates.

``ReferenceComposer`` applies each ``SceneUpdate`` and returns the drawing
commands for the resulting frame. The recording renderer and tests use it to
check that the native renderer's fragment cache produces the same commands.

Usage:
    composer = ReferenceComposer()
    commands = composer.apply(SceneUpdate(SceneEntry(1), upserts=(Fragment(1),)))
"""

from __future__ import annotations

import math
import struct
from typing import Any

from .backend import RenderError
from .display_list import (
    DropShadow,
    Fragment,
    Image,
    PaintState,
    SceneEntry,
    SceneUpdate,
    UniformBorder,
)

_Fragments = dict[int, Fragment]

# Each item with the entries enclosing it, as an (innermost, outer) linked list.
_Enclosing = tuple[SceneEntry, "_Enclosing"] | None

# Numbers from native renderer are F32
_F32 = struct.Struct("f")


class ReferenceComposer:
    """Store scene fragments and compose their drawing commands."""

    def __init__(self) -> None:
        self._fragments: _Fragments = {}

    def apply(self, update: SceneUpdate) -> tuple[Any, ...]:
        """Apply an update and return the commands for the resulting frame.

        If the update is invalid, raise ``RenderError`` without changing the
        stored fragments.
        """
        if not isinstance(update, SceneUpdate):
            raise TypeError("update must be a SceneUpdate")

        _check_update(update)
        fragments = _updated_fragments(self._fragments, update)
        _check_references(fragments, update.root)
        commands = _flatten(fragments, update.root)
        self._fragments = fragments
        return commands

    def clear(self) -> None:
        """Remove all stored fragments."""
        self._fragments = {}


def _narrowed(value: float) -> float:
    try:
        (narrow,) = _F32.unpack(_F32.pack(value))
    except OverflowError:
        narrow = math.inf

    if not math.isfinite(narrow):
        raise RenderError(f"{value!r} does not fit the native renderer")
    return float(narrow)


def _check_rect(x: float, y: float, width: float, height: float) -> None:
    for value in (x, y, width, height, x + width, y + height):
        _narrowed(value)


def _check_point(x: float, y: float) -> None:
    _narrowed(x)
    _narrowed(y)


def _check_paint_state(state: Any) -> tuple[float, ...]:
    """Validate the clip and transform, then return the converted transform."""
    transform = tuple(_narrowed(value) for value in state.transform)
    if transform[0] <= 0.0 or transform[1] <= 0.0:
        raise RenderError("transform scales must stay positive in the native renderer")

    if state.clip is not None:
        _check_rect(state.clip.x, state.clip.y, state.clip.width, state.clip.height)
    return transform


def _check_command(command: Any) -> None:
    scale_x, scale_y, translate_x, translate_y = _check_paint_state(command)

    for name in ("radius", "width", "blur"):
        _narrowed(getattr(command, name, 0.0))

    origin = getattr(command, "origin", None)
    if origin is not None:
        _check_point(origin.x, origin.y)
        _check_point(scale_x * origin.x + translate_x, scale_y * origin.y + translate_y)

    if isinstance(command, UniformBorder) and _narrowed(command.width) <= 0.0:
        raise RenderError("border width must stay positive in the native renderer")

    if isinstance(command, Image):
        source = command.source
        _check_rect(source.x, source.y, source.width, source.height)

    for x, y, width, height in _painted_boxes(command):
        _check_rect(x, y, width, height)
        _check_rect(
            scale_x * x + translate_x,
            scale_y * y + translate_y,
            scale_x * width,
            scale_y * height,
        )


def _painted_boxes(command: Any) -> list[tuple[float, float, float, float]]:
    """The command's local rect and, for a shadow, the box its blur reaches."""
    rect = getattr(command, "rect", None)
    if rect is None:
        return []

    boxes = [(rect.x, rect.y, rect.width, rect.height)]
    if isinstance(command, DropShadow):
        offset, blur = command.offset, command.blur
        _check_point(offset.x, offset.y)
        boxes.append(
            (
                rect.x + offset.x - blur,
                rect.y + offset.y - blur,
                rect.width + 2.0 * blur,
                rect.height + 2.0 * blur,
            )
        )
    return boxes


def _check_entry(entry: SceneEntry) -> None:
    state: PaintState = entry.state
    _check_paint_state(state)
    _check_point(entry.offset.x, entry.offset.y)


def _check_update(update: SceneUpdate) -> None:
    """Reject scene values that the native renderer cannot represent."""
    if update.root is not None:
        _check_entry(update.root)

    for fragment in update.upserts:
        for item in fragment.items:
            if isinstance(item, SceneEntry):
                _check_entry(item)
            else:
                _check_command(item)


def _updated_fragments(committed: _Fragments, update: SceneUpdate) -> _Fragments:
    fragments = dict(committed)

    for fragment_id in update.drops:
        if fragments.pop(fragment_id, None) is None:
            raise RenderError(f"cannot drop unknown fragment {fragment_id}")

    upserted: set[int] = set()

    for fragment in update.upserts:
        if fragment.fragment_id in upserted or fragment.fragment_id in update.drops:
            raise RenderError(f"fragment {fragment.fragment_id} is changed twice in one update")
        upserted.add(fragment.fragment_id)
        fragments[fragment.fragment_id] = fragment

    return fragments


def _check_references(fragments: _Fragments, root: SceneEntry | None) -> None:
    """Require valid fragment references and at most one parent per fragment.

    These rules ensure the scene reachable from the root has no cycles.
    """
    entries = [] if root is None else [root]

    for fragment in fragments.values():
        entries.extend(item for item in fragment.items if isinstance(item, SceneEntry))

    referenced: set[int] = set()

    for entry in entries:
        if entry.fragment_id not in fragments:
            raise RenderError(f"scene entry references unknown fragment {entry.fragment_id}")
        if entry.fragment_id in referenced:
            raise RenderError(f"fragment {entry.fragment_id} is referenced more than once")
        referenced.add(entry.fragment_id)


def _flatten(fragments: _Fragments, root: SceneEntry | None) -> tuple[Any, ...]:
    commands: list[Any] = []
    pending: list[tuple[Any, _Enclosing]] = [] if root is None else [(root, None)]

    while pending:
        item, enclosing = pending.pop()

        if isinstance(item, SceneEntry):
            children = fragments[item.fragment_id].items
            pending.extend((child, (item, enclosing)) for child in reversed(children))
            continue

        commands.append(_composed(item, enclosing))

    return tuple(commands)


def _composed(command: Any, enclosing: _Enclosing) -> Any:
    try:
        while enclosing is not None:
            entry, enclosing = enclosing
            command = entry.state.flatten_command(command, delta=entry.offset)
    except ValueError as error:
        raise RenderError(f"composed paint state is out of range: {error}") from error

    # Composition can overflow values that were valid on their own.
    _check_command(command)
    return command
