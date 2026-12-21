# syntax=docker/dockerfile:1
# The open edition's door: the official LiteLLM image, by digest (scripts/images.sh verifies its signature first), without
# its Enterprise parts, plus the request filter and the open guardrail. Three targets:
#
#   door             the guardrail's rule check and Presidio with spaCy en_core_web_sm (baked in: no download at start-up)
#   door-classifier  the same, plus the prompt-injection classifier: torch (CPU) and transformers 4.57.6, and the
#                    Qwen3Guard-Gen-0.6B model (Apache-2.0) at a pinned revision, about 2.3 GB more
#   door-gpu         the classifier image with torch built for NVIDIA GPUs (CUDA 13.0, torch 2.14.1 as measured on a T4): the GPU profile; not tested live
#
#   docker build --build-arg LITELLM_IMAGE=<digest> --target door -f gateways/litellm/open/Dockerfile .
#
# Packages go into LiteLLM's own environment with every package LiteLLM already has held at its version (a constraints
# file made from it), so the door's LiteLLM is exactly the signed one. Prompt Guard 2 (Llama licence) is never in these
# images: the operator mounts it and points CLASSIFIER_MODEL_DIR at it (docs/GUARDRAILS.md).
ARG LITELLM_IMAGE
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.10.0@sha256:78a7ff97cd27b7124a5f3c2aefe146170793c56a1e03321dd31a289f6d82a04f

FROM ${UV_IMAGE} AS uv

FROM ${LITELLM_IMAGE} AS base
USER root
RUN rm -rf /app/enterprise /app/.venv/lib/python3.*/site-packages/litellm_enterprise* /opt/liteadmin /app/docker \
    && test -z "$(find / -xdev -iname '*litellm_enterprise*' -not -path '/proc/*' 2>/dev/null)"
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_NO_CACHE=1 UV_PYTHON=/app/.venv/bin/python
RUN uv pip freeze > /tmp/litellm-held.txt \
    && uv pip install --constraint /tmp/litellm-held.txt \
         presidio-analyzer==2.2.366 spacy==3.8.18 tldextract==5.4.0 \
         "en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl" \
    && /app/.venv/bin/python -c "import spacy; spacy.load('en_core_web_sm')" \
    && uv pip freeze > /tmp/door-packages.txt \
    && /app/.venv/bin/python -c "import litellm.proxy.proxy_server" \
    && /app/.venv/bin/python -c "import azure.identity" \
    && test "$(uv pip show litellm | sed -n 's/^Version: //p')" = 1.110.3
COPY gateways/litellm/gateway/guard.py gateways/litellm/gateway/usage.py gateways/litellm/gateway/capture.py gateways/litellm/open/doorguard.py /etc/litellm/
COPY src/onedoorai /opt/onedoorai/onedoorai
# the AWS and Azure editions run this image too, with their own settings (DB-driven, Redis, the guardrail bridge)
COPY gateways/litellm/aws/config.yaml /etc/litellm/config-aws.yaml
COPY gateways/litellm/azure/config.yaml /etc/litellm/config-azure.yaml

FROM base AS classifier-build
# torch for the CPU from PyTorch's own index; transformers below 5 (Prompt Guard 2 scores wrongly on 5.x). transformers
# 4.57.6 needs tokenizers <= 0.23.0 and huggingface-hub < 1.0, older than the LiteLLM image's own (0.23.1, 1.32.0), so
# these two are not held: they are pinned to the versions the classifiers were measured with (0.22.2, 0.36.2), both
# inside LiteLLM's declared ranges (tokenizers >= 0.21, huggingface-hub >= 0.34). They are uninstalled first: an
# in-place downgrade left the image's own metadata behind, and transformers then refused to import. Every other package
# stays held, and LiteLLM is checked again after.
RUN grep -viE '^(tokenizers|huggingface-hub)==' /tmp/litellm-held.txt > /tmp/classifier-held.txt \
    && uv pip uninstall tokenizers huggingface-hub \
    && uv pip install --constraint /tmp/classifier-held.txt --index-url https://download.pytorch.org/whl/cpu torch==2.15.0 \
    && uv pip install --constraint /tmp/classifier-held.txt transformers==4.57.6 tokenizers==0.22.2 huggingface-hub==0.36.2 \
    && /app/.venv/bin/python -c "import transformers, tokenizers, huggingface_hub; assert (transformers.__version__, tokenizers.__version__, huggingface_hub.__version__) == ('4.57.6', '0.22.2', '0.36.2')" \
    && /app/.venv/bin/python -c "import litellm.proxy.proxy_server" \
    && test "$(uv pip show litellm | sed -n 's/^Version: //p')" = 1.110.3 \
    && /app/.venv/bin/python -c "from huggingface_hub import snapshot_download as d; d('Qwen/Qwen3Guard-Gen-0.6B', revision='fada3b2f655b89601929198343c94cd2f64d93cc', local_dir='/models/qwen3guard-gen-0.6b')" \
    && rm -rf /models/qwen3guard-gen-0.6b/.cache && chmod -R a+rX /models \
    && test -f /models/qwen3guard-gen-0.6b/LICENSE

