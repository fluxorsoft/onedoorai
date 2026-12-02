# ---- the dashboard (dashboard): read-only, behind the internal load balancer and Identity-Aware Proxy -------------------
# Off unless `dashboard` is set: nothing here exists then. One Cloud Run service in the primary region only: IAP on a
# cross-region internal Application Load Balancer supports a single serverless network endpoint group per backend
# service. Its own service account may only read: the evidence bucket (objectViewer), the usage dataset (dataViewer, and
# jobUser to run queries, each capped by DASHBOARD_MAX_BYTES). It has no LiteLLM key, no master key, no access to the
# admin service, the database or Secret Manager. The settings and their Git history are baked into its image at deploy
# time (scripts/images.sh), so the service needs no clone, no deploy key and no access to GitHub.
#
# Sign-in: IAP on the backend service (Google-managed OAuth client); dashboard.members are given
# roles/iap.httpsResourceAccessor. The app also verifies IAP's signed header (the google identity adapter) against this
# backend service's audience. Everyone signed in sees every page (no roles in the open dashboard).
locals {
  dash_on     = var.dashboard != null
  dash_domain = local.dash_on ? coalesce(try(var.dashboard.domain, null), "dashboard.${var.domain}") : ""
  dash_name   = "${var.name}-dashboard"
  dash_image  = try(var.images.dashboard, null)
}

resource "google_service_account" "dashboard" {
  count        = local.dash_on ? 1 : 0
  account_id   = local.dash_name
  display_name = "LLM gateway dashboard: reads evidence and usage, writes nothing"
}

resource "google_storage_bucket_iam_member" "dashboard_evidence" {
  count  = local.dash_on && local.gate_on ? 1 : 0
  bucket = google_storage_bucket.evidence[0].name
  role   = "roles/storage.objectViewer"
  member = "serviceAccount:${google_service_account.dashboard[0].email}"
}

resource "google_bigquery_dataset_iam_member" "dashboard_usage" {
  count      = local.dash_on && var.usage_bigquery ? 1 : 0
  dataset_id = google_bigquery_dataset.usage[0].dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = "serviceAccount:${google_service_account.dashboard[0].email}"
}

resource "google_project_iam_member" "dashboard_jobs" {
  count   = local.dash_on && var.usage_bigquery ? 1 : 0
  project = var.project
  role    = "roles/bigquery.jobUser"
  member  = "serviceAccount:${google_service_account.dashboard[0].email}"
}

resource "google_cloud_run_v2_service" "dashboard" {
  count                = local.dash_on ? 1 : 0
  name                 = local.dash_name
  location             = var.primary_region
  ingress              = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"
  invoker_iam_disabled = true # IAP on the load balancer signs people in; the app checks IAP's signed header too
  default_uri_disabled = true # only the load balancer reaches it
  deletion_protection  = var.deletion_protection
  template {
    service_account = google_service_account.dashboard[0].email
    timeout         = "60s"
    scaling {
      # 0 by default: starts on the first request (a cold start of a few seconds); dashboard.min_instances keeps some running
      min_instance_count = try(var.dashboard.min_instances, 0)
      max_instance_count = try(var.dashboard.maximum, 2)
    }
    containers {
      image = local.dash_image
      ports {
        container_port = 8080
      }
      resources {
        limits   = { cpu = "1", memory = try(var.dashboard.memory, "2Gi") }
        cpu_idle = true # billed only while answering
      }
      dynamic "env" {
        for_each = merge(
          {
            DASHBOARD_AUTH         = "iap"
            DASHBOARD_IAP_AUDIENCE = "/projects/${data.google_project.this.number}/global/backendServices/${google_compute_backend_service.dashboard[0].generated_id}"
            DASHBOARD_MAX_BYTES    = tostring(try(var.dashboard.max_bytes, 10737418240))
            DASHBOARD_DAYS         = tostring(try(var.dashboard.days, 90))
          },
          local.gate_on ? { EVIDENCE_STORE = "gcs", EVIDENCE_BUCKET = google_storage_bucket.evidence[0].name } : {},
          var.usage_bigquery ? { COST_SINK = "bigquery", USAGE_DATASET = "${var.project}.${google_bigquery_dataset.usage[0].dataset_id}" } : {},
        )
        content {
          name  = env.key
          value = env.value
        }
      }
      startup_probe {
        initial_delay_seconds = 2
        period_seconds        = 3
        failure_threshold     = 20
        timeout_seconds       = 2
        http_get {
          path = "/healthz"
        }
      }
    }
  }
  lifecycle {
    precondition {
      condition     = local.dash_image != null
      error_message = "dashboard needs its image: images.dashboard (scripts/images.sh with DASHBOARD=on)."
    }
  }
}

# The endpoint group names the service by its name, not by the resource, so the backend service (whose id is the IAP
# audience the service checks) does not depend on the service.
resource "google_compute_region_network_endpoint_group" "dashboard" {
  count                 = local.dash_on ? 1 : 0
  name                  = local.dash_name
  region                = var.primary_region
  network_endpoint_type = "SERVERLESS"
  cloud_run {
    service = local.dash_name
  }
}

resource "google_compute_backend_service" "dashboard" {
  count                 = local.dash_on ? 1 : 0
  name                  = local.dash_name
  load_balancing_scheme = "INTERNAL_MANAGED"
  protocol              = "HTTPS"
  backend {
    group = google_compute_region_network_endpoint_group.dashboard[0].id
  }
  iap {
    enabled = true # Google-managed OAuth client
  }
}

resource "google_iap_web_backend_service_iam_member" "dashboard" {
  for_each            = toset(local.dash_on ? try(var.dashboard.members, []) : [])
  web_backend_service = google_compute_backend_service.dashboard[0].name
  role                = "roles/iap.httpsResourceAccessor"
  member              = each.key
}

resource "google_dns_managed_zone" "dashboard" {
  count      = local.dash_on ? 1 : 0
  name       = local.dash_name
  dns_name   = "${local.dash_domain}."
  visibility = "private"
  private_visibility_config {
    networks {
      network_url = google_compute_network.this.id
    }
  }
}

resource "google_dns_record_set" "dashboard" {
  count        = local.dash_on ? 1 : 0
  managed_zone = google_dns_managed_zone.dashboard[0].name
  name         = "${local.dash_domain}."
  type         = "A"
  ttl          = 30
  routing_policy {
    dynamic "geo" {
      for_each = var.regions
      content {
        location = geo.key
        health_checked_targets {
          internal_load_balancers {
            load_balancer_type = "globalL7ilb"
            ip_address         = google_compute_address.front[geo.key].address
            port               = "443"
            ip_protocol        = "tcp"
            network_url        = google_compute_network.this.id
            project            = var.project
          }
        }
      }
    }
  }
  depends_on = [google_compute_global_forwarding_rule.front]
}

output "dashboard_address" {
  value = local.dash_on ? "https://${local.dash_domain}" : null
}
