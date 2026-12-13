# rt-ai — единый клиент шлюза ИИ (ADR-0035). Инструменты — как packages/rt-bus: uv, ruff, mypy, pytest. Базы и Docker не нужны.

SHELL := /bin/bash
.DEFAULT_GOAL := help

.PHONY: help
help: ## Список целей
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

.PHONY: install
install: ## Зависимости (uv sync --frozen)
	uv sync --frozen

.PHONY: check
check: install ## ruff, mypy --strict, pytest
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy rt_ai tests
	uv run pytest
