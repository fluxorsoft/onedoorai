# ---- agents by OIDC on Google Cloud (1.1.6, D4) and their issuers' keys (D12) -------------------------------------------
# Off unless agent_issuers names an issuer: nothing here exists then, and the gateway gets no new setting.
#
# The gateway's network has no internet route, so the gateway cannot fetch an identity provider's keys. A job of its own,
# <name>-jwks (the runner's image and service account, MODE=jwks), runs hourly with Cloud Run's default egress (no VPC),
# fetches the JWKS of the issuers named here only, checks it, and adds a new version of <name>-jwks-<issuer> when the set
# changes (old keys kept 7 days, newest 10 versions). The gateway reads that secret through Secret Manager, privately, as
# it reads the agents' map; it verifies agents' tokens against it only and never fetches. With nothing published an
# agent's call is 503 identity_unavailable; a failed refresh changes nothing at the gateway and raises an alert.
#
# Only the runner's service account may write these secrets (secretVersionAdder, and secretVersionManager to destroy
# versions beyond the newest 10); the gateway may only read them. Every add and destroy is in Secret Manager's audit log.
locals {
  jwks_on      = length(var.agent_issuers) > 0
  jwks_issuers = [for e in coalesce(module.settings.identity_issuers, []) : e if contains(var.agent_issuers, e.name)]
  jwks_env = local.jwks_on ? {
    AGENT_ISSUERS     = jsonencode(local.jwks_issuers)
    AGENT_JWKS_PREFIX = "${var.project}/${var.name}-jwks-"
  } : {}
}

check "agent_issuers" {
  assert {
    condition     = alltrue([for n in var.agent_issuers : contains([for e in local.jwks_issuers : e.name if try(e.door_audience, null) != null], n)])
    error_message = "agent_issuers: each name must be an issuer in the catalogue's identity_issuers with a door_audience."
  }
}

resource "google_secret_manager_secret" "jwks" {
  for_each  = toset(var.agent_issuers)
  secret_id = "${var.name}-jwks-${each.key}"
  replication {
    user_managed {
      dynamic "replicas" {
        for_each = var.regions
        content {
          location = replicas.key
        }
      }
    }
  }
}

resource "google_secret_manager_secret_iam_member" "jwks" {
  # the gateway reads; the runner reads the previous set (to keep rotated keys), adds versions and destroys old ones
  for_each = { for p in setproduct(var.agent_issuers, ["gateway", "reader", "writer", "pruner"]) : "${p[0]}/${p[1]}" => {
    issuer = p[0]
    role   = { gateway = "roles/secretmanager.secretAccessor", reader = "roles/secretmanager.secretAccessor", writer = "roles/secretmanager.secretVersionAdder", pruner = "roles/secretmanager.secretVersionManager" }[p[1]]
    member = p[1] == "gateway" ? google_service_account.gateway.email : google_service_account.runner.email
  } }
  secret_id = google_secret_manager_secret.jwks[each.value.issuer].id
  role      = each.value.role
  member    = "serviceAccount:${each.value.member}"
}

resource "google_cloud_run_v2_job" "jwks" {
  count               = local.jwks_on ? 1 : 0
  name                = "${var.name}-jwks"
  location            = var.primary_region
  deletion_protection = var.deletion_protection
  template {
    template {
      service_account = google_service_account.runner.email
      timeout         = "300s"
      max_retries     = 1
      # no vpc_access: the gateway's network has no internet route; this job's egress is Cloud Run's default
      containers {
        image = var.images.runner
        env {
          name  = "MODE"
          value = "jwks"
        }
        env {
          name  = "JWKS_ISSUERS"
          value = jsonencode(local.jwks_issuers)
        }
        env {
          name  = "JWKS_PROJECT"
          value = var.project
        }
        env {
          name  = "JWKS_PREFIX"
          value = "${var.name}-jwks-"
        }
        resources {
          limits = { cpu = "1", memory = "512Mi" }
        }
      }
    }
  }
  depends_on = [google_secret_manager_secret_iam_member.jwks]
}

resource "google_service_account" "jwks_scheduler" {
  count      = local.jwks_on ? 1 : 0
  account_id = "${var.name}-jwks-sched"
}

resource "google_cloud_run_v2_job_iam_member" "jwks_scheduler" {
  count    = local.jwks_on ? 1 : 0
  name     = google_cloud_run_v2_job.jwks[0].name
  location = var.primary_region
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.jwks_scheduler[0].email}"
}

resource "google_cloud_scheduler_job" "jwks" {
  count    = local.jwks_on ? 1 : 0
  name     = "${var.name}-jwks"
  region   = var.primary_region
  schedule = "5 * * * *"
  http_target {
    http_method = "POST"
    uri         = "https://run.googleapis.com/v2/projects/${var.project}/locations/${var.primary_region}/jobs/${google_cloud_run_v2_job.jwks[0].name}:run"
    oauth_token {
      service_account_email = google_service_account.jwks_scheduler[0].email
    }
  }
  depends_on = [google_cloud_run_v2_job_iam_member.jwks_scheduler]
}

# no successful refresh for 3 hours: the published keys may be going stale (a failed run alerts on its own)
resource "google_monitoring_alert_policy" "jwks_stale" {
  count                 = local.jwks_on ? 1 : 0
  display_name          = "${var.name}: no issuer keys published for 3 hours"
  combiner              = "OR"
  notification_channels = local.channels
  conditions {
    display_name = "no successful jwks refresh"
    condition_absent {
      filter   = "metric.type=\"logging.googleapis.com/user/${google_logging_metric.this["jwks_ok"].name}\" AND resource.type=\"cloud_run_job\""
      duration = "10800s"
      aggregations {
        alignment_period     = "3600s"
        per_series_aligner   = "ALIGN_SUM"
        cross_series_reducer = "REDUCE_SUM"
      }
    }
  }
}
