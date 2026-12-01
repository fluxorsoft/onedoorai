#!/usr/bin/env bash
# Locks the retention policy of the eval gate's evidence bucket: its own step, run by a person, never by a workflow.
#
#   PROJECT=your-project-id NAME=llmgw DAYS=365 CONFIRM=lock-your-project-id-llmgw-evidence clouds/gcp/scripts/lock_evidence.sh
#
# Choose the retention period first (eval_gate.days in the platform settings, deployed), then run this with DAYS equal to
# it. What Cloud Storage guarantees once a bucket's retention policy is locked (Google's Bucket Lock documentation):
#   - the policy cannot be removed, and its retention period cannot be reduced; it can be increased;
#   - no object can be deleted or replaced until it has been in the bucket for the retention period;
#   - the bucket cannot be deleted until every object in it has met the retention period (so a project holding it
#     cannot be emptied before then);
#   - locking cannot be undone.
# Nothing more is claimed here. The platform's Terraform leaves the lock as it finds it (ignore_changes), and refuses
# eval_gate.lock in the settings, so no deploy and no evaluation workflow can lock (or try to unlock) the bucket.
set -euo pipefail
if [ -n "${GITHUB_ACTIONS:-}" ] || [ -n "${CI:-}" ]; then
  echo "lock_evidence.sh is run by a person, not by a workflow" >&2
  exit 1
fi
# gcloud asks for its own confirmation before it locks, and with no terminal it answers no (even with --quiet), after the
# checks below had run: refuse at once, before anything is read or changed (since 1.1.4)
if [ ! -t 0 ]; then
  echo "lock_evidence.sh needs a terminal: gcloud asks you to confirm the lock. Run it in an interactive shell (not piped," >&2
  echo "not under nohup or a scheduler)" >&2
  exit 1
fi
: "${PROJECT:?PROJECT is the gateway project}" "${DAYS:?DAYS is the retention period you chose, in days}"
NAME="${NAME:-llmgw}"
bucket="$PROJECT-$NAME-evidence"
[ "${CONFIRM:-}" = "lock-$bucket" ] || { echo "set CONFIRM=lock-$bucket to lock gs://$bucket for good" >&2; exit 1; }
seconds="$(gcloud storage buckets describe "gs://$bucket" --project="$PROJECT" --format='value(retention_policy.retentionPeriod)')"
[ "$seconds" = "$((DAYS * 86400))" ] || {
  echo "gs://$bucket keeps objects for ${seconds:-no} seconds, not $DAYS days: deploy eval_gate.days first" >&2
  exit 1
}
locked="$(gcloud storage buckets describe "gs://$bucket" --project="$PROJECT" --format='value(retention_policy.isLocked)')"
[ "${locked,,}" != true ] || { echo "gs://$bucket is already locked"; exit 0; }
gcloud storage buckets update "gs://$bucket" --project="$PROJECT" --lock-retention-period
echo "gs://$bucket: the retention policy ($DAYS days) is locked"
