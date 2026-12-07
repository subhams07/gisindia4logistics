# syntax=docker/dockerfile:1
# GISIndia4Logistics server image: REST API + MCP over HTTP (/mcp).
#
# The same image runs on a laptop (docker compose up) and on Google Cloud Run.
# Everything that differs between them is an environment variable (see
# .env.example): API keys, MCP-only mode, allowed origins, rate limit.
#
# The data directory (~1.1 GB) is baked in and the highway graph cache is built
# at image build time, so an instance answers within seconds of starting.
# Runtime writes go to /tmp only, so the root filesystem can be read-only
# (as on Cloud Run, where /tmp is held in memory).
FROM python:3.11-slim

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

COPY . .

# Build the highway graph cache now (validated against the data fingerprint at
# load). The tree stays root-owned and world-readable: the server only reads it,
# and a chown here would copy the 1.1 GB of data into a second layer.
RUN mkdir -p /app/cache \
    && python -c "from server.dependencies import DataStore; DataStore.get_instance().ensure_highway_graph()" \
    && test -n "$(ls /app/cache)" \
    && chmod -R a+rX /app/cache \
    && find /app -name __pycache__ -prune -exec rm -rf {} +

USER app
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=10s --start-period=90s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8080\")}/health/live', timeout=5)"

# One worker: the data and graph are held in memory once per process.
# Cloud Run sets PORT; locally it defaults to 8080.
CMD ["sh", "-c", "exec uvicorn server.app:app --host 0.0.0.0 --port \"${PORT:-8080}\" --workers 1 --proxy-headers --forwarded-allow-ips='*'"]
