"""Types used by rendering backends, including outcomes and errors."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol

from ..style import Color
from .display_list import SceneUpdate


class RenderOutcome(Enum):
    """Result of rendering: ``DRAWN`` for a frame, ``SKIPPED`` when none was drawn."""

    DRAWN = "drawn"
    SKIPPED = "skipped"


class PresentOutcome(Enum):
    """Result of presenting a frame on the surface.

    ``PRESENTED`` means the frame was shown. ``REPAINT_REQUESTED`` means the
    surface was reconfigured and should be redrawn immediately. ``SKIPPED``
    means there was no frame waiting to present.
    """

    PRESENTED = "presented"
    REPAINT_REQUESTED = "repaint_requested"
    SKIPPED = "skipped"


@dataclass(frozen=True, slots=True)
class RendererInfo:
    """Adapter, backend, and presentation settings selected for a renderer."""

    adapter_name: str
    backend: str
    device_type: str
    surface_format: str
    present_mode: str | None


class RendererBackend(Protocol):
    """Operations the runtime needs from a renderer.

    A ``RenderError`` or ``DeviceLostError`` leaves the renderer unusable. Later
    calls, other than ``close``, raise ``RendererClosedError``.
    """

    def create(
        self,
        descriptor: Any,
        *,
        width_px: int,
        height_px: int,
        scale: float,
        vsync: bool,
        background: Color,
    ) -> None:
        """Initialize rendering for this platform surface at the given size and scale."""
        ...

    def resize(self, *, width_px: int, height_px: int, scale: float) -> None:
        """Set the surface size in pixels and the logical-to-pixel scale."""
        ...

    def render(self, display_list: tuple[Any, ...]) -> RenderOutcome:
        """Render all commands in ``display_list`` without changing the retained scene."""
        ...

    def update_scene(self, update: SceneUpdate) -> RenderOutcome:
        """Apply the fragment and scene-entry changes in ``update`` and draw the new frame."""
        ...

    def present(self) -> PresentOutcome:
        """Show the most recently drawn frame on the surface."""
        ...

    def close(self) -> None:
        """Release renderer resources. Calling this more than once is safe."""
        ...


class RendererError(RuntimeError):
    """Base class for errors raised by the renderer and text engine."""


class RendererUnavailableError(RendererError):
    """Vulkan cannot be used because its loader, adapter, or driver is unavailable."""


class RendererInitError(RendererError):
    """The renderer or its bundled font could not be initialized."""


class DeviceLostError(RendererError):
    """The GPU device was lost while rendering."""


class RendererClosedError(RendererError):
    """An operation was attempted after the renderer closed or became unusable."""


class RenderError(RendererError):
    """Invalid display data or a renderer failure prevented drawing."""
