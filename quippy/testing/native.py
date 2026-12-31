"""Native diagnostics and offscreen rendering, loading the extension only when used."""

from __future__ import annotations

import importlib
import os
from dataclasses import dataclass
from typing import Any

from ..geometry import Direction
from ..rendering import (
    PresentOutcome,
    RendererInfo,
    RendererUnavailableError,
    RenderOutcome,
    SceneUpdate,
)
from ..style import Color
from ..widgets import DEFAULT_FONT_FAMILY, FontConfig, TextAlign, TextOverflow


@dataclass(frozen=True, slots=True)
class NativeDiagnostics:
    """Version diagnostics for the Python package and native extension."""

    package_version: str
    extension_version: str | None


def package_version() -> str:
    """Return the installed Python package version."""
    return str(importlib.import_module("quippy").__version__)


def extension_version() -> str | None:
    """Return the native extension version when it is installed."""
    try:
        native = importlib.import_module("quippy._native")
    except ModuleNotFoundError as error:
        if error.name != "quippy._native":
            raise
        return None
    return str(native.__version__)


def native_diagnostics() -> NativeDiagnostics:
    """Return both the package and extension version diagnostics."""
    return NativeDiagnostics(
        package_version=package_version(),
        extension_version=extension_version(),
    )


@dataclass(frozen=True, slots=True)
class GlyphProbe:
    """One shaped glyph. ``glyph_id`` 0 is tofu; ``color`` is the color atlas lane."""

    glyph_id: int
    x: float
    width: float
    family: str
    rtl: bool
    color: bool


@dataclass(frozen=True, slots=True)
class LineProbe:
    """One laid-out line in logical pixels, with its glyphs in visual order."""

    text: str
    x: float
    y: float
    width: float
    height: float
    baseline: float
    rtl: bool
    glyphs: tuple[GlyphProbe, ...]


@dataclass(frozen=True, slots=True)
class ParagraphProbe:
    """A shaped paragraph to draw, with the layout behind it."""

    paragraph: Any
    lines: tuple[LineProbe, ...]

    @property
    def size(self) -> tuple[float, float]:
        size: tuple[float, float] = self.paragraph.size
        return size


class TextEngineProbe:
    """Lay out text with a renderer's own engine and inspect the result."""

    def __init__(self, engine: Any) -> None:
        self._engine = engine

    def layout(
        self,
        text: str,
        *,
        width: float | None = None,
        family: str = DEFAULT_FONT_FAMILY,
        size: float = 14.0,
        weight: int = 400,
        italic: bool = False,
        line_height: float = 1.4,
        letter_spacing: float = 0.0,
        align: TextAlign = TextAlign.START,
        wrap: bool = True,
        max_lines: int | None = None,
        overflow: TextOverflow = TextOverflow.ELLIPSIS,
        direction: Direction = Direction.LTR,
    ) -> ParagraphProbe:
        """Shape ``text``; the paragraph can be drawn by this renderer only."""
        paragraph = self._engine.layout(
            text,
            family,
            size,
            weight,
            italic,
            line_height,
            letter_spacing,
            align,
            wrap,
            max_lines,
            overflow,
            direction,
            width,
        )
        lines = tuple(
            LineProbe(
                text, x, y, width, height, baseline, rtl, tuple(GlyphProbe(*g) for g in glyphs)
            )
            for text, x, y, width, height, baseline, rtl, glyphs in self._engine._inspect(paragraph)
        )
        return ParagraphProbe(paragraph, lines)

    def cache_stats(self) -> Any:
        """The shaped-paragraph cache statistics."""
        return self._engine.cache_stats()


class OffscreenRenderer:
    """A real Vulkan renderer drawing into memory, with its own text engine.

    It also has its own image store, unless given the ``image_store`` of another
    renderer to share the handles it decoded.

    ``RenderError`` (a bad command, scene reference or early readback) and
    ``DeviceLostError`` poison the renderer: every later call except ``close``
    raises ``RendererClosedError``.

    Raises:
        RendererUnavailableError: No Vulkan loader, adapter or driver.
        RendererInitError: The device or target could not be created.

    Usage:
        with OffscreenRenderer(64, 64) as renderer:
            renderer.render(())
            pixels = renderer.readback_rgba()
    """

    def __init__(
        self,
        width: int,
        height: int,
        *,
        scale: float = 1.0,
        font_config: FontConfig | None = None,
        background: Color | None = None,
        image_store: Any = None,
    ) -> None:
        fonts = FontConfig(system_fonts=False) if font_config is None else font_config
        color = Color(1.0, 1.0, 1.0, 1.0) if background is None else background
        if not isinstance(color, Color):
            raise TypeError("background must be a Color")

        native = importlib.import_module("quippy._native")
        engine = native.NativeTextEngine(fonts.system_fonts, fonts.files)
        self._text_engine = TextEngineProbe(engine)
        self._image_store = native.NativeImageStore() if image_store is None else image_store
        self._renderer: Any = native.NativeRenderer.offscreen(
            width,
            height,
            scale,
            (color.r, color.g, color.b, color.a),
            engine,
            self._image_store,
        )

    def __enter__(self) -> OffscreenRenderer:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    @property
    def text_engine(self) -> TextEngineProbe:
        """Layout probes on the engine whose paragraphs this renderer draws."""
        return self._text_engine

    @property
    def image_store(self) -> Any:
        """The store whose image handles this renderer draws."""
        return self._image_store

    @property
    def renderer_info(self) -> RendererInfo:
        """The adapter this renderer runs on."""
        info: RendererInfo = self._renderer.info
        return info

    def render(self, display_list: tuple[Any, ...]) -> RenderOutcome:
        """Draw a whole display list."""
        outcome: RenderOutcome = self._renderer.render(display_list)
        return outcome

    def update_scene(self, update: SceneUpdate) -> RenderOutcome:
        """Apply one retained transaction and draw the resulting frame."""
        outcome: RenderOutcome = self._renderer.update_scene(update)
        return outcome

    def present(self) -> PresentOutcome:
        """Present the last drawn frame; offscreen there is nothing to flip."""
        outcome: PresentOutcome = self._renderer.present()
        return outcome

    def readback_rgba(self) -> bytes:
        """Return the drawn frame as top-left origin, sRGB RGBA8 bytes."""
        data: bytes = self._renderer.readback_rgba()
        return data

    def close(self) -> None:
        """Release the renderer. Safe to call repeatedly."""
        self._renderer.close()


def vulkan_adapter_available() -> bool:
    """Whether this host has a Vulkan adapter.

    Raises:
        RendererInitError: An adapter exists but cannot create a renderer.
    """
    try:
        OffscreenRenderer(1, 1).close()
    except RendererUnavailableError:
        return False
    return True


def strict_vulkan_required() -> bool:
    """Whether ``QUIPPY_TEST_STRICT_VULKAN=1`` turns a missing adapter into a failure."""
    return os.environ.get("QUIPPY_TEST_STRICT_VULKAN") == "1"
