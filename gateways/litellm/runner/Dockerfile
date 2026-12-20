# Applies gateways/litellm/config from inside the VPC. The providers are in the image, so it needs no internet.
#
# GATE=on (eval_gate in the platform settings) adds the eval gate: onedoorai installed with its Inspect extra, on a
# Debian base (BASE=python:3.13-slim), as Inspect's libraries have no Alpine builds. GATE_PACKAGES adds the packages the
# suites' tasks need (for example "inspect_evals==<version>"). Without them the image is as in 1.1.2.
# Inspect is pinned to the release the gate is tested with (INSPECT_VERSION): the [inspect] extra allows a range for
# people who install onedoorai themselves, but the image runs exactly the tested one (live test 1.1.4: the range let
# 0.3.294 in). The pin moves one tested Inspect release at a time, with the dashboard image's.
ARG BASE=python:3.13-alpine
FROM hashicorp/terraform:1.16.5 AS terraform
FROM ${BASE}
ARG GATE=off
# AWS=on (the AWS edition) or AZURE=on (the Azure edition): the PostgreSQL client library, for MODE=dbinit (the usage
# records' database on RDS or Azure Database for PostgreSQL), and PostgreSQL's own client (pg_dump, psql) for MODE=dbcopy
# (the failback scripts copy the databases back)
ARG AWS=off
ARG AZURE=off
ARG GATE_PACKAGES=""
ARG INSPECT_VERSION=0.3.294
COPY --from=terraform /bin/terraform /bin/terraform
COPY core/settings /repo/core/settings
COPY gateways/litellm/config /repo/gateways/litellm/config
ARG SETTINGS_DIR=settings/example
COPY ${SETTINGS_DIR} /repo/settings/current
COPY gateways/litellm/runner/run.sh /repo/runner/
COPY src/onedoorai /opt/onedoorai/onedoorai
COPY pyproject.toml LICENSE /build/
COPY src/onedoorai /build/src/onedoorai
RUN if [ "$GATE" = on ]; then pip install --no-cache-dir -q "/build[inspect]" "inspect_ai==$INSPECT_VERSION" openai==3.60.0 pyyaml==6.0.2 $GATE_PACKAGES \
      && python -c "import inspect_ai, sys; sys.exit(inspect_ai.__version__ != '$INSPECT_VERSION')" \
      && python -c "from importlib.metadata import entry_points as e; assert [x for x in e(group='inspect_ai') if x.name == 'onedoorai']"; \
    fi && if [ "$AWS" = on ] || [ "$AZURE" = on ]; then pip install --no-cache-dir -q "psycopg[binary]==3.3.9" \
      && { if command -v apk >/dev/null; then apk add --no-cache -q postgresql17-client; \
           else apt-get update -qq && apt-get install -y -qq --no-install-recommends postgresql-client >/dev/null && rm -rf /var/lib/apt/lists/*; fi; } \
      && pg_dump --version; fi && rm -rf /build
WORKDIR /repo/gateways/litellm/config
# the provider downloads from github.com sometimes fail for a moment ("bad response", three times in the live test of
# 1 December 2026): one more try after a pause
RUN { terraform init -backend=false -input=false || { sleep 20 && terraform init -backend=false -input=false; }; } \
    && { terraform providers mirror /providers || { sleep 20 && terraform providers mirror /providers; }; } && rm -rf .terraform \
    && chmod 755 /repo/runner/run.sh && { adduser -D -u 65532 runner 2>/dev/null || useradd -m -u 65532 runner; } && chown -R runner /repo
USER 65532
ENV PYTHONPATH=/opt/onedoorai CHECKPOINT_DISABLE=1 TF_IN_AUTOMATION=1 TF_VAR_settings_dir=/repo/settings/current
ENTRYPOINT ["/repo/runner/run.sh"]
