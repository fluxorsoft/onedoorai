# The whole platform planned with pretend providers (no cloud access): every switch off, then every switch on. It finds
# what `validate` cannot: type errors that only appear once the settings are read.
mock_provider "google" {
  mock_data "google_project" {
    defaults = { number = "123456789012" }
  }
  mock_data "google_bigquery_default_service_account" {
    defaults = { email = "bq-123456789012@bigquery-encryption.iam.gserviceaccount.com" }
  }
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

run "every_switch_off" {
  command = plan
  variables {
    settings_dir = "../../../onboarding/settings"
  }
}

run "every_switch_on" {
  command = plan
  variables {
    settings_dir       = "../../../core/settings/testdata/people"
    developer_door     = { always_on = "primary" }
    budget_alerts      = true
    spend_log_days     = 30
    db_replica         = true
    price_check        = { billing_export = "billing-project.billing_export.gcp_billing_export_v1_X" }
    audit_record       = { days = 30 }
    eval_gate          = { days = 30 }
    check_tool_traffic = true
    canary             = { region = "europe-west1", gateway = "y@sha256:1111111111111111111111111111111111111111111111111111111111111111" }
    cmek_keys = {
      europe-west2 = "projects/k/locations/europe-west2/keyRings/r/cryptoKeys/c"
      europe-west1 = "projects/k/locations/europe-west1/keyRings/r/cryptoKeys/c"
    }
    dashboard = { members = ["user:someone@example.com"] }
    images = {
      gateway   = "x@sha256:0000000000000000000000000000000000000000000000000000000000000000"
      runner    = "x@sha256:0000000000000000000000000000000000000000000000000000000000000000"
      app       = "x@sha256:0000000000000000000000000000000000000000000000000000000000000000"
      dashboard = "d@sha256:2222222222222222222222222222222222222222222222222222222222222222"
    }
    vpc_sc = { policy = "accessPolicies/1", identities = ["serviceAccount:deployer@example-project.iam.gserviceaccount.com"] }
  }
}

# After db_failover.sh the copy is the live database: the plan must refuse to replace it.
run "promoted_copy_refused" {
  command = plan
  variables {
    settings_dir = "../../../onboarding/settings"
    db_replica   = true
  }
  override_resource {
    target          = random_id.db
    values          = { hex = "abc123" }
    override_during = plan
  }
  override_data {
    target = data.google_sql_database_instances.now[0]
    values = { instances = [{ name = "llmgw-abc123-copy", instance_type = "CLOUD_SQL_INSTANCE" }] }
  }
  expect_failures = [google_sql_database_instance.replica]
}

# The eval gate with schema 3 settings: the bucket, the runner's create and read rights. (The evals test settings name a
# retiring model on purpose, a warning that a test plan counts as a failure, so the adapters settings are used here.)
run "eval_gate_on" {
  command = plan
  variables {
    settings_dir = "../../../core/settings/testdata/adapters"
    eval_gate    = { days = 30 }
  }
  assert {
    condition     = tostring(google_storage_bucket.evidence[0].retention_policy[0].retention_period) == "2592000" && length(google_storage_bucket_iam_member.evidence) == 2
    error_message = "the evidence bucket keeps every object, and the runner may only create and read"
  }
  assert {
    # a gate run is never a settings failure: its own line and alert (1.1.4)
    condition     = strcontains(google_logging_metric.this["gate_errors"].filter, "eval gate run failed") && !strcontains(google_logging_metric.this["config_failed"].filter, "eval gate") && google_monitoring_alert_policy.counter["gate_errors"].conditions[0].condition_threshold[0].threshold_value == 0
    error_message = "the eval gate's failures have their own alert, apart from the settings run's"
  }
}

# Bug H (live teardown of 1.1.4): destroy runs no image step, so the deploy workflow gives every image, the dashboard's
# too, the same placeholder; with the dashboard on, the platform must plan with those placeholders alone.
run "dashboard_on_placeholder_images" {
  command = plan
  variables {
    settings_dir = "../../../core/settings/testdata/adapters"
    eval_gate    = { days = 30 }
    dashboard    = { members = ["group:risk@example.com"] }
    images = {
      gateway   = "none@sha256:0000000000000000000000000000000000000000000000000000000000000000"
      runner    = "none@sha256:0000000000000000000000000000000000000000000000000000000000000000"
      app       = "none@sha256:0000000000000000000000000000000000000000000000000000000000000000"
      dashboard = "none@sha256:0000000000000000000000000000000000000000000000000000000000000000"
    }
  }
  assert {
    condition     = length(google_cloud_run_v2_service.dashboard) == 1
    error_message = "the dashboard plans with the workflow's placeholder image (what destroy gives it)"
  }
}

# The dashboard: one service in the primary region behind IAP, its own identity with read rights only, no secrets.
run "dashboard_on" {
  command = plan
  variables {
    settings_dir = "../../../core/settings/testdata/adapters"
    eval_gate    = { days = 30 }
    dashboard    = { members = ["group:risk@example.com"] }
    images = {
      gateway   = "x@sha256:0000000000000000000000000000000000000000000000000000000000000000"
      runner    = "x@sha256:0000000000000000000000000000000000000000000000000000000000000000"
      app       = "x@sha256:0000000000000000000000000000000000000000000000000000000000000000"
      dashboard = "d@sha256:2222222222222222222222222222222222222222222222222222222222222222"
    }
  }
  assert {
    condition     = length(google_cloud_run_v2_service.dashboard) == 1 && google_cloud_run_v2_service.dashboard[0].location == "europe-west2" && google_cloud_run_v2_service.dashboard[0].ingress == "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER"
    error_message = "one dashboard, in the primary region, reached only through the load balancer"
  }
  assert {
    condition     = google_compute_backend_service.dashboard[0].iap[0].enabled && length(google_iap_web_backend_service_iam_member.dashboard) == 1
    error_message = "IAP signs people in, and only the members given may pass"
  }
  assert {
    condition     = google_storage_bucket_iam_member.dashboard_evidence[0].role == "roles/storage.objectViewer" && google_bigquery_dataset_iam_member.dashboard_usage[0].role == "roles/bigquery.dataViewer" && google_project_iam_member.dashboard_jobs[0].role == "roles/bigquery.jobUser"
    error_message = "the dashboard may read the evidence and the usage, nothing more"
  }
  assert {
    condition     = alltrue([for c in google_cloud_run_v2_service.dashboard[0].template[0].containers : length([for e in c.env : e if length(e.value_source) > 0]) == 0])
    error_message = "the dashboard holds no secret"
  }
  assert {
    condition     = google_certificate_manager_certificate.trial[0].name == "llmgw-trial-dash"
    error_message = "the trial certificate also names the dashboard"
  }
  assert {
    condition     = google_cloud_run_v2_service.dashboard[0].template[0].scaling[0].min_instance_count == 0
    error_message = "by default no dashboard instance runs when nobody is looking (as in 1.1.4)"
  }
}

run "dashboard_always_on" {
  command = plan
  variables {
    settings_dir = "../../../core/settings/testdata/adapters"
    eval_gate    = { days = 30 }
    dashboard    = { members = ["group:risk@example.com"], min_instances = 1 }
    images = {
      gateway   = "x@sha256:0000000000000000000000000000000000000000000000000000000000000000"
      runner    = "x@sha256:0000000000000000000000000000000000000000000000000000000000000000"
      app       = "x@sha256:0000000000000000000000000000000000000000000000000000000000000000"
      dashboard = "d@sha256:2222222222222222222222222222222222222222222222222222222222222222"
    }
  }
  assert {
    condition     = google_cloud_run_v2_service.dashboard[0].template[0].scaling[0].min_instance_count == 1 && google_cloud_run_v2_service.dashboard[0].template[0].scaling[0].max_instance_count == 2
    error_message = "dashboard.min_instances keeps that many instances running"
  }
}

run "dashboard_min_instances_within_the_maximum" {
  command = plan
  variables {
    settings_dir = "../../../onboarding/settings"
    dashboard    = { min_instances = 3, maximum = 2 }
  }
  expect_failures = [var.dashboard]
}

run "dashboard_off_adds_nothing" {
  command = plan
  variables {
    settings_dir = "../../../onboarding/settings"
  }
  assert {
    condition     = length(google_cloud_run_v2_service.dashboard) == 0 && length(google_compute_backend_service.dashboard) == 0 && length(google_service_account.dashboard) == 0 && google_certificate_manager_certificate.trial[0].name == "llmgw-trial" && output.dashboard_address == null
    error_message = "with the switch off, the platform is as in 1.1.3"
  }
}

run "dashboard_needs_its_image" {
  command = plan
  variables {
    settings_dir = "../../../onboarding/settings"
    dashboard    = {}
  }
  expect_failures = [google_cloud_run_v2_service.dashboard]
}
