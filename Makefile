.PHONY: setup check format format-check lint typecheck test audit secret-scan

setup:
	uv sync --frozen
	uv run pre-commit install --hook-type pre-commit --hook-type pre-push

format:
	uv run ruff format .

format-check:
	uv run ruff format --check .

lint:
	uv run ruff check .

typecheck:
	uv run mypy quippy tests

test:
	uv run pytest

check: format-check lint typecheck test

audit:
	uv run python scripts/audit.py

secret-scan:
	gitleaks git --no-banner .
