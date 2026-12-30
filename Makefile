.PHONY: setup setup-train lint typecheck test slow check demo keys capacity

setup: ## Install the gate and its development tools
	uv sync --frozen
	docker pull --quiet postgres:17-alpine
	uv run --frozen python -m scripts.model.release fetch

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

slow: ## Tests that wait for real time limits, and the measured delay
	uv run --frozen pytest -q -m slow -s

check: lint typecheck test

keys: ## Make the keys and passwords for compose.yaml, once
	uv run --frozen python scripts/make_keys.py .local

demo: ## The same task without the gate and with it (ASK=1: you answer, MODEL=folder: the model decides)
	uv run --frozen python -m demo $(if $(ASK),--ask) $(if $(MODEL),--model "$(MODEL)")

capacity: ## The load test, with one and two gates. Takes hours; leave the machine alone meanwhile
	uv run --frozen python -m loadtest
