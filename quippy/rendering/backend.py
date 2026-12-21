"""Rendering backend outcome enums."""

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
