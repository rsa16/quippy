"""Internal numeric validation helpers shared by value objects."""

from __future__ import annotations

import math


def finite(value: float, name: str) -> float:
    """Validate and return a finite numeric value as a float.

    Raises:
        TypeError: If ``value`` is not an int or float (booleans excluded).
        ValueError: If ``value`` is NaN or infinite.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number")

    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{name} must be finite")

    return result


def non_negative(value: float, name: str) -> float:
    """Validate and return a finite, non-negative numeric value as a float.

    Raises:
        TypeError: If ``value`` is not an int or float (booleans excluded).
        ValueError: If ``value`` is negative, NaN, or infinite.
    """
    result = finite(value, name)
    if result < 0.0:
        raise ValueError(f"{name} must be non-negative")

    return result
