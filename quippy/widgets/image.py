"""A leaf that displays a decoded PNG or JPEG image inside its box."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from ..geometry import Alignment, Rect, Size
from ..rendering import Image as ImageCommand
from ..semantics import Semantics
from ._paint import PaintContext
from .base import Leaf, Widget
from .measure import MeasureContext


class ImageFit(Enum):
    """How an image fills the box its widget was given.

    ``CONTAIN`` shows all of it and ``COVER`` fills the box, both keeping the
    aspect ratio. ``FILL`` stretches to the box. ``NONE`` keeps the natural
    size. Whatever would fall outside the box is cropped.
    """

    CONTAIN = "contain"
    COVER = "cover"
    FILL = "fill"
    NONE = "none"


def _scales(fit: ImageFit, width: float, height: float, box: Rect) -> tuple[float, float]:
    """Logical pixels per image pixel on each axis."""
    x, y = box.width / width, box.height / height

    if fit is ImageFit.CONTAIN:
        return min(x, y), min(x, y)
    if fit is ImageFit.COVER:
        return max(x, y), max(x, y)
    if fit is ImageFit.FILL:
        return x, y
    return 1.0, 1.0


def _place_axis(
    natural: float, scale: float, box: float, align: float
) -> tuple[float, float, float, float]:
    """One axis of the placement: source start and length, then box start and length."""
    start = (box - natural * scale) * (align + 1.0) / 2.0
    visible_start = max(start, 0.0)
    visible = min(start + natural * scale, box) - visible_start
    return (visible_start - start) / scale, visible / scale, visible_start, visible


@dataclass(frozen=True, slots=True, init=False)
class Image(Leaf):
    """A display-only raster image.

    ``source`` is a path to a PNG or JPEG file, or its bytes. One image pixel is
    one logical pixel of natural size. The image is decoded on first layout,
    which raises ``OSError`` for an unreadable file and ``ValueError`` for data
    that is not a valid image. It is decoded once per app and never reloaded.

    Raises:
        TypeError: If ``source``, ``fit`` or ``alignment`` has the wrong type.
    """

    source: str | os.PathLike[str] | bytes = field(init=False)
    fit: ImageFit = ImageFit.CONTAIN
    alignment: Alignment = Alignment.center

    def __init__(
        self,
        source: str | os.PathLike[str] | bytes,
        fit: ImageFit = ImageFit.CONTAIN,
        alignment: Alignment = Alignment.center,
        *,
        modifiers: tuple[object, ...] = (),
        behaviors: tuple[object, ...] = (),
        hit_slop: float = 0.0,
        semantics: Semantics | None = None,
    ) -> None:
        if not isinstance(source, (str, os.PathLike, bytes)):
            raise TypeError("source must be a str, os.PathLike or bytes")
        if not isinstance(fit, ImageFit):
            raise TypeError("fit must be an ImageFit")
        if not isinstance(alignment, Alignment):
            raise TypeError("alignment must be an Alignment")

        object.__setattr__(self, "modifiers", modifiers)
        object.__setattr__(self, "behaviors", behaviors)
        object.__setattr__(self, "style", None)
        object.__setattr__(self, "hit_slop", hit_slop)
        object.__setattr__(self, "semantics", semantics)
        object.__setattr__(self, "source", source)
        object.__setattr__(self, "fit", fit)
        object.__setattr__(self, "alignment", alignment)

        Widget.__post_init__(self)

    def _decode(self, ctx: MeasureContext) -> Any:
        if ctx.image_store is None:
            raise RuntimeError("Image requires an image store")

        return ctx.image_store.decode(self.source)

    def _natural_size(self, ctx: MeasureContext) -> Size:
        return Size(*self._decode(ctx).natural_size)

    def min_intrinsic_width(self, height: float, ctx: MeasureContext) -> float:
        return self._natural_size(ctx).width

    def max_intrinsic_width(self, height: float, ctx: MeasureContext) -> float:
        return self._natural_size(ctx).width

    def min_intrinsic_height(self, width: float, ctx: MeasureContext) -> float:
        return self._natural_size(ctx).height

    def max_intrinsic_height(self, width: float, ctx: MeasureContext) -> float:
        return self._natural_size(ctx).height

    def measure(self, ctx: MeasureContext) -> Size:
        handle = self._decode(ctx)
        ctx.record_image(handle)
        return ctx.constraints.constrain(Size(*handle.natural_size))

    def _paint(self, ctx: PaintContext) -> None:
        handle: Any = ctx.image()

        if handle is None:
            raise RuntimeError("Image node has no decoded image; layout must run first")

        box = ctx.rect()
        width, height = handle.natural_size

        if box.width <= 0.0 or box.height <= 0.0:
            return

        scale_x, scale_y = _scales(self.fit, width, height, box)

        source_x, source_width, x, visible_width = _place_axis(
            width, scale_x, box.width, self.alignment.x
        )
        source_y, source_height, y, visible_height = _place_axis(
            height, scale_y, box.height, self.alignment.y
        )

        ctx.emit(
            ImageCommand(
                handle,
                Rect(source_x, source_y, source_width, source_height),
                Rect(box.x + x, box.y + y, visible_width, visible_height),
            )
        )
