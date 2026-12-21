"""Frame scheduling state and rules.

This module handles frame requests, the next deadline, frame callbacks, and
the frame clock. It decides when frames are due and advances the clock.
``Runtime`` delegates scheduling to this module, while ``App`` passes the next
deadline to the platform backend. These names are available within the package
but are not exported from ``quippy``.
"""

from __future__ import annotations

import math
from collections.abc import Callable

FrameCallback = Callable[[float, float], float | None]


def _validate_deadline(deadline: float) -> float:
    if isinstance(deadline, bool) or not isinstance(deadline, (int, float)):
        raise TypeError("frame deadline must be a number or None")

    value = float(deadline)

    if not math.isfinite(value):
        raise ValueError("frame deadline must be finite")

    return value


class FrameScheduling:
    """Track frame requests, deadlines, callbacks, and frame clock state."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._requested = False
        self._deadline: float | None = None
        self._callback: FrameCallback | None = None
        self._last_frame_time: float | None = None

    @property
    def nearest_deadline(self) -> float | None:
        """The next frame deadline, or None when no frame is pending."""
        return self._deadline

    def request_frame(self) -> None:
        """Request a frame for the next turn."""
        self._requested = True

    def schedule_frame(self, deadline: float | None) -> None:
        """Set the next deadline on the backend's monotonic clock."""
        self._deadline = None if deadline is None else _validate_deadline(deadline)

    def set_frame_callback(self, callback: FrameCallback | None) -> None:
        """Register a callback to run before reactive updates are flushed."""
        if callback is not None and not callable(callback):
            raise TypeError("frame callback must be callable or None")

        self._callback = callback

    def take_requested(self) -> bool:
        """Return and clear the pending frame request."""
        requested = self._requested
        self._requested = False
        return requested

    def is_due(self, *, work_pending: bool = False) -> bool:
        """Return whether a frame should run now."""
        if work_pending or self._requested:
            return True

        return self._deadline is not None and self._clock() >= self._deadline

    def advance(self) -> None:
        """Advance the clock and schedule the callback's next deadline."""
        now = self._clock()
        callback = self._callback

        if callback is not None:
            last = self._last_frame_time
            delta = 0.0 if last is None else max(0.0, now - last)
            self._last_frame_time = now
            next_deadline = callback(now, delta)
            self._deadline = None if next_deadline is None else _validate_deadline(next_deadline)
        elif self._deadline is not None and now >= self._deadline:
            self._deadline = None

    def reset(self) -> None:
        """Clear all pending frame state."""
        self._requested = False
        self._deadline = None
        self._callback = None
        self._last_frame_time = None
