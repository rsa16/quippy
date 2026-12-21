# Style Guide

Quippy follows [PEP 8](https://peps.python.org/pep-0008/) and the [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html). This guide adds rules that are specific to Quippy alongside some opinionated design choices that we can't use tools to enforce. If this guide disagrees with the base guides, follow this guide.

The main goal is readable code. Prefer simple, clear code over clever code, and prefer a small, explicit API over a large, implicit one. See [docs/architecture.md](docs/architecture.md) for our reasoning.

## Python and imports

- Use Python 3.12 or newer syntax
- Import abstract types from `collections.abc`, such as `Callable`, `Iterator`, and `Generator`.
- Keep `from __future__ import annotations` in typed modules under `quippy/`. It delays annotation evaluation and keeps forward references readable. Modules without annotations can omit it.
- Use relative imports inside `quippy/`. Use absolute imports in `tests/` and `scripts/`.
- Put imports at the top of a module in production code and tests. Use a local import only to break an import cycle, defer an optional or heavy dependency, or test import behavior.
- Keep names beginning with `_` private to their module. Do not import them from another module, except for the documented `quippy.testing` harness hooks described in [docs/architecture.md](docs/architecture.md).
- Private implementation modules and subpackages, such as `quippy.widgets._compose`, `quippy.runtime._layout`, and `quippy._internal`, may be imported only by code in the package that owns them. Shared helpers in these modules must not begin with `_`.
- Tests should import public package interfaces, not private modules or names. See [docs/architecture.md](docs/architecture.md) and [docs/adr/0001-public-package-interfaces.md](docs/adr/0001-public-package-interfaces.md).

```python
# Bad: a local import hides the dependency
def test_signal_set_queues_effects():
    from quippy.reactive import Signal

    signal = Signal(0)
    ...


# Good
from quippy.reactive import Signal

pytestmark = pytest.mark.harness


def test_signal_set_queues_effects() -> None:
    signal = Signal(0)
    ...
```

## Naming and vocabulary

The following describes some of the vocabulary Quippy uses. Try not to use alternate names in identifiers, docstrings, tests, or filenames.
- `Signal`, `Computed`, and `Effect` are reactive primitives.
- `Composite` builds a `Widget spec`. Use `build` or `compose`
- `State` is local state owned by a node.
- A `Widget spec` describes a widget. A `Node` is its retained runtime identity.
- `Reconcile` updates nodes.
- `Build` runs composition. `Reactive commit` applies effects. `Frame` turns dirty state into pixels. `Layout pass` measures and places widgets.
- `Display list`, `Platform backend`, `Renderer backend`, `Text measurer`, and `Test harness` name the painting and runtime boundaries.

Use normal Python naming everywhere else:
- `snake_case` for modules, functions, variables, and methods.
- `PascalCase` for classes.
- `UPPER_SNAKE_CASE` for module-level constants.
- Prefix implementation details with `_`, and do not export them from any public package `__init__.py`.

```python
# Bad: misleading alternate names for existing concepts
class SignalStore:
    def render(self, state): ...


# Good: names match the runtime's concepts
class ColorBox(Composite):
    def build(self, state: State) -> Widget:
        return Box(style=SurfaceStyle(fill=state.color.value))
```

## Typing

- Every function, method, parameter, return value, and non-obvious attribute needs to be annotated with a type.
- Prefer precise domain types over `Any`, `object`, or `dict[str, Any]`.
- Use `Any` only when code talks to outside backends (`platform`, `renderer`, or `text_measurer`) that do not have a `Protocol` yet, or when a value's type is not known in advance. Once another backend appears or the expected values are clear, define a `Protocol` there instead of passing `Any` through the code.
- Test functions can omit annotations, but annotated signatures, fixtures, helpers, and harness code must pass mypy. Do not loosen the typing rules for `quippy/` just because the code is in a test.
- Do not add module-wide `disable_error_code` overrides. Fix the type, narrow it with `isinstance` or by checking a named special value that is explained in the code, or use `cast` only if the the value is an invariant type.
- `# type: ignore[code]  # reason`. Never just `# type: ignore`.

```python
# Bad: an untyped production interface and an unexplained ignore
def constrain(self, size): ...


# Good: the signature shows the expected types
def constrain(self, size: Size) -> Size: ...
```

## Docstrings and comments

Quippy uses a shorter, more direct style of docstring than Google's:

- Start every module with a short docstring explaining its purpose. Library-facing modules can include a small `Usage:` example when it makes the module easier to learn. Internal helper modules only need the purpose.
- Give public classes, functions, and interfaces a one-line summary. Add details only when the name and types do not explain the behavior.
- Use `Args:`, `Returns:`, and `Raises:` sections only when they clarify a non-obvious part of the interface. They are not required for every parameter.
- Do not add docstrings to trivial overrides, magic methods, or private helpers unless they explain a non-obvious invariant.
- Comments explain why a choice was made, a constraint, or a domain rule. They should not repeat the next line of code. Remove commented-out code.

```python
# Good: purpose plus the one non-obvious behavior
def hex(cls, value: str) -> Color:
    """Read a hex color such as ``#RRGGBB`` or ``#RRGGBBAA``."""


# Good: sections are used only when they add useful information
def constrain(self, size: Size) -> Size:
    """Clamp ``size`` between the minimum and maximum bounds.

    Raises:
        TypeError: If ``size`` is not a ``Size``.
    """


# Bad: boilerplate that adds no information
def has_tight_width(self) -> bool:
    """Get has_tight_width.

    Args:
        None.

    Returns:
        bool: Whether it is tight.
    """
```

## Errors, guards, and suppressions

 Use the standard exception types consistently:

- `TypeError` for the wrong type or shape.
- `ValueError` for the right type with an invalid value or range.
- `RuntimeError` for an invalid lifecycle, phase, thread, or state transition.
- Subclass `RuntimeError` for a custom domain exception only when callers need to distinguish that failure, such as `LayoutError`.

If callers may run into an error, describe it in the public function's docstring. Catch an error only when you know how to handle it. Cleanup code may catch `BaseException` to finish the cleanup, then re-raise the original error with its cause or an added note. If a UI operation fails, stop it, but still clean up.

Public functions should check their rules directly. Use `assert` only for things that should always be true inside the code, or to help the type checker understand a value. Do not use `assert` to check caller input.

```python
# Bad: caller input guarded only by assert
assert radius >= 0.0


# Good: explicit validation with exception
if radius < 0.0:
    raise ValueError("radius must be non-negative")
```

Fix lint and type errors rather than suppressing them. If you must ignore an error on one line, use `# noqa: RULE` or `# type: ignore[code]` and add a short reason. Do not add a global ignore without explaining it, and do not loosen `pyproject.toml` just to make code pass.

## Tests

- Start every test module with a module docstring and set `pytestmark = pytest.mark.harness`.
- Keep tests deterministic and headless. Drive the app through `quippy.testing`, including `TestHarness` and injected fakes.
- Use top-level absolute imports from public package interfaces (for example `from quippy import App`, `from quippy.widgets import Composite`, `from quippy.testing import TestHarness`) and plain test functions. Prefer names that describe the behavior being checked.
- Test through public package interfaces and injected boundaries. Do not import private `_` modules, read or change private `_` attributes, reach into runtime internals, or add test-only switches to production code.
- Assert exact values and exception types. Use `pytest.raises` with a specific exception type and, when useful, a `match=` fragment. Do not assert a blind `Exception`.
- Use the harness clock and `turn()` or `advance()` instead of `time.sleep`. Close a harness that a test starts manually. Use `finally` when cleanup is required.
- Test functions can omit annotations. Annotate helpers with non-obvious signatures so mypy checks them.

```python
# Good: observe behavior through the public harness snapshot
signals[0].set(Color(0.0, 1.0, 0.0, 1.0))
harness.turn()
assert harness.last_display_list[0].color == Color(0.0, 1.0, 0.0, 1.0)


# Bad: reach past the interface into private runtime state
assert harness._runtime._paint_dirty
```

When a test evaluates an expression only to trigger an error, assign the result to `_`, such as `_ = computed.value`.

## General Advice

- Choose modules that hide substantial behavior behind a small API instead of wrappers that only pass calls through.
- Put boundaries where behavior changes, and keep dependencies pointing inward.
- Write interfaces that name inputs, outputs, error cases, state ownership, and invariants.
- Before adding a module, boundary, or responsibility, ask whether it can be removed cleanly and whether it makes an existing module too large.
- Use Quippy's domain vocabulary

See [docs/architecture.md](docs/architecture.md) for these rules and examples.
