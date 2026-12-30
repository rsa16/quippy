.PHONY: setup native native-test native-check check format format-check lint typecheck test audit secret-scan

setup:
	uv sync --frozen
	uv run pre-commit install --hook-type pre-commit --hook-type pre-push

native:
	uv run python scripts/build_native.py

native-test:
	cargo test --workspace --release

native-check:
	cargo fmt --all -- --check
	cargo clippy --workspace --all-targets -- -D warnings
	cargo test --workspace --release

format:
	uv run ruff format .

format-check:
	uv run ruff format --check .

lint:
	uv run ruff check .

typecheck:
	uv run mypy quippy tests

test: native
	uv run pytest

check: format-check lint typecheck native-check test

audit:
	uv run python scripts/audit.py

secret-scan:
	gitleaks git --no-banner .
