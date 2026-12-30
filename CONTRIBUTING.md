# Contributing to Quippy

Quippy is a Python-first retained declarative GUI framework. We welcome users who want to give back to the community by contributing to the project. Thank you for taking the time to contribute!

Also read:

- [STYLE_GUIDE.md](STYLE_GUIDE.md) for Python style, typing, docstrings, and tests.
- [docs/architecture.md](docs/architecture.md) for module boundaries and architecture rules.

## Setup

Requirements:

- `uv` for dependency management and Python installation.
- Rust toolchain (`cargo`/`rustc`) for the `quippy._native` extension.
- Python 3.12 is pinned in `.python-version`; the package supports Python `>=3.12` and CI checks Python 3.12 and 3.14.

Install the locked dependencies and local hooks:

```sh
make setup
```

`make setup` runs `uv sync --frozen` and installs the hooks. `uv.lock` is committed and should stay in sync with `pyproject.toml`; do not edit it by hand.

## Checks

Before submitting a change, run:

```sh
make check
```

`make check` runs these commands in order:

1. `make format-check` — `uv run ruff format --check .`
2. `make lint` — `uv run ruff check .`
3. `make typecheck` — `uv run mypy quippy tests`
4. `make test` — builds `quippy._native`, then runs `uv run pytest`


```sh
uv run pytest tests/test_backends.py   # one test module
uv run pytest -k test_public_exports   # one test or pattern
make format                            # apply ruff formatting
make lint
make typecheck
make test
```

Tests are deterministic and run headlessly through `quippy.testing`. They should not need a display, network access, sleeps, or a GPU.

## Hooks and CI

`make setup` installs two hook stages:

- **Pre-commit:** ruff format, ruff check, and mypy on staged Python files.
- **Pre-push:** the full `make check`.

Do not bypass hooks unless there is an emergency.

Security commands:

```sh
make secret-scan   # gitleaks full-history scan
make audit         # dependency audit from uv.lock
```

- A gitleaks finding fails the check. If a finding is a false positive, add it to `.gitleaks.toml` with a reason. Do not add broad ignore patterns.
- `make audit` checks locked runtime dependencies with pip-audit and uses OSV to determine advisory severity. High or critical findings, and findings with unknown severity, fail the check. Moderate and low findings are reported as advisories. Record accepted advisories in `audit-exceptions.toml` with `id`, `owner`, `reason`, and `review_date`; they are reported as `ACCEPTED`. Do not auto-fix dependencies or make major upgrades during an audit.

## Change expectations

- Keep changes focused and tied to a specific behavior. Add or update tests for every behavior change, bug fix, and invariant.
- Follow [STYLE_GUIDE.md](STYLE_GUIDE.md). Production code must have complete type annotations and pass strict type checks. Test functions may omit annotations, but annotated test code must still type-check.
- Follow [docs/architecture.md](docs/architecture.md). Preserve the dependency direction, make interfaces clear, and test through public APIs rather than private state or switches added only for tests.
- Use `pyproject.toml` as the source of truth for formatter, linter, and type-checker settings. Fix violations where possible. If an inline suppression is necessary, include the rule code and a short reason.
- Update docstrings and documentation when an interface changes. Keep examples runnable and use Quippy's domain terms.
