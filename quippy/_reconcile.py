"""Compare widget specs and flag scopes for what needs to be invalidated.

The current supported invalidation scopes are are layout, paint,
semantics, and pointer dispatch. These names are available in this
package, but not from ``quippy``.
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields, is_dataclass

from .reactive import values_equal
from .style import Style
from .widget import Composite, Layout, Widget

_BASE_FIELDS = ("modifiers", "behaviors", "style", "hit_slop", "semantics")
_LAYOUT_EXCLUDED_FIELDS = ("children",)


@dataclass(frozen=True, slots=True)
class DirtyEffects:
    """Flags for the parts of a widget that need to be invalidated."""

    layout: bool = False
    paint: bool = False
    semantics: bool = False
    dispatch: bool = False

    def __bool__(self) -> bool:
        return self.layout or self.paint or self.semantics or self.dispatch


@dataclass(frozen=True, slots=True)
class SpecChange:
    """The effects of changing between two widget specs of the same type."""

    effects: DirtyEffects = field(default_factory=DirtyEffects)
    props_changed: bool = False


def _widget_fields_equal(
    old: Widget,
    new: Widget,
    *,
    exclude: tuple[str, ...] = (),
) -> bool:
    if not is_dataclass(new):
        return True

    for item in fields(new):
        if item.name in exclude:
            continue
        if not values_equal(getattr(old, item.name), getattr(new, item.name)):
            return False

    return True


def _style_measure_projection(style: Style | None) -> object:
    if isinstance(style, Style):
        return style.measure_projection()

    return None


def _classify_fields(
    old: Widget,
    new: Widget,
    *,
    include: tuple[str, ...] | None = None,
    exclude: tuple[str, ...] = (),
) -> DirtyEffects:
    if not is_dataclass(new):
        return DirtyEffects()

    layout = False
    paint = False
    semantics = False
    dispatch = False
    included = None if include is None else set(include)

    for item in fields(new):
        if included is not None and item.name not in included:
            continue
        if item.name in exclude:
            continue

        old_value = getattr(old, item.name)
        new_value = getattr(new, item.name)
        if values_equal(old_value, new_value):
            continue

        if item.name == "semantics":
            semantics = True
            paint = True
        elif item.name in ("behaviors", "hit_slop"):
            dispatch = True
        elif item.name == "style":
            paint = True
            if not values_equal(
                _style_measure_projection(old_value),
                _style_measure_projection(new_value),
            ):
                layout = True
        else:
            layout = True
            paint = True

    return DirtyEffects(
        layout=layout,
        paint=paint,
        semantics=semantics,
        dispatch=dispatch,
    )


def classify_widget_change(old: Widget, new: Widget) -> SpecChange:
    """Compare two same-type widget specs and report their update effects."""
    if isinstance(new, Composite):
        props_changed = not _widget_fields_equal(old, new, exclude=_BASE_FIELDS)
        effects = _classify_fields(old, new, include=_BASE_FIELDS)
        return SpecChange(effects=effects, props_changed=props_changed)

    if isinstance(new, Layout):
        effects = _classify_fields(old, new, exclude=_LAYOUT_EXCLUDED_FIELDS)
        return SpecChange(effects=effects)

    effects = _classify_fields(old, new)
    return SpecChange(effects=effects)
