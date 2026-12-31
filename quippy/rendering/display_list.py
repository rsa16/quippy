"""Paint commands sent to a renderer.

The runtime turns a widget's layout into a list of paint commands. A renderer
reads that list and draws the frame. ``Fill``, ``UniformBorder``, and
``DropShadow`` describe the surface shape primitives, which renderers and tests
can inspect directly.

``SceneUpdate`` lets a renderer keep fragments between frames. Each
``Fragment`` holds drawing commands and child entries; a ``SceneEntry`` places a
fragment in the frame.

Usage:
    from quippy.geometry import Rect
    from quippy.rendering import Fill
    from quippy.style import Color

    command = Fill(Rect(0, 0, 100, 50), radius=4, color=Color.hex("#FFFFFF"))
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, ClassVar

from .._internal import finite, non_negative
from ..geometry import Offset, Rect
from ..style import Color

_OPAQUE_BLACK = Color(0.0, 0.0, 0.0, 1.0)
_IDENTITY_TRANSFORM = (1.0, 1.0, 0.0, 0.0)


def _transform_rect(transform: tuple[float, float, float, float], rect: Rect) -> Rect:
    scale_x, scale_y, translate_x, translate_y = transform
    return Rect(
        scale_x * rect.x + translate_x,
        scale_y * rect.y + translate_y,
        scale_x * rect.width,
        scale_y * rect.height,
    )


def _intersect_rects(first: Rect, second: Rect) -> Rect:
    left = max(first.x, second.x)
    top = max(first.y, second.y)
    right = min(first.x + first.width, second.x + second.width)
    bottom = min(first.y + first.height, second.y + second.height)
    return Rect(left, top, max(0.0, right - left), max(0.0, bottom - top))


def _validate_opacity_and_transform(
    opacity: float,
    transform: object,
) -> tuple[float, tuple[float, float, float, float]]:
    opacity_value = finite(opacity, "opacity")
    if not 0.0 <= opacity_value <= 1.0:
        raise ValueError("opacity must be in [0, 1]")

    if not isinstance(transform, tuple) or len(transform) != 4:
        raise TypeError("transform must be a 4-tuple")

    scale_x = finite(transform[0], "transform scale_x")
    scale_y = finite(transform[1], "transform scale_y")
    if scale_x <= 0.0 or scale_y <= 0.0:
        raise ValueError("transform scales must be positive")

    translate_x = finite(transform[2], "transform translate_x")
    translate_y = finite(transform[3], "transform translate_y")
    return opacity_value, (scale_x, scale_y, translate_x, translate_y)


@dataclass(frozen=True, slots=True)
class PaintState:
    """Flattened paint state applied to descendant paint commands."""

    clip: Rect | None = None
    opacity: float = 1.0
    transform: tuple[float, float, float, float] = _IDENTITY_TRANSFORM

    def __post_init__(self) -> None:
        _validate_clip(self.clip, "paint state clip must be a Rect or None")

        opacity, transform = _validate_opacity_and_transform(self.opacity, self.transform)
        object.__setattr__(self, "opacity", opacity)
        object.__setattr__(self, "transform", transform)

    def apply_opacity(self, opacity: float) -> PaintState:
        """Multiply opacity for following primitives."""
        return PaintState(self.clip, self.opacity * opacity, self.transform)

    def apply_clip(self, rect: Rect) -> PaintState:
        """Transform and intersect ``rect`` with the current clip."""
        if not isinstance(rect, Rect):
            raise TypeError("clip rect must be a Rect")

        mapped = _transform_rect(self.transform, rect)
        clip = mapped if self.clip is None else _intersect_rects(self.clip, mapped)
        return PaintState(clip, self.opacity, self.transform)

    def apply_transform(
        self,
        scale_x: float,
        scale_y: float,
        translate_x: float,
        translate_y: float,
    ) -> PaintState:
        """Compose a transform outside the current transform."""
        current_x, current_y, current_tx, current_ty = self.transform
        return PaintState(
            self.clip,
            self.opacity,
            (
                current_x * scale_x,
                current_y * scale_y,
                current_x * translate_x + current_tx,
                current_y * translate_y + current_ty,
            ),
        )

    def _is_identity(self, delta: Offset) -> bool:
        return (
            self.clip is None
            and self.opacity == 1.0
            and self.transform == _IDENTITY_TRANSFORM
            and delta == Offset()
        )

    def map_child_state(self, child: PaintState, delta: Offset) -> PaintState:
        """Map a child-frame paint state into this frame's output."""
        if self._is_identity(delta):
            return child

        local_scale_x, local_scale_y, local_tx, local_ty = child.transform
        scale_x, scale_y, translate_x, translate_y = self.transform
        new_transform = (
            scale_x * local_scale_x,
            scale_y * local_scale_y,
            scale_x * (local_tx + delta.x - local_scale_x * delta.x) + translate_x,
            scale_y * (local_ty + delta.y - local_scale_y * delta.y) + translate_y,
        )

        clip = child.clip
        if clip is not None:
            shifted = Rect(clip.x + delta.x, clip.y + delta.y, clip.width, clip.height)
            mapped = _transform_rect(self.transform, shifted)
            clip = mapped if self.clip is None else _intersect_rects(self.clip, mapped)
        else:
            clip = self.clip

        return PaintState(
            clip=clip,
            opacity=self.opacity * child.opacity,
            transform=new_transform,
        )

    def flatten_command(self, command: Any, *, delta: Offset | None = None) -> Any:
        """Return ``command`` with this paint state flattened into its fields."""
        if delta is None:
            delta = Offset()

        if self._is_identity(delta):
            return command

        local_state = PaintState(
            clip=command.clip,
            opacity=command.opacity,
            transform=command.transform,
        )
        mapped = self.map_child_state(local_state, delta)

        if isinstance(command, GlyphRun):
            new_origin = Offset(
                command.origin.x + delta.x,
                command.origin.y + delta.y,
            )
            return replace(
                command,
                origin=new_origin,
                clip=mapped.clip,
                opacity=mapped.opacity,
                transform=mapped.transform,
            )

        rect = command.rect
        new_rect = Rect(rect.x + delta.x, rect.y + delta.y, rect.width, rect.height)
        return replace(
            command,
            rect=new_rect,
            clip=mapped.clip,
            opacity=mapped.opacity,
            transform=mapped.transform,
        )


