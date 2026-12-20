#!/bin/sh
# Makes what open/compose.yaml needs, once, with random values that are never printed: .env (0600, owned by the user who
# runs sudo, who runs docker compose), secrets/ (0700) and
# keys/ (0700, owned by the containers' user 65532). Run it as root (sudo) on the VM, in this folder. It never overwrites.
set -eu
cd "$(dirname "$0")"
umask 077
rand() { head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'; }
[ -f .env ] || cat > .env <<ENV
# COMPOSE_PROFILES: one door (standard | classifier | gpu), and any of ollama, dashboard, keydesk
COMPOSE_PROFILES=standard,ollama
LITELLM_MASTER_KEY=sk-$(rand)
LITELLM_SALT_KEY=sk-$(rand)
POSTGRES_PASSWORD=$(rand)
EVIDENCE_BUCKET=evidence
ENV
mkdir -p secrets keys
# generated/ holds no secret (the door's config names its keys by reference): terraform writes it as the user who ran
# sudo, and the containers read it, so it is not closed like the rest
[ -d generated ] || mkdir -m 755 generated
chown "${SUDO_UID:-0}:${SUDO_GID:-0}" generated
w=$(rand) r=$(rand) a=$(rand) s=$(rand) da=$(rand) ds=$(rand)
[ -f secrets/usage-writer-password ] || { printf '%s' "$w" > secrets/usage-writer-password
  printf 'postgresql://usage_writer:%s@postgres:5432/usage' "$w" > secrets/usage-writer-dsn; }
[ -f secrets/usage-reader-password ] || { printf '%s' "$r" > secrets/usage-reader-password
  printf 'postgresql://usage_reader:%s@postgres:5432/usage' "$r" > secrets/usage-reader-dsn; }
# two S3 identities: the runner's (writes evidence, makes the bucket) and the dashboard's, which may only read and list
[ -f secrets/seaweedfs-s3.json ] || { printf '%s' "$a" > secrets/evidence-access-key; printf '%s' "$s" > secrets/evidence-secret-key
  printf '%s' "$da" > secrets/dashboard-evidence-access-key; printf '%s' "$ds" > secrets/dashboard-evidence-secret-key
  printf '{"identities": [{"name": "evidence", "credentials": [{"accessKey": "%s", "secretKey": "%s"}], "actions": ["Read", "Write", "List", "Admin"]}, {"name": "dashboard", "credentials": [{"accessKey": "%s", "secretKey": "%s"}], "actions": ["Read", "List"]}]}' "$a" "$s" "$da" "$ds" > secrets/seaweedfs-s3.json; }
[ -f secrets/dashboard-evidence-access-key ] || echo "secrets/seaweedfs-s3.json has no read-only dashboard identity: add one (docs/OPEN-EDITION.md#security)" >&2
# 1.1.6: the key desk's S3 identity may only write under evidence/audit/keydesk-*: it cannot read or list anything,
# or write anywhere else. SeaweedFS's Write also allows a delete there: the bucket's Object Lock retention is what keeps
# the audit objects (docs/EVIDENCE-S3.md). Added to an existing secrets/seaweedfs-s3.json too (restart seaweedfs)
bucket=$(sed -n 's/^EVIDENCE_BUCKET=//p' .env | head -n 1)
if ! grep -q '"name": "keydesk"' secrets/seaweedfs-s3.json; then
  ka=$(rand) ks=$(rand)
  printf '%s' "$ka" > secrets/keydesk-evidence-access-key; printf '%s' "$ks" > secrets/keydesk-evidence-secret-key
  sed -i 's#]}$#, {"name": "keydesk", "credentials": [{"accessKey": "'"$ka"'", "secretKey": "'"$ks"'"}], "actions": ["Write:'"${bucket:-evidence}"'/evidence/audit/keydesk-*"]}]}#' secrets/seaweedfs-s3.json
fi
# the members folder: the key step writes each key-desk member's key there, the key desk reads it (read-only)
mkdir -p keys/members
# 1.1.9: the words folder, where the door writes a team's kept words for the words service to ship (closed to every
# other user of the VM), and the shipper's S3 key (its identity is written by words-access.sh, from the settings)
[ -d words ] || mkdir words
[ -f secrets/words-shipper-access-key ] || { printf '%s' "$(rand)" > secrets/words-shipper-access-key; printf '%s' "$(rand)" > secrets/words-shipper-secret-key; }
# the folder is closed to every other user of the VM; its files are mounted one by one into the containers, which run as
# their own users, so the files themselves are readable (0644) inside the closed folder
chmod 600 .env
# docker compose reads .env as the user who runs it: the user who ran sudo (already in the docker group, so already able
# to run anything as root through Docker); still closed to every other user
chown "${SUDO_UID:-0}:${SUDO_GID:-0}" .env
chmod 700 secrets keys
chmod 644 secrets/*
chown -R 65532:65532 keys 2>/dev/null || echo "keys/: run as root to give it to the containers' user (65532)" >&2
chmod 700 words
chown 65532:65532 words 2>/dev/null || echo "words/: run as root to give it to the containers' user (65532)" >&2
echo "done: .env, secrets/ and keys/ (values not shown). Next: only if a catalogue row uses Gemini, its API key into the key store (docs/KEY-STORE.md)."
