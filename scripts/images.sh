#!/usr/bin/env bash
# Verifies LiteLLM's signature, builds the three images, pushes them and prints them by digest (JSON).
# DASHBOARD=on (the platform's dashboard switch, or a release) also builds the dashboard, with the settings and their Git
# history baked in. OPEN=on (a release) also builds the open edition's images: door, door-classifier and door-gpu
# (gateways/litellm/open/Dockerfile) and runner-open; a Google Cloud deployment never builds them.
#   REPO=europe-docker.pkg.dev/<project>/<name> SETTINGS_DIR=settings/example scripts/images.sh
set -euo pipefail
cd "$(dirname "$0")/.."
: "${REPO:?}" "${SETTINGS_DIR:=settings/example}"
base="$(tr -d '\r\n' < gateways/litellm/LITELLM_IMAGE)"
cosign verify "$base" \
  --certificate-identity="https://github.com/BerriAI/project-releaser/.github/workflows/release.yml@refs/heads/main" \
  --certificate-oidc-issuer="https://token.actions.githubusercontent.com" > /dev/null
echo "signature verified: $base" >&2
tag="$(git rev-parse --short HEAD)-${GITHUB_RUN_ID:-local}"
# RUNNER_GATE=on (eval_gate in the platform settings): the runner image also holds the eval gate (onedoorai[inspect])
gate=()
if [ "${RUNNER_GATE:-off}" = on ]; then
  gate=(--build-arg GATE=on --build-arg BASE=python:3.13-slim --build-arg "GATE_PACKAGES=${GATE_PACKAGES:-}")
fi
build() {
  case "$1" in
    gateway) docker build -q --build-arg "LITELLM_IMAGE=$base" -t "$REPO/gateway:$tag" -f gateways/litellm/gateway/Dockerfile . ;;
    runner) docker build -q --build-arg "SETTINGS_DIR=$SETTINGS_DIR" "${gate[@]}" -t "$REPO/runner:$tag" -f gateways/litellm/runner/Dockerfile . ;;
    app) docker build -q -t "$REPO/app:$tag" apps ;;
    runner-open)  # the open edition's runner: the jobs and the eval gate (onedoorai[inspect]), run by open/compose.yaml
      docker build -q --build-arg GATE=on --build-arg BASE=python:3.13-slim --build-arg SETTINGS_DIR=settings/open-example         -t "$REPO/runner-open:$tag" -f gateways/litellm/runner/Dockerfile . ;;
    door|door-classifier|door-gpu)
      docker build -q --build-arg "LITELLM_IMAGE=$base" --target "$1" -t "$REPO/$1:$tag" -f gateways/litellm/open/Dockerfile . ;;
    dashboard)
      mkdir -p .dashboard
      PYTHONPATH=src python3 -m onedoorai dashboard history --settings "$SETTINGS_DIR" --out .dashboard/history.json >&2 ||
        cp dashboard/no-history.json .dashboard/history.json
      docker build -q --build-arg "SETTINGS_DIR=$SETTINGS_DIR" --build-arg HISTORY=.dashboard/history.json         -t "$REPO/dashboard:$tag" -f dashboard/Dockerfile . ;;
  esac
}
out="${KEEP:-}" # images to keep as they are (JSON)
[ -n "$out" ] || out="{}"
all="gateway runner app"
[ "${DASHBOARD:-off}" = on ] && all="$all dashboard"
[ "${OPEN:-off}" = on ] && all="$all door door-classifier door-gpu runner-open"
for i in ${ONLY:-$all}; do
  build "$i" >&2
  docker push -q "$REPO/$i:$tag" >&2
  out="$(jq -c --arg k "$i" --arg v "$(docker inspect --format '{{index .RepoDigests 0}}' "$REPO/$i:$tag")" '.[$k] = $v' <<< "$out")"
done
echo "$out"
