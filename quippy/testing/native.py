"""Native diagnostics and offscreen rendering, loading the extension only when used."""

from __future__ import annotations

import importlib
import os
from dataclasses import dataclass
from typing import Any

from ..rendering import (
    PresentOutcome,
    RendererInfo,
    RendererUnavailableError,
    RenderOutcome,
    SceneUpdate,
)
from ..style import Color
from ..widgets import FontConfig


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


class OffscreenRenderer:
    """A real Vulkan renderer drawing into memory, with its own text engine.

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
    ) -> None:
        fonts = FontConfig(system_fonts=False) if font_config is None else font_config
        color = Color(1.0, 1.0, 1.0, 1.0) if background is None else background
        if not isinstance(color, Color):
            raise TypeError("background must be a Color")

        native = importlib.import_module("quippy._native")
        self._renderer: Any = native.NativeRenderer.offscreen(
            width,
            height,
            scale,
            (color.r, color.g, color.b, color.a),
            native.NativeTextEngine(fonts.system_fonts, fonts.files),
            native.NativeImageStore(),
        )

    def __enter__(self) -> OffscreenRenderer:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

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
