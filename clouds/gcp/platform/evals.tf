# ---- the eval gate (eval_gate): a mode of the runner job, inside the network; GitHub only starts it -------------------
# MODE=gate runs `onedoorai gate` with the eval keys it reads from Secret Manager (llm-eval-key-<role> in the eval team's
# project; clouds/gcp/team lets only the runner read them) and writes the evidence here. The runner may create and read
# objects, never delete them, and the retention policy keeps each one unchanged: evidence is write-once.
#
# Locking the retention policy is never done here, nor by any workflow: it is its own step, run by a person after choosing
# the retention period (clouds/gcp/scripts/lock_evidence.sh). Terraform then leaves the lock as it finds it.
locals {
  gate_on = var.eval_gate != null
  gate_env = local.gate_on ? {
    EVIDENCE_STORE  = "gcs"
    EVIDENCE_BUCKET = google_storage_bucket.evidence[0].name
    GATE_DOOR       = "https://${var.domain}/v1"
    GATE_SETTINGS   = "/repo/settings/current"
    LLM_CA_PEM      = local.ca_pem # empty with a public certificate
    GATEWAY_CLOUD   = "gcp"        # 1.1.9: the evidence says where the gate ran
  } : {}
}

resource "google_storage_bucket" "evidence" {
  count                       = local.gate_on ? 1 : 0
  name                        = "${var.project}-${var.name}-evidence"
  location                    = var.primary_region
  uniform_bucket_level_access = true
  public_access_prevention    = "enforced"
  force_destroy               = !var.deletion_protection
  retention_policy {
    retention_period = var.eval_gate.days * 86400
    is_locked        = false
  }
  lifecycle {
    ignore_changes = [retention_policy[0].is_locked] # locked by its own step; a lock is never undone
  }
}

resource "google_storage_bucket_iam_member" "evidence" {
  for_each = local.gate_on ? toset(["roles/storage.objectCreator", "roles/storage.objectViewer"]) : toset([])
  bucket   = google_storage_bucket.evidence[0].name
  role     = each.key
  member   = "serviceAccount:${google_service_account.runner.email}"
}

output "evidence_bucket" { value = local.gate_on ? google_storage_bucket.evidence[0].name : null }
