"""A display-only text widget and the interface used to measure text."""

from __future__ import annotations

import importlib
import math
import os
from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol, cast

from ..geometry import BoxConstraints, Direction, Rect, Size
from ..rendering import GlyphRun
from ..semantics import Semantics, SemanticsRole
from ..style import TextStyle, Typography
from ._paint import PaintContext
from .base import Leaf, Widget
from .measure import MeasureContext

DEFAULT_FONT_FAMILY = "Inter"


@dataclass(frozen=True, slots=True)
class FontConfig:
    """Font settings used for the lifetime of the app.

    Set ``system_fonts`` to let text fall back to fonts installed on the
    system. ``files`` lists additional font files, which are loaded and checked
    before text is laid out for the first time. Missing or unreadable files
    raise ``OSError``; invalid font files raise ``ValueError``.
    """

    system_fonts: bool = True
    files: tuple[str | os.PathLike[str], ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.system_fonts, bool):
            raise TypeError("system_fonts must be a bool")
        if not isinstance(self.files, tuple):
            raise TypeError("files must be a tuple of paths")

        for path in self.files:
            if not isinstance(path, (str, os.PathLike)):
                raise TypeError("font files must be str or os.PathLike")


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
    def size(self) -> Size:
        """The laid-out size.

        A handle whose size is stretched by constraints may also provide
        ``line_box_height``, which ``Text`` then clips to instead of the height.
        """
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


class _NativeParagraph(Protocol):
    @property
    def size(self) -> tuple[float, float]: ...


class _NativeEngine(Protocol):
    def layout(self, **kwargs: object) -> _NativeParagraph: ...

    def min_intrinsic_width(self, **kwargs: object) -> float: ...

    def max_intrinsic_width(self, **kwargs: object) -> float: ...

    def min_intrinsic_height(self, **kwargs: object) -> float: ...

    def max_intrinsic_height(self, **kwargs: object) -> float: ...

    def cache_stats(self) -> object: ...


_ENGINE_METHODS = (
    "layout",
    "min_intrinsic_width",
    "max_intrinsic_width",
    "min_intrinsic_height",
    "max_intrinsic_height",
    "cache_stats",
)


def _validate_measure_params(
    text: object,
    style: object,
    paragraph: object,
    direction: object,
) -> tuple[str, Typography, ParagraphOptions, Direction]:
    if not isinstance(text, str):
        raise TypeError("text must be a str")
    if not isinstance(style, TextStyle) or style.font is None:
        raise TypeError("style must be a complete TextStyle")
    if not isinstance(paragraph, ParagraphOptions):
        raise TypeError("paragraph must be a ParagraphOptions")
    if not isinstance(direction, Direction):
        raise TypeError("direction must be a Direction")

    return text, style.font, paragraph, direction


def _coerce_handle_size(value: object) -> Size | None:
    if isinstance(value, Size):
        return value

    if isinstance(value, tuple) and len(value) == 2:
        width, height = value

        if (
            isinstance(width, (int, float))
            and not isinstance(width, bool)
            and isinstance(height, (int, float))
            and not isinstance(height, bool)
            and math.isfinite(float(width))
            and math.isfinite(float(height))
        ):
            return Size(float(width), float(height))

    return None


