# Requirement A: a 1.1.5 Google deployment planned with 1.1.6 and the same settings changes images only. The platform is
# planned with the onboarding template's settings and every setting added after 1.1.5 left out. New 1.1.6 features add
# their own "not created" assertions here as they are built.
mock_provider "google" {
  mock_data "google_project" {
    defaults = { number = "123456789012" }
  }
  mock_data "google_bigquery_default_service_account" {
    defaults = { email = "bq-123456789012@bigquery-encryption.iam.gserviceaccount.com" }
  }
}

variables {
  project      = "example-project"
  settings_dir = "../../../onboarding/settings"
  images = {
    gateway = "x@sha256:0000000000000000000000000000000000000000000000000000000000000000"
    runner  = "x@sha256:0000000000000000000000000000000000000000000000000000000000000000"
    app     = "x@sha256:0000000000000000000000000000000000000000000000000000000000000000"
  }
  deletion_protection = false
}

run "upgrade_defaults" {
  command = plan

  assert {
    condition     = jsonencode({ for k, v in jsondecode(file("testdata/upgrade-1.1.5.json")) : k => module.settings[k] }) == jsonencode(jsondecode(file("testdata/upgrade-1.1.5.json")))
    error_message = "A settings module output 1.1.5 had differs from 1.1.5's (testdata/upgrade-1.1.5.json)."
  }

  # outputs added after 1.1.5: off for 1.1.5 settings
  assert {
    condition     = module.settings.key_desk == null && module.settings.identity_issuers == null
    error_message = "The key desk must be off for 1.1.5 settings."
  }

  assert {
    condition     = length(google_cloud_run_v2_job.jwks) == 0 && length(google_secret_manager_secret.jwks) == 0 && length(google_cloud_run_v2_service.keydesk) == 0 && length(google_service_account.keydesk) == 0 && alltrue([for k, e in local.environment : !contains(keys(e), "AGENT_ISSUERS")])
    error_message = "No key desk, JWKS job, secret, scheduler or account, and no AGENT_ISSUERS, for 1.1.5 settings."
  }

  assert {
    condition     = length(local.own_models_runner_env) == 0 && length(google_secret_manager_secret_iam_member.own_model_key) == 0 && alltrue([for k, e in local.secret_environment : length(e) == 4])
    error_message = "No own-model settings for the runner, no key grant and no new gateway secret for 1.1.5 settings (D6 is off unless set)."
  }

  assert {
    condition     = length(google_sql_database_instance.this.settings[0].database_flags) == 0
    error_message = "A 1.1.5 deployment must get no database flags (D10 is off unless set)."
  }
}
