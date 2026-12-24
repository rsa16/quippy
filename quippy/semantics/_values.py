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


def validate_semantics_fields(
    *,
    label: object,
    value: object,
    hint: object,
    enabled: object,
    selected: object,
) -> tuple[str | None, str | None, str | None, bool, bool]:
    """Validate the fields shared by semantics descriptors and tree nodes."""
    return (
        validate_optional_text(label, "label"),
        validate_optional_text(value, "value"),
        validate_optional_text(hint, "hint"),
        validate_bool(enabled, "enabled"),
        validate_bool(selected, "selected"),
    )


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

        label, value, hint, enabled, selected = validate_semantics_fields(
            label=self.label,
            value=self.value,
            hint=self.hint,
            enabled=self.enabled,
            selected=self.selected,
        )
        object.__setattr__(self, "label", label)
        object.__setattr__(self, "value", value)
        object.__setattr__(self, "hint", hint)
        object.__setattr__(self, "enabled", enabled)
        object.__setattr__(self, "selected", selected)
