"""Lazily load the native image store used to decode image sources."""

from __future__ import annotations

import importlib
from typing import Any


class LazyImageStore:
    """A ``NativeImageStore`` created when the first image is decoded."""

    def __init__(self) -> None:
        self._store: Any = None

    def decode(self, source: object) -> Any:
        """Return the handle for ``source``; see ``NativeImageStore.decode``."""
        if self._store is None:
            self._store = importlib.import_module("quippy._native").NativeImageStore()

        return self._store.decode(source)
