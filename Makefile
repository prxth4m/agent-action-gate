.PHONY: setup setup-train lint typecheck test check

setup: ## Install the gate and its development tools
	uv sync --frozen

setup-train: ## Also install the training packages (about 5 GB unless cached)
	uv sync --frozen --group train

lint:
	uv lock --check
	uv run --frozen ruff check .
	uv run --frozen ruff format --check .

typecheck:
	uv run --frozen mypy

test:
	uv run --frozen pytest -q

check: lint typecheck test
