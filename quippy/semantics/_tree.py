"""Read-only semantics tree snapshot values."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..geometry import Rect
from ._values import SemanticsRole, validate_semantics_fields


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
