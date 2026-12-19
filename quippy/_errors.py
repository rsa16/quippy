"""Internal cleanup-error aggregation helpers."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


def _append_error(primary: BaseException | None, error: BaseException) -> BaseException:
    if primary is None:
        return error

    if hasattr(primary, "add_note"):
        primary.add_note(f"additional teardown error: {error!r}")

    return primary


class ErrorCollector:
    """Run cleanup steps in order while preserving every failure."""

    __slots__ = ("first",)

    def __init__(self) -> None:
        self.first: BaseException | None = None

    def attempt(self, action: Callable[[], Any]) -> None:
        try:
            action()
        except BaseException as error:
            self.first = _append_error(self.first, error)

    def raise_if_any(self) -> None:
        if self.first is not None:
            raise self.first
