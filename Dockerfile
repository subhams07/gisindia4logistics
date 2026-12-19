# syntax=docker/dockerfile:1
# GISIndia4Logistics server image: REST API + MCP over HTTP (/mcp).
#
# The same image runs on a laptop (docker compose up) and on Google Cloud Run.
# Everything that differs between them is an environment variable (see
# .env.example): API keys, MCP-only mode, allowed origins, rate limit.
#
# Multi-stage build:
#   - .dockerignore excludes the large GeoJSON twins (villages/*.geojson and
#     india_nh_network.geojson); the server reads their Parquet copies.
#   - `prep` converts the 36 *_village_access.csv tables to Parquet and deletes
#     the CSVs, and builds the highway graph cache.
#   - `runtime` copies only the prepared `/src` tree and `/cache` so no CSV or
#     intermediate build layers survive in the final image.
FROM python:3.11-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GIS4LOGISTICS_DATA_PATH=/app/data \
    GIS4LOGISTICS_CACHE_PATH=/app/cache \
    GIS4LOGISTICS_OUTPUT_PATH=/tmp/gis4l-outputs \
    GIS4LOGISTICS_WARM_START=true \
    MPLCONFIGDIR=/tmp/matplotlib \
    PORT=8080

WORKDIR /app
RUN addgroup --system app && adduser --system --ingroup app app

# Runtime dependencies only (notebook and test tools are skipped). The
# geospatial wheels (shapely, pyproj, pyogrio) bundle GEOS, PROJ and GDAL, so no
# system packages are needed. An optional build secret "extra_ca" lets a build
# behind a TLS-inspecting proxy trust that proxy (docker build --secret id=extra_ca,src=...).
COPY requirements.txt .
RUN --mount=type=secret,id=extra_ca,required=false \
    grep -vE '^(jupyter|pytest|osmium)' requirements.txt > /tmp/requirements-runtime.txt \
    && if [ -f /run/secrets/extra_ca ]; then export PIP_CERT=/run/secrets/extra_ca; fi \
    && pip install --no-cache-dir -r /tmp/requirements-runtime.txt \
    && rm /tmp/requirements-runtime.txt

FROM base AS prep

WORKDIR /src
COPY . /src

# Convert the 36 village-access CSVs to zstd Parquet and drop the CSVs, then
# build the highway graph cache into /cache (validated against the data
# fingerprint at load).
RUN python -m scripts.analyze.convert_village_access_parquet --analysis-dir /src/data/analysis --delete-csv \
    && test "$(ls -1 /src/data/analysis/*_village_access.parquet | wc -l)" -eq 36 \
    && test -z "$(ls -1 /src/data/analysis/*_village_access.csv 2>/dev/null || true)" \
    && mkdir -p /cache \
    && GIS4LOGISTICS_DATA_PATH=/src/data GIS4LOGISTICS_CACHE_PATH=/cache \
       python -c "from server.dependencies import DataStore; DataStore.get_instance().ensure_highway_graph()" \
    && test -n "$(ls /cache)" \
    && chmod -R a+rX /cache \
    && find /src -name __pycache__ -prune -exec rm -rf {} +

FROM base AS runtime

WORKDIR /app
# Root-owned, world-readable tree: the server only reads /app/data and /app/cache,
# and a chown here would duplicate the baked data into an extra layer.
COPY --from=prep /src /app
COPY --from=prep /cache /app/cache

USER app
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=10s --start-period=90s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8080\")}/health/live', timeout=5)"

# One worker: the data and graph are held in memory once per process.
# Cloud Run sets PORT; locally it defaults to 8080.
CMD ["sh", "-c", "exec uvicorn server.app:app --host 0.0.0.0 --port \"${PORT:-8080}\" --workers 1 --proxy-headers --forwarded-allow-ips='*'"]
