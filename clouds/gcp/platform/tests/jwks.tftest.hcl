# 1.1.6 (D4, D12): agents by OIDC on Google Cloud. The <name>-jwks job publishes the allow-listed issuers' keys; it has
# no VPC (Cloud Run's default egress), runs as the runner, and only the runner may write the keys' secrets; the gateway
# may only read them. The gateway and the developers' door (never admin) get AGENT_ISSUERS and AGENT_JWKS_PREFIX.
# Nothing exists, and the gateway gets nothing new, while agent_issuers is empty.
mock_provider "google" {
  mock_data "google_project" {
    defaults = { number = "123456789012" }
  }
  mock_data "google_bigquery_default_service_account" {
    defaults = { email = "bq-123456789012@bigquery-encryption.iam.gserviceaccount.com" }
  }
}

override_resource {
  target          = google_service_account.runner
  override_during = plan
  values          = { email = "llmgw-runner@example-project.iam.gserviceaccount.com" }
}

override_resource {
  target          = google_service_account.gateway
  override_during = plan
  values          = { email = "llmgw-gateway@example-project.iam.gserviceaccount.com" }
}

variables {
  project = "example-project"
  images = {
    gateway = "x@sha256:0000000000000000000000000000000000000000000000000000000000000000"
    runner  = "x@sha256:0000000000000000000000000000000000000000000000000000000000000000"
    app     = "x@sha256:0000000000000000000000000000000000000000000000000000000000000000"
  }
  deletion_protection = false
}

run "off_without_agent_issuers" {
  command = plan
  variables {
    settings_dir = "./testdata/jwks"
  }
  assert {
    condition     = length(google_cloud_run_v2_job.jwks) == 0 && length(google_secret_manager_secret.jwks) == 0 && length(google_cloud_scheduler_job.jwks) == 0 && length(google_monitoring_alert_policy.jwks_stale) == 0
    error_message = "Nothing for D12 while agent_issuers is empty."
  }
  assert {
    condition     = alltrue([for k, e in local.environment : !contains(keys(e), "AGENT_ISSUERS") && !contains(keys(e), "AGENT_JWKS_PREFIX")])
    error_message = "No new gateway setting while agent_issuers is empty."
  }
}

run "on" {
  command = plan
  variables {
    settings_dir   = "./testdata/jwks"
    agent_issuers  = ["acme"]
    developer_door = { always_on = "none" }
  }
  assert {
    condition     = length(google_cloud_run_v2_job.jwks[0].template[0].template[0].vpc_access) == 0
    error_message = "The jwks job has no VPC: the gateway's network has no internet route."
  }
  assert {
    condition     = google_cloud_run_v2_job.jwks[0].template[0].template[0].service_account == "llmgw-runner@example-project.iam.gserviceaccount.com"
    error_message = "The jwks job runs as the runner."
  }
  assert {
    # the only writers are the runner's; the gateway only reads
    condition = alltrue([for k, b in google_secret_manager_secret_iam_member.jwks :
      b.member == "serviceAccount:llmgw-runner@example-project.iam.gserviceaccount.com" || (b.member == "serviceAccount:llmgw-gateway@example-project.iam.gserviceaccount.com" && b.role == "roles/secretmanager.secretAccessor")
    ])
    error_message = "Only the runner may write the published keys; the gateway may only read them."
  }
  assert {
    condition     = jsonencode(sort([for k, b in google_secret_manager_secret_iam_member.jwks : b.role if b.member == "serviceAccount:llmgw-runner@example-project.iam.gserviceaccount.com"])) == jsonencode(["roles/secretmanager.secretAccessor", "roles/secretmanager.secretVersionAdder", "roles/secretmanager.secretVersionManager"])
    error_message = "The runner reads, adds and destroys versions of the published keys."
  }
  assert {
    condition     = google_secret_manager_secret.jwks["acme"].secret_id == "llmgw-jwks-acme"
    error_message = "One secret per issuer."
  }
  assert {
    condition     = jsondecode(local.environment["gateway-europe-west2"].AGENT_ISSUERS)[0].name == "acme" && local.environment["gateway-europe-west2"].AGENT_JWKS_PREFIX == "example-project/llmgw-jwks-" && contains(keys(local.environment["developer-europe-west2"]), "AGENT_JWKS_PREFIX")
    error_message = "The gateway and the developers' door verify agents against the published keys."
  }
  assert {
    condition     = !contains(keys(local.environment["admin"]), "AGENT_ISSUERS") && !contains(keys(local.environment["admin"]), "AGENT_JWKS_PREFIX")
    error_message = "The admin service never accepts agents."
  }
  assert {
    condition     = google_cloud_scheduler_job.jwks[0].schedule == "5 * * * *" && length(google_monitoring_alert_policy.jwks_stale) == 1 && contains(keys(local.alerts), "jwks_failed")
    error_message = "Hourly, with an alert on a failure and on 3 hours without a refresh."
  }
}

run "an_unknown_issuer_is_refused" {
  command = plan
  variables {
    settings_dir  = "./testdata/jwks"
    agent_issuers = ["nobody"]
  }
  expect_failures = [check.agent_issuers]
}
