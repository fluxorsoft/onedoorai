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
