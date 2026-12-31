"""Private shared validation, threading, cleanup, and framework coordination helpers."""

from ._composition import (
    ComposeContext,
    WidgetSpec,
    consume_composition,
    emit_composition,
    in_composition,
    pop_composition,
    push_composition,
)
from ._errors import ErrorCollector
from ._images import LazyImageStore
from ._reactive import (
    Computed,
    Effect,
    Signal,
    batch,
    build_scope,
    discard_effects,
    flush_effects,
    has_pending_effects,
    hook_scope,
    layout_scope,
    paint_scope,
    untrack,
    values_equal,
)
from ._theme import ThemeProvider, current_theme_provider, theme_scope
from ._threading import require_ui_thread
from ._validation import finite, non_negative

__all__ = [
    "ComposeContext",
    "Computed",
    "Effect",
    "ErrorCollector",
    "LazyImageStore",
    "Signal",
    "ThemeProvider",
    "WidgetSpec",
    "batch",
    "build_scope",
    "consume_composition",
    "current_theme_provider",
    "discard_effects",
    "emit_composition",
    "finite",
    "flush_effects",
    "has_pending_effects",
    "hook_scope",
    "in_composition",
    "layout_scope",
    "non_negative",
    "paint_scope",
    "pop_composition",
    "push_composition",
    "require_ui_thread",
    "theme_scope",
    "untrack",
    "values_equal",
]
