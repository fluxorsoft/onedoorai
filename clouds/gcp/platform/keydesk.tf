# ---- the key desk (1.1.6, D2): a signed-in person gets their own key, nothing else -------------------------------------
# On when the settings put a member on the key desk (`keydesk: true` on a member or a team); nothing here exists
# otherwise. One Cloud Run service in the primary region, behind the internal load balancer under its own name
# (keydesk.<domain>, or key_desk.domain); people's OIDC tokens authenticate them, so Cloud Run's own IAM check is off.
#
# What it may do, and nothing more:
# - read the llm-key-<handle> secret of each member on the key desk (granted in clouds/gcp/team); no other secret: not
#   the master key, the database address, a team's or an eval key;
# - create its audit objects under evidence/audit/keydesk- in the evidence bucket (an IAM condition), never read, list,
#   replace or delete one (the bucket's retention keeps them);
# - nothing on the admin service, the database or the gateway: it has no role there, and the service holds no master key.
# Its settings are the issuers with a keydesk_audience and the key-desk members (no one else), as environment values.
locals {
  desk_on      = module.settings.key_desk != null
  desk_name    = "${var.name}-keydesk"
  desk_domain  = local.desk_on ? coalesce(try(var.key_desk.domain, null), "keydesk.${var.domain}") : ""
  desk_issuers = [for e in coalesce(module.settings.identity_issuers, []) : e if try(e.keydesk_audience, null) != null]
  desk_members = { for t, v in module.settings.teams : t => {
    project = v.project
    members = [for m in v.members : merge({ handle = m.handle, id = m.id }, can(m.email) ? { email = m.email } : {}, can(m.identity) ? { identity = m.identity } : {}) if can(m.keydesk)]
  } if length([for m in v.members : 1 if can(m.keydesk)]) > 0 }
}

resource "google_service_account" "keydesk" {
  count        = local.desk_on ? 1 : 0
  account_id   = local.desk_name
  display_name = "LLM gateway key desk: reads members' own keys, writes its audit objects"
}

resource "google_storage_bucket_iam_member" "keydesk_audit" {
  count  = local.desk_on && local.gate_on ? 1 : 0
  bucket = google_storage_bucket.evidence[0].name
  role   = "roles/storage.objectCreator"
  member = "serviceAccount:${google_service_account.keydesk[0].email}"
  condition {
    title      = "keydesk-audit-only"
    expression = "resource.name.startsWith(\"projects/_/buckets/${google_storage_bucket.evidence[0].name}/objects/evidence/audit/keydesk-\")"
  }
}

resource "google_cloud_run_v2_service" "keydesk" {
  count                = local.desk_on ? 1 : 0
  name                 = local.desk_name
  location             = var.primary_region
  ingress              = "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"
  invoker_iam_disabled = true # a person's OIDC token for the key desk's audience authenticates each request
  default_uri_disabled = true # only the load balancer reaches it
  deletion_protection  = var.deletion_protection
  template {
    service_account = google_service_account.keydesk[0].email
    timeout         = "30s"
    scaling {
      min_instance_count = try(var.key_desk.min_instances, 0)
      max_instance_count = try(var.key_desk.maximum, 1) # the limits (10 an hour a person, 30 a minute an address) are per instance
    }
    containers {
      image = var.images.gateway # the door image, run as GATEWAY_ROLE=keydesk: no LiteLLM is started
      ports {
        container_port = 8080
      }
      resources {
        limits   = { cpu = "1", memory = "512Mi" }
        cpu_idle = true
      }
      dynamic "env" {
        for_each = {
          GATEWAY_ROLE    = "keydesk"
          GATEWAY_CLOUD   = "gcp"
          KEYDESK_HOST    = "0.0.0.0"
          KEYDESK_PORT    = "8080"
          KEYDESK_ISSUERS = jsonencode(local.desk_issuers)
          KEYDESK_MEMBERS = jsonencode(local.desk_members)
          KEY_STORE       = "secret-manager"
          AUDIT_STORE     = "gcs"
          EVIDENCE_BUCKET = local.gate_on ? google_storage_bucket.evidence[0].name : ""
        }
        content {
          name  = env.key
          value = env.value
        }
      }
      startup_probe {
        initial_delay_seconds = 1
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
      condition     = local.gate_on
      error_message = "the key desk keeps an audit object for every retrieval and refusal in the evidence bucket: set eval_gate (its retention keeps them)."
    }
    precondition {
      condition     = length(local.desk_issuers) > 0
      error_message = "the key desk needs an identity issuer with a keydesk_audience in the catalogue's identity_issuers."
    }
  }
  depends_on = [google_storage_bucket_iam_member.keydesk_audit]
}

resource "google_compute_region_network_endpoint_group" "keydesk" {
  count                 = local.desk_on ? 1 : 0
  name                  = local.desk_name
  region                = var.primary_region
  network_endpoint_type = "SERVERLESS"
  cloud_run {
    service = local.desk_name
  }
}

resource "google_compute_backend_service" "keydesk" {
  count                 = local.desk_on ? 1 : 0
  name                  = local.desk_name
  load_balancing_scheme = "INTERNAL_MANAGED"
  protocol              = "HTTPS"
  backend {
    group = google_compute_region_network_endpoint_group.keydesk[0].id
  }
}

resource "google_dns_managed_zone" "keydesk" {
  count      = local.desk_on ? 1 : 0
  name       = local.desk_name
  dns_name   = "${local.desk_domain}."
  visibility = "private"
  private_visibility_config {
    networks {
      network_url = google_compute_network.this.id
    }
  }
}

resource "google_dns_record_set" "keydesk" {
  count        = local.desk_on ? 1 : 0
  managed_zone = google_dns_managed_zone.keydesk[0].name
  name         = "${local.desk_domain}."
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

output "keydesk_address" {
  value = local.desk_on ? "https://${local.desk_domain}" : null
}
