"""Accessibility semantics values and a read-only semantics tree.

Widgets attach a ``Semantics`` value through ``Widget.semantics``. The runtime
builds a read-only semantics tree after each commit. Widgets with semantics are
leaves, so their descendants are left out.

Usage:
    Semantics(role=SemanticsRole.BUTTON, label="Play")
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .geometry import Rect


class SemanticsRole(Enum):
    """The accessibility role attached to a widget's semantics."""

    NONE = "none"
    TEXT = "text"
    BUTTON = "button"
    SLIDER = "slider"
    CHECKBOX = "checkbox"
    IMAGE = "image"


def _optional_text(value: object, name: str) -> str | None:
    if value is None:
        return None

    if not isinstance(value, str):
        raise TypeError(f"{name} must be a string or None")

    return value


def _bool(value: object, name: str) -> bool:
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

        object.__setattr__(self, "label", _optional_text(self.label, "label"))
        object.__setattr__(self, "value", _optional_text(self.value, "value"))
        object.__setattr__(self, "hint", _optional_text(self.hint, "hint"))
        object.__setattr__(self, "enabled", _bool(self.enabled, "enabled"))
        object.__setattr__(self, "selected", _bool(self.selected, "selected"))


@dataclass(frozen=True, slots=True)
class SemanticsNode:
    """A read-only node in the semantics tree."""

    role: SemanticsRole = SemanticsRole.NONE
    label: str | None = None
    value: str | None = None
    hint: str | None = None
    enabled: bool = True
    selected: bool = False
    rect: Rect = field(default_factory=Rect)
    children: tuple[SemanticsNode, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.role, SemanticsRole):
            raise TypeError("role must be a SemanticsRole")

        object.__setattr__(self, "label", _optional_text(self.label, "label"))
        object.__setattr__(self, "value", _optional_text(self.value, "value"))
        object.__setattr__(self, "hint", _optional_text(self.hint, "hint"))
        object.__setattr__(self, "enabled", _bool(self.enabled, "enabled"))
        object.__setattr__(self, "selected", _bool(self.selected, "selected"))

        if not isinstance(self.rect, Rect):
            raise TypeError("rect must be a Rect")

        try:
            children = tuple(self.children)
        except TypeError as error:
            raise TypeError("children must be an iterable of SemanticsNode") from error

        for child in children:
            if not isinstance(child, SemanticsNode):
                raise TypeError("children must contain only SemanticsNode values")

        object.__setattr__(self, "children", children)


@dataclass(frozen=True, slots=True)
class SemanticsTree:
    """A read-only snapshot of the semantics tree."""

    root: SemanticsNode | None = None

    def __post_init__(self) -> None:
        if self.root is not None and not isinstance(self.root, SemanticsNode):
            raise TypeError("root must be a SemanticsNode or None")