def _validate_clip(clip: object, message: str) -> None:
    if clip is not None and not isinstance(clip, Rect):
        raise TypeError(message)


def _validate_command_paint_state(
    *,
    color: object,
    clip: object,
    opacity: float,
    transform: object,
) -> tuple[float, tuple[float, float, float, float]]:
    if not isinstance(color, Color):
        raise TypeError("command color must be a Color")
    _validate_clip(clip, "command clip must be a Rect or None")

    opacity_value, normalized_transform = _validate_opacity_and_transform(opacity, transform)
    return opacity_value, normalized_transform


def _validate_paint_state(
    *,
    rect: object,
    color: object,
    clip: object,
    opacity: float,
    transform: object,
) -> tuple[float, tuple[float, float, float, float]]:
    if not isinstance(rect, Rect):
        raise TypeError("command rect must be a Rect")

    return _validate_command_paint_state(
        color=color,
        clip=clip,
        opacity=opacity,
        transform=transform,
    )


@dataclass(frozen=True, slots=True)
class Fill:
    """A filled rounded rectangle.

    ``transform`` contains ``(scale_x, scale_y, translate_x, translate_y)``.
    The renderer applies clipping and opacity.
    """

    kind: ClassVar[str] = "fill"

    rect: Rect
    radius: float = 0.0
    color: Color = _OPAQUE_BLACK
    clip: Rect | None = None
    opacity: float = 1.0
    transform: tuple[float, float, float, float] = _IDENTITY_TRANSFORM

    def __post_init__(self) -> None:
        opacity, transform = _validate_paint_state(
            rect=self.rect,
            color=self.color,
            clip=self.clip,
            opacity=self.opacity,
            transform=self.transform,
        )
        radius = non_negative(self.radius, "radius")
        object.__setattr__(self, "radius", radius)
        object.__setattr__(self, "opacity", opacity)
        object.__setattr__(self, "transform", transform)


@dataclass(frozen=True, slots=True)
class UniformBorder:
    """A uniform inside border around a rounded rectangle."""

    kind: ClassVar[str] = "uniform_border"

    rect: Rect
    radius: float = 0.0
    width: float = 1.0
    color: Color = _OPAQUE_BLACK
    clip: Rect | None = None
    opacity: float = 1.0
    transform: tuple[float, float, float, float] = _IDENTITY_TRANSFORM

    def __post_init__(self) -> None:
        opacity, transform = _validate_paint_state(
            rect=self.rect,
            color=self.color,
            clip=self.clip,
            opacity=self.opacity,
            transform=self.transform,
        )
        radius = non_negative(self.radius, "radius")
        width = finite(self.width, "width")
        if width <= 0.0:
            raise ValueError("border width must be positive")
        object.__setattr__(self, "radius", radius)
        object.__setattr__(self, "width", width)
        object.__setattr__(self, "opacity", opacity)
        object.__setattr__(self, "transform", transform)


@dataclass(frozen=True, slots=True)
class GlyphRun:
    """A shaped paragraph of text drawn at a local position with a chosen color."""

    kind: ClassVar[str] = "glyph_run"

    paragraph: Any
    origin: Offset = field(default_factory=Offset)
    color: Color = _OPAQUE_BLACK
    clip: Rect | None = None
    opacity: float = 1.0
    transform: tuple[float, float, float, float] = _IDENTITY_TRANSFORM

    def __post_init__(self) -> None:
        if self.paragraph is None:
            raise TypeError("glyph run paragraph must not be None")
        if not isinstance(self.origin, Offset):
            raise TypeError("glyph run origin must be an Offset")

        opacity, transform = _validate_command_paint_state(
            color=self.color,
            clip=self.clip,
            opacity=self.opacity,
            transform=self.transform,
        )
        object.__setattr__(self, "opacity", opacity)
        object.__setattr__(self, "transform", transform)


