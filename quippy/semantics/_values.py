"""Semantics role and value objects."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class SemanticsRole(Enum):
    """The accessibility role attached to a widget's semantics."""

    NONE = "none"
    TEXT = "text"
    BUTTON = "button"
    SLIDER = "slider"
    CHECKBOX = "checkbox"
    IMAGE = "image"


def validate_optional_text(value: object, name: str) -> str | None:
    """Validate an optional string semantics field."""
    if value is None:
        return None

    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string or None")

    return value


def validate_bool(value: object, name: str) -> bool:
    """Validate a boolean semantics field."""
    if not isinstance(value, bool):
        raise TypeError(f"{name} must be a bool")

    return value


@dataclass(frozen=True, slots=True)
class Semantics:
    """An immutable description of a widget's semantic meaning."""

    role: SemanticsRole = SemanticsRole.NONE
    label: str | None = None
    value: str | None = None
    hint: str | None = None
    enabled: bool = True
    selected: bool = False

    def __post_init__(self) -> None:
        if not isinstance(self.role, SemanticsRole):
            raise TypeError("role must be a SemanticsRole")

        object.__setattr__(self, "label", validate_optional_text(self.label, "label"))
        object.__setattr__(self, "value", validate_optional_text(self.value, "value"))
        object.__setattr__(self, "hint", validate_optional_text(self.hint, "hint"))
        object.__setattr__(self, "enabled", validate_bool(self.enabled, "enabled"))
        object.__setattr__(self, "selected", validate_bool(self.selected, "selected"))
