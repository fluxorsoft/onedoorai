#!/usr/bin/env bash
# Terraform in Docker: scripts/tf.sh <folder> <terraform arguments>. Set GOOGLE_OAUTH_ACCESS_TOKEN for cloud work.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"; dir="$1"; shift
command -v cygpath >/dev/null && root="$(cygpath -m "$root")"
args=(-e CHECKPOINT_DISABLE=1 -e TF_IN_AUTOMATION=1)
[ -n "${CA_BUNDLE:-}" ] && args+=(-v "$CA_BUNDLE:/ca.pem:ro" -e SSL_CERT_FILE=/ca.pem)
[ -n "${GOOGLE_OAUTH_ACCESS_TOKEN:-}" ] && args+=(-e GOOGLE_OAUTH_ACCESS_TOKEN)
for v in $(env | grep -o '^TF_VAR_[a-z_]*' || true); do args+=(-e "$v"); done
run() { MSYS_NO_PATHCONV=1 docker run --rm -v "$root:/repo" -w "/repo/$dir" "${args[@]}" hashicorp/terraform:1.16.5 "$@"; }
# 1.1.6 (D10): a plan or apply that changes Cloud SQL's database_flags says so first and last (the apply restarts it)
case "${1:-}" in
  plan|apply)
    out="$(mktemp)"; set +e; run "$@" | tee "$out"; code=${PIPESTATUS[0]}; set -e
    if grep -Eq '^[[:space:]]*[-+~][[:space:]]+(database_flags|name[[:space:]]+= "max_connections")' "$out"; then
      echo "WARNING: this apply restarts Cloud SQL (and its copy): database_flags change. Schedule it (docs/OPERATIONS.md)." >&2
    fi
    rm -f "$out"; exit "$code" ;;
  *) run "$@" ;;
esac
