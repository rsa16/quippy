"""Internal UI-thread ownership checks."""

from __future__ import annotations

import threading

_ui_thread_id = threading.main_thread().ident


def require_ui_thread() -> None:
    """Raise RuntimeError when called from a thread other than the UI thread."""
    if threading.get_ident() != _ui_thread_id:
        raise RuntimeError("UI access off the UI thread")
