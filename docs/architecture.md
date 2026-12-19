# Architecture

Quippy is a retained declarative GUI framework. It keeps a tree of widgets, updates only the parts that changed, and provides a deterministic headless test harness. This document explains how the code is organized and what to keep in mind when changing it.

## How the code fits together

The package has three kinds of modules:

- **Value modules** hold small, reusable objects such as geometry, colors, constraints, and reactive values.
- **Feature modules** build on those values. They include style, semantics, painting, widgets, and runtime behavior.
- **Application modules** connect the framework to a real application or to the test harness.

The dependency rule is simple: higher-level code may use lower-level code, but lower-level code must not reach back up. The intended flow is:

```mermaid
flowchart TD
    app_testing["app, testing"] --> runtime["runtime"]
    runtime --> feature["style, semantics, paint, widget"]
    feature --> values["geometry, reactive<br/>plus internal helpers"]
    adapters["Platform / Renderer / Text measurer adapters"] --> runtime
```

An arrow points to a dependency. For example, `runtime` may use `geometry`, `reactive`, and the other value modules. `app` and `testing` may use `runtime`. The modules in each row should also avoid circular dependencies. For example, `paint` may import `style`, and `widget` may import `reactive` and `geometry`.

The rules are:

- `geometry`, `reactive`, `style`, `semantics`, `paint`, and `widget` must not import `runtime`, `app`, or `testing`.
- `runtime` may use those modules. It receives platform, renderer, and text measurement implementations through its public interface.
- `app` and `testing` may use `runtime`. Production code must not import `testing`.
- `quippy/__init__.py` only re-exports the public API. Adding a re-export is an API change, so it should be deliberate.

### Private helpers

Names beginning with `_` are private to the module that defines them. Do not import a private helper from another module.

When several modules need the same helper, put it in a package-internal module such as `_validation.py`, `_threading.py`, or `_errors.py`. The helper's name should not start with `_`, because the module itself marks it as internal. These modules are importable only from inside `quippy/` and are not re-exported from `quippy/__init__.py`.

The test harness is the one exception to private-access rules. `testing.py` may use private `App` and `Runtime` hooks such as `_start`, `_runtime`, `_turn`, `_sync_deadline`, and `_shutdown` to implement `TestHarness`. Those hooks are not public API. Code outside `quippy/`, including tests, must use public symbols and must not read or change `_` attributes.

```python
# Bad: a leaf module reaches upward and into a private helper
from .runtime import Runtime
from .geometry import _finite


# Good: shared validation is in a package-internal module
from ._validation import finite
```

## Public contracts

A public function or class should make these four things clear:

1. **Types and values** — the accepted types, units such as logical pixels, optional values, collection shapes, and whether a returned value aliases mutable state.
2. **Failure behavior** — what can fail, how failure is reported, and which failures are programming errors.
3. **State ownership** — which code may change a value, how long it lives, and whether callers share it with the module.
4. **Invariants** — what remains true before and after a call, including ordering, repeated-call behavior, thread restrictions, and valid states.

Put facts that affect how callers use a module in its docstring or other public documentation. If callers have to read the implementation or discover a behavior by triggering it, the contract is hidden.

Examples:

- `BoxConstraints` is immutable. Its constructor rejects non-numeric bounds with `TypeError`, and rejects negative, NaN, or reversed bounds with `ValueError`. Maximums may be `math.inf`, but minimums must be finite. Its operations return new values and do not mutate their inputs.
- `Signal[T]` belongs to the UI thread. `.set()` compares values, stores a changed value, and queues dependent effects. It does not run effects immediately. Writes during build, layout, or paint raise `RuntimeError`. Reactive reads during paint are forbidden. Effects run when the reactive changes are committed.
- `State` owns the effects created by `state.effect()`. `dispose()` removes those effects and disposes them. It is safe to call more than once, but raises `RuntimeError` when called from another thread.
- `TestHarness` runs an `App` one turn at a time with injected fake backends. It exposes read-only snapshots of the node tree, semantics tree, and display lists. It reports fatal UI errors and still completes teardown.

```python
# Bad: the contract is hidden behind a vague docstring
def dispose(self) -> None:
    """Dispose."""


# Good: ownership, lifetime, and failure behavior are stated
def dispose(self) -> None:
    """Unsubscribe owned effects; safe to call more than once.

    Raises:
        RuntimeError: If called off the UI thread.
    """
```

