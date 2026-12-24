"""A display-only text widget and the interface used to measure text."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol

from ..geometry import BoxConstraints, Direction, Rect, Size
from ..rendering import GlyphRun
from ..semantics import Semantics, SemanticsRole
from ..style import TextStyle
from ._paint import PaintContext
from .base import Leaf, Widget
from .measure import MeasureContext


class TextAlign(Enum):
    """Paragraph alignment, adjusted for the inherited text direction."""

    START = "start"
    CENTER = "center"
    END = "end"


class TextOverflow(Enum):
    """How text that exceeds ``max_lines`` is displayed."""

    ELLIPSIS = "ellipsis"
    CLIP = "clip"


@dataclass(frozen=True, slots=True)
class ParagraphOptions:
    """Paragraph layout options passed to a text measurer."""

    text_align: TextAlign = TextAlign.START
    wrap: bool = True
    max_lines: int | None = None
    overflow: TextOverflow = TextOverflow.ELLIPSIS

    def __post_init__(self) -> None:
        if not isinstance(self.text_align, TextAlign):
            raise TypeError("text_align must be a TextAlign")

        if not isinstance(self.wrap, bool):
            raise TypeError("wrap must be a bool")

        if self.max_lines is not None:
            if isinstance(self.max_lines, bool) or not isinstance(self.max_lines, int):
                raise TypeError("max_lines must be an int or None")

            if self.max_lines < 1:
                raise ValueError("max_lines must be at least 1")

        if not isinstance(self.overflow, TextOverflow):
            raise TypeError("overflow must be a TextOverflow")


class ShapedParagraph(Protocol):
    """A shaped paragraph that the painter can reuse without reshaping it."""

    @property
    def size(self) -> Size: ...

    @property
    def line_box_height(self) -> float:
        """The paragraph's visible height after clipping, before outer limits apply."""
        ...


class TextMeasurer(Protocol):
    """The interface used to shape, lay out, and measure text."""

    def min_intrinsic_width(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        height: float,
        direction: Direction,
    ) -> float: ...

    def max_intrinsic_width(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        height: float,
        direction: Direction,
    ) -> float: ...

    def min_intrinsic_height(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        width: float,
        direction: Direction,
    ) -> float: ...

    def max_intrinsic_height(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        width: float,
        direction: Direction,
    ) -> float: ...

    def measure(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        constraints: BoxConstraints,
        direction: Direction,
    ) -> Size: ...

    def shape(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        constraints: BoxConstraints,
        direction: Direction,
    ) -> ShapedParagraph: ...


@dataclass(frozen=True, slots=True, init=False)
class Text(Leaf):
    """A display-only leaf that measures and paints one styled paragraph."""

    text: str = field(init=False)
    text_align: TextAlign = TextAlign.START
    wrap: bool = True
    max_lines: int | None = None
    overflow: TextOverflow = TextOverflow.ELLIPSIS

    def __init__(
        self,
        text: str,
        style: TextStyle | None = None,
        text_align: TextAlign = TextAlign.START,
        wrap: bool = True,
        max_lines: int | None = None,
        overflow: TextOverflow = TextOverflow.ELLIPSIS,
        *,
        modifiers: tuple[object, ...] = (),
        behaviors: tuple[object, ...] = (),
        hit_slop: float = 0.0,
        semantics: Semantics | None = None,
    ) -> None:
        if not isinstance(text, str):
            raise TypeError("text must be a str")

        if style is not None and not isinstance(style, TextStyle):
            raise TypeError("Text style must be TextStyle or None")

        if style is None:
            style = TextStyle()

        paragraph = ParagraphOptions(text_align, wrap, max_lines, overflow)

        object.__setattr__(self, "modifiers", modifiers)
        object.__setattr__(self, "behaviors", behaviors)
        object.__setattr__(self, "style", style)
        object.__setattr__(self, "hit_slop", hit_slop)
        object.__setattr__(self, "semantics", semantics)
        object.__setattr__(self, "text", text)
        object.__setattr__(self, "text_align", paragraph.text_align)
        object.__setattr__(self, "wrap", paragraph.wrap)
        object.__setattr__(self, "max_lines", paragraph.max_lines)
        object.__setattr__(self, "overflow", paragraph.overflow)

        Widget.__post_init__(self)

    def paragraph_options(self) -> ParagraphOptions:
        return ParagraphOptions(
            text_align=self.text_align,
            wrap=self.wrap,
            max_lines=self.max_lines,
            overflow=self.overflow,
        )

    def _resolved_style(self) -> TextStyle:
        style = self.style

        if not isinstance(style, TextStyle):
            raise TypeError("Text style must be a TextStyle")

        return style

    def _measurer(self, ctx: MeasureContext) -> TextMeasurer:
        measurer = ctx.text_measurer

        if measurer is None:
            raise RuntimeError("Text requires a TextMeasurer")

        return measurer

    def _derived_semantics(self) -> Semantics | None:
        return Semantics(role=SemanticsRole.TEXT, label=self.text)

    def _paint(self, ctx: PaintContext) -> None:
        style = self.style

        if not isinstance(style, TextStyle) or style.color is None or style.font is None:
            raise TypeError("Text requires a complete TextStyle")

        paragraph = ctx.shaped_paragraph()

        if paragraph is None:
            raise RuntimeError("Text node has no shaped paragraph; layout must run first")

        rect = ctx.rect()
        clip = None

        if self.overflow is TextOverflow.CLIP and self.max_lines is not None:
            clip = rect
            line_box_height = getattr(paragraph, "line_box_height", None)

            if not isinstance(line_box_height, (int, float)) or isinstance(line_box_height, bool):
                line_box_height = self.max_lines * style.font.size * style.font.line_height

            clip = Rect(
                clip.x,
                clip.y,
                clip.width,
                min(clip.height, max(float(line_box_height), 0.0)),
            )

        ctx.emit(
            GlyphRun(
                paragraph=paragraph,
                origin=rect.offset,
                color=style.color,
                clip=clip,
            ),
            opacity=style.color.a,
        )

    def _intrinsic_query(self, ctx: MeasureContext, value: float, method_name: str) -> float:
        measurer = self._measurer(ctx)
        method = getattr(measurer, method_name)
        return float(
            method(
                self.text,
                self._resolved_style(),
                self.paragraph_options(),
                value,
                ctx.direction,
            )
        )

    def min_intrinsic_width(self, height: float, ctx: MeasureContext) -> float:
        return self._intrinsic_query(ctx, height, "min_intrinsic_width")

    def max_intrinsic_width(self, height: float, ctx: MeasureContext) -> float:
        return self._intrinsic_query(ctx, height, "max_intrinsic_width")

    def min_intrinsic_height(self, width: float, ctx: MeasureContext) -> float:
        return self._intrinsic_query(ctx, width, "min_intrinsic_height")

    def max_intrinsic_height(self, width: float, ctx: MeasureContext) -> float:
        return self._intrinsic_query(ctx, width, "max_intrinsic_height")

    def measure(self, ctx: MeasureContext) -> Size:
        measurer = self._measurer(ctx)
        style = self._resolved_style()
        paragraph = self.paragraph_options()

        handle = measurer.shape(
            self.text,
            style,
            paragraph,
            ctx.constraints,
            ctx.direction,
        )

        size = getattr(handle, "size", None)

        if not isinstance(size, Size):
            raise TypeError("TextMeasurer.shape must return a handle with a Size size")

        ctx.record_shaped_paragraph(handle)

        return ctx.constraints.constrain(size)
