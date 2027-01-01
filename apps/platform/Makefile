# Платформа (SPA + BFF) — команды разработки (docs/systems/platform/CONVENTIONS.md §3).
# Всё, кроме Docker-целей, работает без Docker: web (pnpm) и bff (uv).

SHELL := /bin/bash
# Общий предел тяжёлых проверок (два слота на машину): lint/typecheck/test/check берут слот целиком, вложенные — нет (scripts/heavy-lock.sh).
HEAVY := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../scripts/heavy-lock.sh)
# Целое приложение (check) — через общую очередь машины: запущенное напрямую встаёт в неё само (scripts/heavy-queue.sh).
QUEUE := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../scripts/heavy-queue.sh)
.DEFAULT_GOAL := help

WEB := web
BFF := bff
TOKENS := ../../packages/ui-tokens

.PHONY: help
help: ## Список целей
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

# --- Зависимости ---------------------------------------------------------------

.PHONY: install
install: ## Установить зависимости bff (uv) и web (pnpm)
	cd $(BFF) && uv sync --frozen
	cd $(WEB) && pnpm install --frozen-lockfile

.PHONY: clean
clean: ## Удалить .venv, node_modules, сборку и кэши
	rm -rf $(BFF)/.venv $(BFF)/.mypy_cache $(BFF)/.ruff_cache $(BFF)/.pytest_cache
	rm -rf $(WEB)/node_modules $(WEB)/dist $(WEB)/coverage $(WEB)/test-results $(WEB)/playwright-report

# --- Генерация -------------------------------------------------------------------

.PHONY: gen-api
gen-api: ## Клиент, типы и MSW-моки web из packages/contracts/openapi/platform-bff.yaml (orval)
	cd $(WEB) && pnpm gen:api

.PHONY: api-check
api-check: gen-api ## Сгенерированный клиент свеж: после gen-api нет диффа в web/src/shared/api/generated
	git diff --exit-code -- $(WEB)/src/shared/api/generated \
	  || { echo "Клиент orval устарел — make -C apps/platform gen-api и закоммитьте"; exit 1; }
	@test -z "$$(git ls-files --others --exclude-standard -- $(WEB)/src/shared/api/generated)" \
	  || { echo "Клиент orval: появились неотслеживаемые файлы — закоммитьте результат make gen-api"; exit 1; }

# Модели ответов CRM для BFF: из packages/contracts/openapi/crm.yaml (его генерирует CRM: make -C apps/crm openapi).
# Генератор — datamodel-code-generator (версия в bff/uv.lock), тот же, что для событий шины (packages/contracts).
.PHONY: crm-models
crm-models: ## packages/contracts/openapi/crm.yaml → bff/app/clients/crm_models.py (модели Pydantic v2 ответов CRM)
	cd $(BFF) && uv run python ../scripts/gen_crm_models.py

.PHONY: crm-models-check
crm-models-check: ## Модели CRM совпадают с crm.yaml
	cd $(BFF) && uv run python ../scripts/gen_crm_models.py --check

# Токены: копия dist/antd.ts лежит в приложении, чтобы образ web собирался с контекстом apps/platform/web.
# build.mjs пакета ui-tokens не знает про Платформу, поэтому копию делает этот Makefile
# (флаги --no-* не трогают сгенерированные файлы CRM, Cabinet и ERP).
.PHONY: tokens
tokens: ## packages/ui-tokens → web/src/app/tokens.generated.ts и tokens.generated.css (переменные --rt-*)
	node $(TOKENS)/build.mjs --no-cabinet
	cp $(TOKENS)/dist/antd.ts $(WEB)/src/app/tokens.generated.ts
	cp $(TOKENS)/dist/tokens.css $(WEB)/src/app/tokens.generated.css