def _validate_axis(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number")

    number = float(value)

    if math.isnan(number) or number == -math.inf or number < 0.0:
        raise ValueError(f"{name} must be non-negative or positive infinity")

    return number


def _native_layout_kwargs(
    text: str,
    font: Typography,
    paragraph: ParagraphOptions,
    direction: Direction,
) -> dict[str, object]:
    return {
        "text": text,
        "family": font.family,
        "size": float(font.size),
        "weight": int(font.weight),
        "italic": bool(font.italic),
        "line_height": float(font.line_height),
        "letter_spacing": float(font.letter_spacing),
        "align": paragraph.text_align.value,
        "wrap": paragraph.wrap,
        "max_lines": paragraph.max_lines,
        "overflow": paragraph.overflow.value,
        "direction": direction.value,
    }


class NativeTextMeasurer:
    """The native text measurer engine."""

    def __init__(
        self,
        fonts_or_engine: FontConfig | _NativeEngine | None = None,
        *,
        fonts: FontConfig | None = None,
    ) -> None:
        if fonts_or_engine is not None and fonts is not None:
            raise TypeError("pass either fonts/engine positionally or fonts=, not both")
        if fonts is not None and not isinstance(fonts, FontConfig):
            raise TypeError("fonts must be a FontConfig or None")

        if isinstance(fonts_or_engine, FontConfig):
            self._fonts: FontConfig | None = fonts_or_engine
            self._engine: _NativeEngine | None = None
        elif fonts_or_engine is None:
            self._fonts = fonts if fonts is not None else FontConfig()
            self._engine = None
        else:
            if fonts is not None:
                raise TypeError("pass either fonts/engine positionally or fonts=, not both")
            if not all(callable(getattr(fonts_or_engine, name, None)) for name in _ENGINE_METHODS):
                raise TypeError("engine must provide layout, intrinsics, and cache_stats")

            self._fonts = None
            self._engine = fonts_or_engine

    @property
    def fonts(self) -> FontConfig | None:
        """Return the font configuration used to create the engine, if any."""
        return self._fonts

    @property
    def engine(self) -> _NativeEngine:
        """Return the native engine, creating it on first use."""
        return self.ensure_engine()

    def ensure_engine(self) -> _NativeEngine:
        """Create the native engine on first use and return it."""
        if self._engine is None:
            try:
                native = importlib.import_module("quippy._native")

            except ModuleNotFoundError as error:
                raise ImportError(
                    "the quippy._native extension is not built; build it before using the default text measurer"
                ) from error

            config = self._fonts if self._fonts is not None else FontConfig()

            self._engine = cast(
                _NativeEngine,
                native.NativeTextEngine(
                    system_fonts=config.system_fonts,
                    files=config.files,
                ),
            )

        return self._engine

    def cache_stats(self) -> object:
        """Return the native shaped-paragraph cache statistics."""
        return self.ensure_engine().cache_stats()

    def _intrinsic(
        self,
        method: str,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        value: float,
        direction: Direction,
    ) -> float:
        text, font, paragraph, direction = _validate_measure_params(
            text, style, paragraph, direction
        )

        kwargs = _native_layout_kwargs(text, font, paragraph, direction)
        value_name = "height" if method.endswith("_width") else "width"
        kwargs[value_name] = _validate_axis(value, value_name)

        return float(getattr(self.ensure_engine(), method)(**kwargs))

    def min_intrinsic_width(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        height: float,
        direction: Direction,
    ) -> float:
        """Return the narrowest width that avoids horizontal overflow."""
        return self._intrinsic("min_intrinsic_width", text, style, paragraph, height, direction)

    def max_intrinsic_width(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        height: float,
        direction: Direction,
    ) -> float:
        """Return the paragraph width when laid out unbounded."""
        return self._intrinsic("max_intrinsic_width", text, style, paragraph, height, direction)

    def min_intrinsic_height(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        width: float,
        direction: Direction,
    ) -> float:
        """Return the wrapped paragraph height at ``width``."""
        return self._intrinsic("min_intrinsic_height", text, style, paragraph, width, direction)

    def max_intrinsic_height(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        width: float,
        direction: Direction,
    ) -> float:
        """Return the wrapped paragraph height at ``width``."""
        return self._intrinsic("max_intrinsic_height", text, style, paragraph, width, direction)

    def measure(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        constraints: BoxConstraints,
        direction: Direction,
    ) -> Size:
        """Measure ``text`` constrained by ``constraints``."""
        if not isinstance(constraints, BoxConstraints):
            raise TypeError("constraints must be a BoxConstraints")

        handle = self.shape(text, style, paragraph, constraints, direction)
        size = _coerce_handle_size(handle.size)

        if size is None:
            raise TypeError("native shaped paragraph returned an invalid size")

        return constraints.constrain(size)

    def shape(
        self,
        text: str,
        style: TextStyle,
        paragraph: ParagraphOptions,
        constraints: BoxConstraints,
        direction: Direction,
    ) -> ShapedParagraph:
        """Shape and lay out ``text`` for the settled constraint width."""
        if not isinstance(constraints, BoxConstraints):
            raise TypeError("constraints must be a BoxConstraints")

        text, font, paragraph, direction = _validate_measure_params(
            text, style, paragraph, direction
        )

        kwargs = _native_layout_kwargs(text, font, paragraph, direction)
        initial_width = (
            float(constraints.max_width)
            if paragraph.wrap and math.isfinite(constraints.max_width)
            else None
        )

        engine = self.ensure_engine()
        handle = engine.layout(width=initial_width, **kwargs)
        natural_width, natural_height = handle.size
        settled = constraints.constrain(Size(float(natural_width), float(natural_height)))

        if initial_width != float(settled.width):
            handle = engine.layout(width=float(settled.width), **kwargs)

        return cast(ShapedParagraph, handle)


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
            # See ``ShapedParagraph.size``.
            line_box_height = getattr(paragraph, "line_box_height", None)

            if line_box_height is None:
                size = _coerce_handle_size(getattr(paragraph, "size", None))

                if size is None:
                    raise TypeError("shaped paragraph must have a Size size")

                line_box_height = size.height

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

        size = _coerce_handle_size(getattr(handle, "size", None))

        if size is None:
            raise TypeError("TextMeasurer.shape must return a handle with a Size size")

        ctx.record_shaped_paragraph(handle)

        return ctx.constraints.constrain(size)
