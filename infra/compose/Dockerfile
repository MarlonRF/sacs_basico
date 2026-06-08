FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOME=/root

# Which optional dependency set to install. "all" mirrors every service (default);
# build a leaner panel-only image for a VM with: --build-arg EXTRAS=panel
ARG EXTRAS=all

WORKDIR /app

COPY pyproject.toml README.md ./
COPY src ./src
COPY apps ./apps
COPY services ./services
COPY orchestration ./orchestration
COPY data ./data

RUN pip install --upgrade pip && pip install -e ".[${EXTRAS}]"

# Pre-install the DuckDB spatial and httpfs extensions at build time so the panel never downloads it
# at runtime (needed for air-gapped VMs). Non-fatal if duckdb is not in this image.
RUN python -c "import duckdb; c=duckdb.connect(); c.execute('INSTALL spatial; INSTALL httpfs'); c.close(); print('extensions pre-installed')" \
    || echo "duckdb absent or offline; extensions will be installed at runtime"

EXPOSE 8000 8050 3000
