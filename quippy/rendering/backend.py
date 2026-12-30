"""Rendering backend outcome enums and error hierarchy."""

from __future__ import annotations

from enum import Enum


class RenderOutcome(Enum):
    """Whether the renderer drew the display list."""

    DRAWN = "drawn"
    SKIPPED = "skipped"


class PresentOutcome(Enum):
    """Whether the surface was presented or needs another paint."""

    PRESENTED = "presented"
    REPAINT_REQUESTED = "repaint_requested"
    SKIPPED = "skipped"


class RendererError(RuntimeError):
    """Base error for native renderer and text-engine failures."""


class RendererUnavailableError(RendererError):
    """No usable Vulkan loader, adapter, or ICD is available."""


class RendererInitError(RendererError):
    """Renderer or bundled-font initialization failed."""


class DeviceLostError(RendererError):
    """The GPU device was lost."""


class RendererClosedError(RendererError):
    """The renderer is closed or poisoned."""


class RenderError(RendererError):
    """Display-list validation, atlas, handle, or panic translation failure."""
