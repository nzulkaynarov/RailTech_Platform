# ==============================================================================
# ERP Backend — Multi-stage Dockerfile
# Stage 1 (builder): компилирует зависимости с gcc/libpq-dev
# Stage 2 (runtime): минимальный образ, только runtime-библиотеки
# ==============================================================================

# ── Stage 1: Builder ──────────────────────────────────────────────────────────
FROM python:3.12-slim AS builder

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# Системные зависимости для компиляции (только в builder)
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    libpq-dev \
    python3-dev \
    libffi-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
# requirements.txt is a fully-pinned, hashed lock (uv pip compile from
# requirements.in, INF-05). pip auto-enters --require-hashes mode when any hash
# is present, so a tampered/невоспроизводимый wheel fails the build. psycopg2 is
# built from source here (libpq-dev above) — the binary variant is out (INF-09).
RUN pip install --upgrade pip && \
    pip install --no-cache-dir --require-hashes --prefix=/install -r requirements.txt

# rt_bus (B3, L14): библиотека шины из packages/rt-bus приходит именованным контекстом сборки `rtbus` (compose:
# build.additional_contexts; docker build --build-context rtbus=…/packages/rt-bus). Это чистый Python без сборочных шагов, а её
# зависимости (httpx, jsonschema, referencing, pyyaml) уже в requirements.txt под хэшами, поэтому пакет кладётся копией каталога
# в site-packages префикса /install: никаких загрузок из сети при сборке и незакреплённых build-зависимостей (hatchling), миграции
# Django (rt_bus/django/migrations) едут вместе с кодом.
COPY --from=rtbus rt_bus /install/lib/python3.12/site-packages/rt_bus
# rt_docs (план 2.6): общий генератор документов (КП, договор, счёт, акт — как письма EDS) из packages/rt-docs контекстом
# `rtdocs`; чистый Python, зависимости (python-docx, markdown-it-py, jsonschema, qrcode, weasyprint 70) — в requirements.txt.
COPY --from=rtdocs rt_docs /install/lib/python3.12/site-packages/rt_docs
# rt_ai (ADR-0035, AI-CLIENT-ERP): клиент шлюза ИИ — паспорт вызова, маска, ретраи — из packages/rt-ai контекстом `rtai`; единственная
# зависимость пакета (httpx) уже в requirements.txt под хэшами, поэтому и он кладётся копией каталога.
COPY --from=rtai rt_ai /install/lib/python3.12/site-packages/rt_ai

# ── Stage 2: Runtime ──────────────────────────────────────────────────────────
FROM python:3.12-slim AS runtime

WORKDIR /app

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/usr/local/bin:$PATH"

# Runtime-зависимости:
#   libpq5          — PostgreSQL клиент
#   libcairo2       — WeasyPrint (PDF рендеринг)
#   libpango-*      — WeasyPrint (типографика)
#   libgdk-pixbuf   — WeasyPrint (изображения в PDF)
#   libffi8         — cffi (WeasyPrint зависимость)
#   shared-mime-info — MIME-типы для openpyxl/pandas
#   curl            — healthcheck в docker-compose
#   fonts-paratype  — PT Sans / PT Serif: печатная кириллица документного класса
#                     (_FONT_STACKS в crm/services/documents.py; DejaVu — только fallback)
#   fonts-inter     — Inter: современный гротеск для sans-стека PDF
RUN apt-get update && apt-get install -y --no-install-recommends \
    libpq5 \
    libcairo2 \
    libpango-1.0-0 \
    libpangocairo-1.0-0 \
    libgdk-pixbuf-2.0-0 \
    libffi8 \
    shared-mime-info \
    curl \
    gosu \
    fonts-paratype \
    fonts-inter \
    gettext \
    && rm -rf /var/lib/apt/lists/*

# Копируем установленные пакеты из builder
COPY --from=builder /install /usr/local

# Контракты шины (L14): схемы событий и подписки из packages/contracts приходят контекстом сборки `contracts`.
# RT_BUS_CONTRACTS_DIR / RT_BUS_SUBSCRIPTIONS указывают на эту копию; тесты и стенд могут переопределить их.
COPY --from=contracts events /opt/rt/contracts/events
COPY --from=contracts bus /opt/rt/contracts/bus
# Контракт документов rt_docs (схема тела, каталог переменных и блоков, план 2.6)
COPY --from=contracts documents /opt/rt/contracts/documents
ENV RT_BUS_CONTRACTS_DIR=/opt/rt/contracts/events \
    RT_BUS_SUBSCRIPTIONS=/opt/rt/contracts/bus/subscriptions.yaml \
    RT_DOCS_CONTRACTS_DIR=/opt/rt/contracts/documents

# Создаём непривилегированного пользователя
RUN useradd -m -u 1000 appuser

# Создаём директории с правильными правами ДО смены пользователя
RUN mkdir -p /app/staticfiles /app/media && \
    chown -R appuser:appuser /app

# Копируем исходники (appuser владеет кодом)
COPY --chown=appuser:appuser . .

# L0 (spec-bilingual-ru-en): компиляция каталогов переводов .po → .mo.
# В git лежат только .po (ревьюируемый исходник), .mo генерируются здесь — иначе бинарник
# в репозитории расходится с исходником. msgfmt напрямую, а не `manage.py compilemessages`:
# команда грузит settings и потребовала бы боевых env-переменных на этапе сборки.
RUN find locale -name '*.po' -exec sh -c 'msgfmt -o "${1%.po}.mo" "$1"' _ {} \;

# Entrypoint: фиксит права на volume-директории, затем переключается на appuser
COPY --chmod=755 entrypoint.sh /entrypoint.sh
ENTRYPOINT ["/entrypoint.sh"]

EXPOSE 8000

# CMD определён в docker-compose для гибкости запуска
# (backend, celery worker, celery beat — один образ, разные команды)
