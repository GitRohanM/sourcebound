FROM ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490 AS uv
FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2 AS python
FROM python AS deps
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /srv
COPY pyproject.toml uv.lock ./
ARG SOURCEBOUND_INSTALL_LIVE=0
# No test, ingestion, or optional provider packages in the public fixture service.
RUN case "$SOURCEBOUND_INSTALL_LIVE" in 0) extras="" ;; 1) extras="--extra live" ;; *) exit 1 ;; esac && \
    uv sync --frozen --no-dev --no-install-project --no-cache $extras \
    --no-install-package beautifulsoup4 --no-install-package soupsieve

FROM python
WORKDIR /srv
ENV PATH="/srv/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    SOURCEBOUND_BIND=0.0.0.0 PORT=10000 SOURCEBOUND_API_PUBLIC=true \
    SOURCEBOUND_API_ORIGINS="[]" LANGSMITH_TRACING=false
COPY --from=deps /srv/.venv .venv
COPY apps/api/*.py apps/api/starters.json apps/api/
COPY retrieval/*.py retrieval/indexes.json retrieval/
USER 10001:10001
EXPOSE 10000
CMD ["python", "-m", "apps.api"]