FROM base AS gpu-build
# NVIDIA's CUDA libraries come with torch's CUDA wheels; the host needs the NVIDIA driver (580 or newer for CUDA 13) and
# the container toolkit. torch 2.14.1: the newest CUDA build of torch, and the one the T4 measurements used
# tokenizers and huggingface-hub as in classifier-build
RUN grep -viE '^(tokenizers|huggingface-hub)==' /tmp/litellm-held.txt > /tmp/classifier-held.txt \
    && uv pip uninstall tokenizers huggingface-hub \
    && uv pip install --constraint /tmp/classifier-held.txt --index-url https://download.pytorch.org/whl/cu130 torch==2.14.1 \
    && uv pip install --constraint /tmp/classifier-held.txt transformers==4.57.6 tokenizers==0.22.2 huggingface-hub==0.36.2 \
    && /app/.venv/bin/python -c "import transformers, tokenizers, huggingface_hub; assert (transformers.__version__, tokenizers.__version__, huggingface_hub.__version__) == ('4.57.6', '0.22.2', '0.36.2')" \
    && /app/.venv/bin/python -c "import litellm.proxy.proxy_server" \
    && test "$(uv pip show litellm | sed -n 's/^Version: //p')" = 1.110.3 \
    && /app/.venv/bin/python -c "from huggingface_hub import snapshot_download as d; d('Qwen/Qwen3Guard-Gen-0.6B', revision='fada3b2f655b89601929198343c94cd2f64d93cc', local_dir='/models/qwen3guard-gen-0.6b')" \
    && rm -rf /models/qwen3guard-gen-0.6b/.cache && chmod -R a+rX /models

# ---- the images: each stage's files copied into an empty image, so no earlier layer carries what was removed ----------
FROM base AS base-clean
RUN rm -f /usr/local/bin/uv /tmp/litellm-held.txt
FROM classifier-build AS classifier-clean
RUN rm -f /usr/local/bin/uv /tmp/litellm-held.txt /tmp/classifier-held.txt
FROM gpu-build AS gpu-clean
RUN rm -f /usr/local/bin/uv /tmp/litellm-held.txt /tmp/classifier-held.txt

FROM scratch AS door
COPY --from=base-clean / /
ENV PATH=/app/.venv/bin:/usr/local/sbin:/usr/local/bin:/usr/bin:/usr/sbin:/sbin:/bin \
    SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
    PRISMA_BINARY_CACHE_DIR=/opt/prisma/binaries \
    PRISMA_CLI_PATH=/opt/prisma/binaries/node_modules/.bin/prisma \
    PRISMA_CLI_QUERY_ENGINE_TYPE=binary \
    PRISMA_OFFLINE_MODE=true \
    CHECKPOINT_DISABLE=1 \
    LITELLM_LOCAL_MODEL_COST_MAP=True \
    DISABLE_SCHEMA_UPDATE=true \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp \
    PYTHONPATH=/opt/onedoorai \
    GATEWAY_CLOUD=vm \
    DOOR_GUARDRAILS=rules,presidio \
    DOOR_CLASSIFIER=off
LABEL org.opencontainers.image.title="OneDoorAI open door (LiteLLM open source parts, rule check, Presidio)" \
      org.opencontainers.image.source="https://github.com/fluxorsoft/onedoorai" \
      org.opencontainers.image.licenses="Apache-2.0 AND MIT"
WORKDIR /app
USER 65532:65532
EXPOSE 8080
ENTRYPOINT ["/app/.venv/bin/python", "/etc/litellm/guard.py"]
CMD ["--config", "/etc/litellm/config.yaml", "--port", "8080", "--num_workers", "1"]

FROM door AS door-classifier
USER root
# the door's own venv goes first: COPY merges, and the door's newer tokenizers and huggingface-hub metadata would
# stay beside the classifier's, and transformers would refuse to import
RUN rm -rf /app/.venv
COPY --from=classifier-clean /app/.venv /app/.venv
COPY --from=classifier-clean /models /models
RUN /app/.venv/bin/python -c "import transformers, torch, litellm.proxy.proxy_server; assert transformers.__version__ == '4.57.6'"
ENV DOOR_CLASSIFIER=qwen3guard-gen \
    CLASSIFIER_MODEL_DIR=/models/qwen3guard-gen-0.6b \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1
LABEL org.opencontainers.image.title="OneDoorAI open door with the prompt-injection classifier (Qwen3Guard-Gen-0.6B, CPU)" \
      org.opencontainers.image.licenses="Apache-2.0 AND MIT AND BSD-3-Clause"
USER 65532:65532

FROM door AS door-gpu
USER root
# the door's own venv goes first: COPY merges, and the door's newer tokenizers and huggingface-hub metadata would
# stay beside the classifier's, and transformers would refuse to import
RUN rm -rf /app/.venv
COPY --from=gpu-clean /app/.venv /app/.venv
COPY --from=gpu-clean /models /models
RUN /app/.venv/bin/python -c "import transformers, torch, litellm.proxy.proxy_server; assert transformers.__version__ == '4.57.6'"
ENV DOOR_CLASSIFIER=qwen3guard-gen \
    CLASSIFIER_MODEL_DIR=/models/qwen3guard-gen-0.6b \
    CLASSIFIER_DEVICE=cuda \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1
LABEL org.opencontainers.image.title="OneDoorAI open door with the prompt-injection classifier (Qwen3Guard-Gen-0.6B, NVIDIA GPU)" \
      org.opencontainers.image.licenses="Apache-2.0 AND MIT AND BSD-3-Clause AND LicenseRef-NVIDIA-CUDA"
USER 65532:65532
