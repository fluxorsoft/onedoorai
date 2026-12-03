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
    condition     = jsonencode(module.settings) == jsonencode(jsondecode(file("testdata/upgrade-1.1.5.json")))
    error_message = "The settings module's outputs for the onboarding settings differ from 1.1.5's (testdata/upgrade-1.1.5.json)."
  }

  assert {
    condition     = length(google_sql_database_instance.this.settings[0].database_flags) == 0
    error_message = "A 1.1.5 deployment must get no database flags (D10 is off unless set)."
  }
}
