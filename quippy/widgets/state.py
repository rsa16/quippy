"""Node-owned component state."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from .._internal import require_ui_thread
from ..reactive import Effect


class State:
    """A node's local signals and effects."""

    def __init__(self) -> None:
        require_ui_thread()
        self._effects: list[Effect] = []
        self._disposed = False

    def effect(self, fn: Callable[[], Any]) -> Effect:
        """Create an effect owned by this node. It is disposed with the node."""
        require_ui_thread()
        effect = Effect(fn)
        self._effects.append(effect)
        return effect

    def dispose(self) -> None:
        require_ui_thread()
        if self._disposed:
            return

        self._disposed = True
        effects = self._effects
        self._effects = []
        for effect in effects:
            effect.dispose()
