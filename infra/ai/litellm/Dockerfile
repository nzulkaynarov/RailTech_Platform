# LiteLLM Proxy на Debian (M5-INF-02). Официальный ghcr.io/berriai/litellm (Wolfi, glibc собран под x86-64-v2) на прод-VPS
# не стартует: процессор виртуальной машины — только базовый x86-64 (docs/runbooks/servers.md «CPU прод-VPS»).
# Версия — та же, что была у официального образа. Колёса litellm и зависимостей — manylinux под базовый x86-64.
# Режим с БД (STORE_MODEL_IN_DB, DATABASE_URL = Postgres) требует prisma: клиент генерируется и движки скачиваются
# при сборке, на старте контейнер в сеть за бинарниками не ходит.
# Base image is pinned by digest: a re-pushed tag cannot change what gets built. Refresh — docs/systems/infra/ci.md «Прочее».
FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2

ARG LITELLM_VERSION=1.105.0
ARG PRISMA_PY_VERSION=0.15.0

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PRISMA_BINARY_CACHE_DIR=/opt/prisma-cache \
    XDG_CACHE_HOME=/opt/prisma-cache

# openssl — нужен движкам prisma; nodejs — prisma CLI (migrate deploy при старте прокси).
RUN apt-get update \
    && apt-get install -y --no-install-recommends openssl ca-certificates nodejs npm \
    && rm -rf /var/lib/apt/lists/*

# numpy<2.4: колёса numpy 2.4+ собраны с базой x86-64-v2 и падают на прод-CPU при import. prisma — клиент БД
# прокси (в extras `proxy` его нет; официальный образ ставит его отдельно).
RUN printf 'numpy<2.4\n' > /tmp/constraints.txt \
    && pip install -c /tmp/constraints.txt "litellm[proxy]==${LITELLM_VERSION}" "prisma==${PRISMA_PY_VERSION}" "langfuse>=4.7,<5" \
    && rm /tmp/constraints.txt

WORKDIR /app
# Обработчик шлюза ИИ (ADR-0035): паспорт вызова, единая маска, подставная модель стенда; журнал пишет штатный langfuse (SDK
# выше, `langfuse>=4.7,<5` — требование колбэка litellm 1.105). Подключается в litellm.config.yaml.
# `rt_ai` — копия packages/rt-ai (контекст сборки — только эта папка; совпадение проверяет packages/contracts/tests).
COPY rt_ai /app/rt_ai
COPY rt_ai_gateway /app/rt_ai_gateway
ENV PYTHONPATH=/app
# prisma generate по схеме самого пакета litellm + загрузка движков в PRISMA_BINARY_CACHE_DIR (внутри образа).
RUN SCHEMA="$(python -c 'import litellm.proxy, os; print(os.path.join(os.path.dirname(litellm.proxy.__file__), "schema.prisma"))')" \
    && cp "$SCHEMA" /app/schema.prisma \
    && prisma generate --schema /app/schema.prisma \
    && chmod -R a+rX /opt/prisma-cache

EXPOSE 4000
ENTRYPOINT ["litellm"]
CMD ["--port", "4000"]
