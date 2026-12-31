"""Paint context shared by widgets and the runtime.

This module is private to the widgets package. The runtime passes a compatible
context to each widget, but widgets do not expose it as part of their public API.
"""

from __future__ import annotations

from typing import Any, Protocol

from ..geometry import Rect


class PaintContext(Protocol):
    """The internal surface a widget uses to paint itself."""

    def rect(self) -> Rect:
        """Return the widget's paint rectangle relative to the frame offset."""
        ...

    def shaped_paragraph(self) -> object | None:
        """Return the node's shaped paragraph, if layout produced one."""
        ...

    def image(self) -> object | None:
        """Return the node's decoded image handle, if layout produced one."""
        ...

    def emit(self, command: Any, *, opacity: float = 1.0) -> None:
        """Flatten ``command`` with ``opacity`` and emit it into the active sink."""
        ...
