# The read-only dashboard (onedoorai dashboard). Build from the repository's root:
#   docker build -f dashboard/Dockerfile [--build-arg SETTINGS_DIR=org/settings --build-arg HISTORY=.dashboard/history.json] .
# SETTINGS_DIR and HISTORY bake the settings and their Git history into the image (the Google Cloud edition does this at
# deploy time: no clone and no deploy key in the service). Elsewhere, mount the settings at /srv/settings (and a clone,
# with DASHBOARD_HISTORY empty so that Git is read, or a history file at /srv/history.json).
#
# Safe by default: it listens on 0.0.0.0:8080 and so refuses to start until a sign-in is chosen (DASHBOARD_AUTH iap,
# identity or proxy; see docs/DASHBOARD.md). It holds no key and writes nothing but its own cache.
FROM python:3.13-slim
ARG SETTINGS_DIR=settings/example
ARG HISTORY=dashboard/no-history.json
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml LICENSE /build/
COPY src/onedoorai /build/src/onedoorai
# the versions the dashboard is tested with (the extras allow a range)
RUN pip install --no-cache-dir -q "/build[dashboard,gcp,postgres]" inspect_ai==0.3.294 fastapi==0.165.0 opentelemetry-api==1.45.3 uvicorn==0.55.0 \
      jinja2==3.1.6 pyyaml==6.0.2 google-auth==2.40.3 cryptography==50.0.2 "psycopg[binary]==3.3.9" \
    && rm -rf /build && useradd -m -u 65532 dashboard && mkdir -p /srv/cache && chown dashboard /srv/cache
COPY adapters /srv/adapters
COPY ${SETTINGS_DIR} /srv/settings
COPY ${HISTORY} /srv/history.json
USER 65532
ENV DASHBOARD_SETTINGS=/srv/settings DASHBOARD_HISTORY=/srv/history.json DASHBOARD_ADAPTERS=/srv/adapters \
    DASHBOARD_CACHE=/srv/cache DASHBOARD_HOST=0.0.0.0 DASHBOARD_PORT=8080 INSPECT_DISPLAY=none PYTHONUNBUFFERED=1
EXPOSE 8080
ENTRYPOINT ["onedoorai", "dashboard"]
