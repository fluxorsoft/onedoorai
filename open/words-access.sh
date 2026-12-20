#!/bin/sh
# 1.1.9: the S3 identities for keeping the words, from the settings (generated/words/words.json, written by clouds/vm):
# the words service may write to each capture team's bucket words-<team> and nothing else; each named reader may read
# and list the buckets of the teams that name it, nothing else. Readers' keys: secrets/words-readers/<reader>.json,
# for the operator to hand to that reader only. Other identities in secrets/seaweedfs-s3.json are left as they are.
# Run it as root (sudo), in this folder, after each terraform apply that changes a team's capture: (OPEN-EDITION.md).
set -eu
cd "$(dirname "$0")"
umask 077
[ -f generated/words/words.json ] || { echo "generated/words/words.json is missing: terraform -chdir=../clouds/vm apply first" >&2; exit 1; }
[ -f secrets/words-shipper-access-key ] || { echo "secrets/words-shipper-access-key is missing: run ./setup.sh first" >&2; exit 1; }
cp secrets/seaweedfs-s3.json secrets/seaweedfs-s3.json.before-words
docker compose run --rm --no-deps --user 0 -v "$PWD/secrets:/srv/secrets" runner \
  words access --spec /srv/generated/words/words.json --config /srv/secrets/seaweedfs-s3.json --keys /srv/secrets
chmod 644 secrets/seaweedfs-s3.json secrets/words-shipper-access-key secrets/words-shipper-secret-key
chmod 700 secrets/words-readers
chmod 600 secrets/words-readers/*.json 2>/dev/null || true
rm -f secrets/seaweedfs-s3.json.before-words
docker compose restart seaweedfs
# the buckets (the runner's own identity makes them), then the shipper
docker compose run --rm runner words keep --spec /srv/generated/words/words.json --apply
echo "done. Add words to COMPOSE_PROFILES in .env and run docker compose up -d, so the words service runs."