@dataclass(frozen=True, slots=True)
class Image:
    """Part of a decoded image scaled into a rectangle.

    ``source`` is in image pixels and ``rect`` in local logical coordinates.
    ``handle`` comes from the renderer's image store.
    """

    kind: ClassVar[str] = "image"

    handle: Any
    source: Rect
    rect: Rect
    clip: Rect | None = None
    opacity: float = 1.0
    transform: tuple[float, float, float, float] = _IDENTITY_TRANSFORM

    def __post_init__(self) -> None:
        if self.handle is None:
            raise TypeError("image handle must not be None")
        if not isinstance(self.source, Rect) or not isinstance(self.rect, Rect):
            raise TypeError("image source and rect must be Rects")

        _validate_clip(self.clip, "command clip must be a Rect or None")
        opacity, transform = _validate_opacity_and_transform(self.opacity, self.transform)
        object.__setattr__(self, "opacity", opacity)
        object.__setattr__(self, "transform", transform)


@dataclass(frozen=True, slots=True)
class DropShadow:
    """A soft drop shadow drawn behind a rounded rectangle."""

    kind: ClassVar[str] = "drop_shadow"

    rect: Rect
    radius: float = 0.0
    offset: Offset = field(default_factory=Offset)
    blur: float = 0.0
    color: Color = _OPAQUE_BLACK
    clip: Rect | None = None
    opacity: float = 1.0
    transform: tuple[float, float, float, float] = _IDENTITY_TRANSFORM

    def __post_init__(self) -> None:
        opacity, transform = _validate_paint_state(
            rect=self.rect,
            color=self.color,
            clip=self.clip,
            opacity=self.opacity,
            transform=self.transform,
        )
        if not isinstance(self.offset, Offset):
            raise TypeError("shadow offset must be an Offset")
        radius = non_negative(self.radius, "radius")
        blur = non_negative(self.blur, "blur")
        object.__setattr__(self, "radius", radius)
        object.__setattr__(self, "blur", blur)
        object.__setattr__(self, "opacity", opacity)
        object.__setattr__(self, "transform", transform)


def _fragment_id(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("fragment id must be an int")
    if not 0 <= value < 2**64:
        raise ValueError("fragment id must be in [0, 2**64)")
    return value


@dataclass(frozen=True, slots=True)
class SceneEntry:
    """Adds a fragment to its parent frame, applying this entry's paint state and offset."""

    kind: ClassVar[str] = "scene_entry"

    fragment_id: int
    state: PaintState = field(default_factory=PaintState)
    offset: Offset = field(default_factory=Offset)

    def __post_init__(self) -> None:
        _fragment_id(self.fragment_id)
        if not isinstance(self.state, PaintState):
            raise TypeError("scene entry state must be a PaintState")
        if not isinstance(self.offset, Offset):
            raise TypeError("scene entry offset must be an Offset")


@dataclass(frozen=True, slots=True)
class Fragment:
    """The drawing commands and child entries for one fragment, in draw order."""

    fragment_id: int
    items: tuple[Fill | UniformBorder | DropShadow | GlyphRun | Image | SceneEntry, ...] = ()

    def __post_init__(self) -> None:
        _fragment_id(self.fragment_id)
        if not isinstance(self.items, tuple):
            raise TypeError("fragment items must be a tuple")
        allowed = (Fill, UniformBorder, DropShadow, GlyphRun, Image, SceneEntry)
        if not all(isinstance(item, allowed) for item in self.items):
            raise TypeError("fragment items must be paint commands or SceneEntry")


@dataclass(frozen=True, slots=True)
class SceneUpdate:
    """Describes the fragments and top-level entry to draw in the next frame.

    ``upserts`` adds or replaces stored fragments; ``drops`` removes them. Set
    ``root`` to ``None`` for an empty frame. Each fragment may appear in at most
    one entry, including the root.
    """

    root: SceneEntry | None
    upserts: tuple[Fragment, ...] = ()
    drops: tuple[int, ...] = ()

    def __post_init__(self) -> None:
        if self.root is not None and not isinstance(self.root, SceneEntry):
            raise TypeError("scene root must be a SceneEntry or None")
        if not isinstance(self.upserts, tuple) or not all(
            isinstance(fragment, Fragment) for fragment in self.upserts
        ):
            raise TypeError("scene upserts must be a tuple of Fragment")
        if not isinstance(self.drops, tuple):
            raise TypeError("scene drops must be a tuple")
        for fragment_id in self.drops:
            _fragment_id(fragment_id)