.PHONY: tokens-check
tokens-check: ## Копия токенов совпадает с packages/ui-tokens
	node $(TOKENS)/build.mjs --no-cabinet >/dev/null
	cmp -s $(TOKENS)/dist/antd.ts $(WEB)/src/app/tokens.generated.ts \
	  || { echo "tokens.generated.ts устарел — make -C apps/platform tokens и закоммитьте"; exit 1; }
	cmp -s $(TOKENS)/dist/tokens.css $(WEB)/src/app/tokens.generated.css \
	  || { echo "tokens.generated.css устарел — make -C apps/platform tokens и закоммитьте"; exit 1; }

# RBAC: матрица ролей, меню и поля с ограничением — из packages/contracts/platform-rbac.yaml (PLT-11).
# Генератор лежит в scripts/ и запускается в окружении bff (pyyaml, jsonschema).
.PHONY: rbac
rbac: ## platform-rbac.yaml → bff/app/rbac_generated.py и web/src/app/rbac.generated.ts; platform-capabilities.yaml → bff/app/capabilities_generated.py
	cd $(BFF) && uv run python ../scripts/gen_rbac.py
	cd $(BFF) && uv run python ../scripts/gen_capabilities.py
	cd $(BFF) && uv run python ../scripts/gen_capability_mocks.py
	cd $(BFF) && uv run python ../scripts/gen_route_gates.py

.PHONY: rbac-check
rbac-check: ## Сгенерированные файлы RBAC совпадают с контрактом
	cd $(BFF) && uv run python ../scripts/gen_rbac.py --check
	cd $(BFF) && uv run python ../scripts/gen_capabilities.py --check
	cd $(BFF) && uv run python ../scripts/gen_capability_mocks.py --check
	cd $(BFF) && uv run python ../scripts/gen_route_gates.py --check

# Справка формата базы знаний: docs/kb — источник правды, копия лежит в web (контекст Docker-сборки web — apps/platform/web).
.PHONY: kb-sync
kb-sync: ## docs/kb → web/src/generated/kb-docs (формат БЗ, промпт, пример для экрана «База знаний»)
	cd $(WEB) && pnpm kb:sync

# --- Качество (без Docker) ---------------------------------------------------------

.PHONY: lint
lint: ## ruff + eslint + prettier --check
	@$(HEAVY) $(MAKE) --no-print-directory lint-run

.PHONY: lint-run
lint-run:
	cd $(BFF) && uv run ruff check . && uv run ruff format --check .
	cd $(WEB) && pnpm lint && pnpm format:check

.PHONY: typecheck
typecheck: ## mypy (strict) + tsc
	@$(HEAVY) $(MAKE) --no-print-directory typecheck-run

.PHONY: typecheck-run
typecheck-run:
	cd $(BFF) && uv run mypy app tests
	cd $(WEB) && pnpm typecheck

.PHONY: test
test: ## pytest (bff) и vitest (web)
	@$(HEAVY) $(MAKE) --no-print-directory test-run

.PHONY: test-run
test-run:
	cd $(BFF) && uv run pytest
	cd $(WEB) && pnpm test

.PHONY: check
check: ## Всё вышеперечисленное — обязательно перед коммитом
	@$(QUEUE) 8 $(HEAVY) $(MAKE) --no-print-directory check-run

.PHONY: check-run
check-run: lint typecheck test api-check tokens-check rbac-check crm-models-check

.PHONY: e2e
e2e: ## Playwright + axe на MSW (собирает vite build --mode mock и поднимает vite preview на :4173, порт — E2E_PORT; E2E_DEV=1 — dev-сервер); браузеры: pnpm exec playwright install chromium
	@$(HEAVY) $(MAKE) --no-print-directory e2e-run

.PHONY: e2e-run
e2e-run:
	cd $(WEB) && pnpm e2e

# --- Образы (Docker, локальная проверка сборки) ----------------------------------------

.PHONY: docker-build
docker-build: ## Собрать prod-образы bff и web (теги rt-platform-bff / rt-platform-web, TAG=local)
	docker build --target prod --build-context rtbus=../../packages/rt-bus --build-context contracts=../../packages/contracts -t rt-platform-bff:$(or $(TAG),local) $(BFF)
	docker build --target prod -t rt-platform-web:$(or $(TAG),local) $(WEB)
