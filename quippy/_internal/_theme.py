"""Private ambient theme provider stack shared between packages."""

from __future__ import annotations

from collections.abc import Callable, Generator
from contextlib import contextmanager
from contextvars import ContextVar

ThemeProvider = Callable[[], object]

_theme_providers: ContextVar[tuple[ThemeProvider, ...]] = ContextVar(
    "quippy_theme_providers", default=()
)


@contextmanager
def theme_scope(provider: ThemeProvider) -> Generator[None]:
    """Run a block with ``provider`` as the nearest ambient theme source."""
    token = _theme_providers.set((*_theme_providers.get(), provider))
    try:
        yield
    finally:
        _theme_providers.reset(token)


def current_theme_provider() -> ThemeProvider | None:
    """Return the nearest active theme provider, or None outside a scope."""
    stack = _theme_providers.get()
    return stack[-1] if stack else None