Use the error rules in [STYLE_GUIDE.md](../STYLE_GUIDE.md):

- `TypeError` for a wrong type.
- `ValueError` for an invalid value.
- `RuntimeError` for an illegal lifecycle or phase change.
- A domain-specific `RuntimeError` subclass only when callers need to distinguish one failure from another.

A failed UI operation is fatal. Cleanup must still finish, and the original exception should propagate. If cleanup also fails, chain it to the original exception or record it in the exception details.

## Keeping modules useful

Before adding or keeping a module, ask whether it removes complexity or merely adds another name. If deleting the module makes the code simpler, it probably does not earn its place. If deleting it makes the same complexity appear in every caller, it is doing useful work.

Prefer modules with a small interface and substantial behavior inside:

- Keep the interface small and hide the complicated parts.
- Callers and tests should use the same public interface. If a test has to reach past it, the module's boundary is probably wrong.
- Accept dependencies from callers rather than creating hidden ones.
- Return results rather than changing hidden state.
- Small internal boundaries are fine when they help the implementation or its tests. They are not part of the external API.

```python
# Bad: a thin wrapper that adds a name but no useful behavior
def set_signal_value(signal: Signal[T], value: T) -> None:
    signal.set(value)


# Good: callers use the Signal interface directly
signal.set(value)
```

### Where behavior can vary

A boundary is useful when behavior can change without changing the code around it. Add one only when there is a real reason:

- A second implementation already exists.
- An external dependency such as a platform, renderer, or text measurer needs to be replaced.
- The test harness needs to substitute behavior.

Do not add a protocol, hook, or factory for one concrete implementation with no real variation. Start with concrete code and hide its details. Put the interface at the boundary and let each implementation satisfy it. Never add a test-only branch or flag to production code.

```python
# Bad: production code carries a test switch
class RendererBackend:
    testing: bool = False


# Good: the backend is an implementation injected at the boundary
harness = TestHarness(App(root, platform=platform, renderer=renderer))
```

## Avoiding oversized modules

A large module is not automatically a bad module. What matters is whether its interface gives callers useful behavior without exposing unnecessary details. A module that contains everything can still have a small interface, but it may also hide unrelated responsibilities that are tightly coupled to each other.

Before adding a responsibility, ask whether it makes callers' lives simpler or only makes the module larger. If callers must understand the new responsibility to use the module safely, the interface has grown. Prefer a separate module at a clear boundary, or hide the responsibility behind an existing interface.

Use these as review prompts, not lint rules:

- A function around 60 lines or more, or nesting deeper than about three levels.
- A module around 400 lines or more
- A module or class that keeps gaining unrelated methods or state.

When one of these prompts applies, look for a missing boundary or a responsibility that belongs elsewhere. Do not split code mechanically. A good split concentrates related changes and tests in one place and gives callers more useful behavior through a smaller interface.

Prefer composition over inheritance, except for the existing `Widget` hierarchy (`Leaf`, `Layout`, `Composite`) and the `Style` base. Do not add abstractions for one implementation.

## Testing through the public interface

Tests should use the same interface that callers use. If the interface is preserved, a refactor should not require changing the tests.

- Run applications through `quippy.testing.TestHarness` and injected fake backends.
- Use read-only snapshots and display lists for assertions.
- Do not inspect private runtime state, patch private attributes, or add production switches for tests.
- Test invariants, failure behavior, ownership, ordering, and lifecycle behavior through the public interface.
- Production and headless fake backends are two implementations of the same backend boundary, so test them through that boundary.
- Tests must be deterministic and headless. Do not use a display, network, wall-clock sleeps, or GPU. Use the harness clock and turn methods.

```python
# Bad: depends on private implementation state
assert harness._runtime._paint_dirty


# Good: observes committed behavior through the public interface
signals[0].set(Color(0.0, 1.0, 0.0, 1.0))
harness.turn()
assert harness.last_display_list[0].color == Color(0.0, 1.0, 0.0, 1.0)
```

## Review checklist

Before adding or changing a module, interface, or behavior boundary:

1. Ask whether the module or responsibility removes complexity.
2. Name the boundary and show what can vary across it. Do not add one for a hypothetical case.
3. Write the contract: types, failure behavior, state ownership, and invariants.
4. Check dependency direction and `_` privacy. A low-level module must not depend on one above it.
5. Keep the interface small and test through it. Use injected implementations where they exist.
6. Use the framework's domain terms in names, docstrings, tests, and examples.
