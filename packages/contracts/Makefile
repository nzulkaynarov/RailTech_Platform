# packages/contracts — проверка контракта и генерация клиентов (ORCHESTRATOR §3.3: контракт раньше кода).
# Вызывается из корня: make contracts. CI после make contracts требует чистый git diff в generated/.
# Node (pnpm): OpenAPI, ajv, AsyncAPI, TS-клиенты. Python (uv, pyproject.toml + uv.lock): модели rt-contracts,
# тесты схем событий и подписок, совместимость с базой (CONTRACTS_BASE_REF, по умолчанию origin/main): схемы событий
# (events_compat) и OpenAPI (oasdiff, openapi_compat).
SHELL := /bin/bash
.DEFAULT_GOAL := check

UV_RUN := uv run --locked

.PHONY: install
install: ## Зависимости генераторов: pnpm (lockfile) и uv (uv.lock, Python 3.12)
	pnpm install --frozen-lockfile
	uv sync --locked

.PHONY: lint
lint: install ## Линт OpenAPI (redocly), ajv (erp-mcp, Платформа, documents), AsyncAPI (parser), ruff скриптов
	pnpm lint
	$(UV_RUN) ruff check scripts tests
	$(UV_RUN) ruff format --check scripts tests

.PHONY: generate
generate: install ## TS-типы и orval-клиент; модели Pydantic v2 событий → generated/python (rt-contracts)
	pnpm generate
	$(UV_RUN) python scripts/gen_python.py

.PHONY: data-model-as-is-interfaces
data-model-as-is-interfaces: install ## Реестр интерфейсов as-is (OpenAPI, события) → data-model/as-is/interfaces.*.yaml, events.yaml, interfaces.summary.json (MODEL-ASIS-2); числа — --report
	$(UV_RUN) python scripts/data_model_as_is.py

.PHONY: data-model-as-is-interfaces-check
data-model-as-is-interfaces-check: install ## Закоммиченный реестр интерфейсов совпадает с контрактами (ничего не пишет); устарел — «выполните make data-model-as-is-interfaces»
	$(UV_RUN) python scripts/data_model_as_is.py --check

.PHONY: test
test: install data-model-as-is-interfaces-check ## Схемы событий валидны, примеры проходят конверт и схему типа, AsyncAPI ↔ файлы, подписки, модели; правила L8; документы; свежесть реестра интерфейсов
	$(UV_RUN) pytest

.PHONY: compat
compat: install ## Совместимость схем events/** и bus/subscriptions.schema.json (L8) и контракта documents/ (ADR-0020) с базой
	$(UV_RUN) python scripts/events_compat.py
	$(UV_RUN) python scripts/documents_compat.py

.PHONY: openapi-compat
openapi-compat: install ## oasdiff: ломающие изменения openapi/*.yaml против базы (ADR-0016); oasdiff закреплён, одноразовый контейнер Docker
	$(UV_RUN) python scripts/openapi_compat.py

.PHONY: data-model-as-is-tables
data-model-as-is-tables: install ## Единая команда: реестры таблиц ERP, CRM, EDS из кода в каждом своём окружении + summary.json (MODEL-ASIS-1)
	$(MAKE) -C ../../apps/erp data-model
	$(MAKE) -C ../../apps/crm data-model
	$(MAKE) -C ../../apps/eds data-model
	$(MAKE) data-model-summary

.PHONY: data-model-summary
data-model-summary: install ## summary.json реестра as-is модели данных из erp/crm/eds.yaml (MODEL-ASIS-1)
	$(UV_RUN) python scripts/data_model_summary.py

.PHONY: data-model-check
data-model-check: install ## summary.json совпадает с реестрами (сами реестры сверяют make check-erp|crm|eds); единая модель (model.yaml) покрывает каждую таблицу as-is, у сущностей есть источник и ключ, deviations.yaml актуален (DATA-MODEL-1)
	$(UV_RUN) python scripts/data_model_summary.py --check
	$(UV_RUN) python scripts/data_model_check.py

.PHONY: data-model-deviations
data-model-deviations: install ## Перегенерировать data-model/deviations.yaml («цель минус как есть») из model.yaml и as-is (DATA-MODEL-1)
	$(UV_RUN) python scripts/data_model_check.py --write

.PHONY: check
check: lint generate typecheck test compat openapi-compat data-model-check ## Всё вместе

.PHONY: clean
clean:
	rm -rf node_modules .venv

.PHONY: typecheck
typecheck: install ## tsc по сгенерированным типам и клиенту
	pnpm typecheck
