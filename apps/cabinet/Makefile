# apps/cabinet — Cabinet (кабинет клиента): SPA без бэкенда, ходит в ERP /api/portal/v1 (ADR-0004).
# Из корня: make check-cabinet → make -C apps/cabinet check. Зависимости — npm ci по package-lock.json.
SHELL := /bin/bash
# Общий предел тяжёлых проверок (два слота на машину): lint/typecheck/test/check берут слот целиком, вложенные — нет (scripts/heavy-lock.sh).
HEAVY := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../scripts/heavy-lock.sh)
# Целое приложение (check) — через общую очередь машины: запущенное напрямую встаёт в неё само (scripts/heavy-queue.sh).
QUEUE := $(abspath $(dir $(lastword $(MAKEFILE_LIST)))../../scripts/heavy-queue.sh)
.DEFAULT_GOAL := help

TOKENS_DST := src/styles/tokens.generated.css

.PHONY: help
help: ## Список целей
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-16s\033[0m %s\n", $$1, $$2}'

.PHONY: install
install: ## Зависимости (npm ci)
	npm ci

.PHONY: lint
lint: ## eslint (семантические токены, правила React Compiler)
	@$(HEAVY) $(MAKE) --no-print-directory lint-run

.PHONY: lint-run
lint-run:
	npm run lint -- --max-warnings=0

.PHONY: typecheck
typecheck: ## tsc -b
	@$(HEAVY) $(MAKE) --no-print-directory typecheck-run

.PHONY: typecheck-run
typecheck-run:
	npm run typecheck

.PHONY: i18n-check
i18n-check: ## Симметрия ru / uz / en, дубли ключей, кириллица в латинских локалях, t() без ключа, запрет defaultValue (+ тест правила)
	python3 scripts/check_i18n_symmetry.py
	python3 -m unittest discover -s scripts -p 'test_*.py' -q

.PHONY: tokens-check
tokens-check: ## Копия токенов совпадает с генерацией из packages/ui-tokens/tokens.json (dist/ не коммитится — собираем)
	@$(MAKE) --no-print-directory -C ../../packages/ui-tokens check >/dev/null \
	  || { echo "cabinet: $(TOKENS_DST) или другие копии токенов устарели — выполните make tokens из корня"; exit 1; }
	@echo "tokens: ok"

.PHONY: api-types-check
api-types-check: ## Типы совпадают с генерацией: портал (erp-portal.yaml) и форма лида CRM (packages/contracts/openapi/crm.yaml)
	@npx openapi-typescript ../../packages/contracts/openapi/erp-portal.yaml 2>/dev/null | diff -q - src/api/portal.d.ts >/dev/null \
	  || { echo "cabinet: src/api/portal.d.ts устарел — выполните make -C apps/cabinet gen-api-types"; exit 1; }
	@node scripts/gen-crm-form-types.mjs | diff -q - src/api/crm-form.d.ts >/dev/null \
	  || { echo "cabinet: src/api/crm-form.d.ts устарел (OpenAPI CRM) — выполните make -C apps/cabinet gen-api-types"; exit 1; }
	@echo "api types: ok"

.PHONY: test
test: ## Vitest + Testing Library + axe (мок портального API на msw/node)
	@$(HEAVY) $(MAKE) --no-print-directory test-run

.PHONY: test-run
test-run:
	npm run test

.PHONY: check
check: ## Всё — обязательно перед PR (make check-cabinet из корня)
	@$(QUEUE) 6 $(HEAVY) $(MAKE) --no-print-directory check-run

.PHONY: check-run
check-run: lint typecheck i18n-check tokens-check api-types-check test

.PHONY: dev
dev: ## Vite dev-сервер на :5175 с моком портального API (VITE_PORTAL_MOCK=1)
	VITE_PORTAL_MOCK=1 npx vite --port 5175 --strictPort

.PHONY: dev-stand
dev-stand: ## Vite dev-сервер на :5175 без мока: /api/portal → стенд ERP (VITE_PORTAL_PROXY_TARGET), форма лида → CRM (VITE_CRM_PROXY_TARGET)
	VITE_PORTAL_MOCK=0 npx vite --port 5175 --strictPort

.PHONY: build
build: ## Прод-сборка статики в dist/
	npm run build

.PHONY: gen-api-types
gen-api-types: ## Типы портала (erp-portal.yaml → src/api/portal.d.ts) и формы лида CRM (→ src/api/crm-form.d.ts)
	npm run gen:api-types

.PHONY: clean
clean: ## Удалить node_modules и сборку
	rm -rf node_modules dist coverage
