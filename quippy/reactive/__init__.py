"""Signals and effects.

``Signal`` holds a value and tells dependent ``Effect`` callbacks when that
value changes. ``Computed`` derives cached values lazily from other reactive
values. Use ``batch`` to defer and flush effect runs, and ``untrack`` to read
values without subscribing.

Widget code usually creates effects with ``State.effect`` and lets ``App`` run
them. Use these classes directly when you need reactive behavior outside the
usual widget path.

Usage:
    signal = Signal(0)
    effect = Effect(lambda: print(signal.value))
    signal.set(1)
    with batch():
        pass
"""

from .._internal import Computed, Effect, Signal, batch, untrack

__all__ = ["Computed", "Effect", "Signal", "batch", "untrack"]
