# 1.1.6 (D10): db_max_connections and db_pool_per_instance, both unset by default; set, the flag on both databases, the
# pool in GATEWAY_SETTINGS, the connection check against the new limit, and a warning in every plan (the apply restarts).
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

run "unset_nothing_changes" {
  command = plan
  variables {
    settings_dir = "../../../onboarding/settings"
  }
  assert {
    condition     = length(google_sql_database_instance.this.settings[0].database_flags) == 0 && !can(local.gateway_settings.general_settings.database_connection_pool_limit)
    error_message = "No flag and no pool setting while D10 is unset."
  }
}

run "both_set" {
  command = plan
  variables {
    settings_dir = "../../../onboarding/settings"
    db_replica   = true
    size         = { db_tier = "db-custom-2-7680", db_max_connections = 400, db_pool_per_instance = 10 }
  }
  assert {
    condition     = one(google_sql_database_instance.this.settings[0].database_flags).value == "400" && one(google_sql_database_instance.replica[0].settings[0].database_flags).value == "400"
    error_message = "max_connections on the primary and the copy alike."
  }
  assert {
    condition     = local.gateway_settings.general_settings.database_connection_pool_limit == 10
    error_message = "The pool is in GATEWAY_SETTINGS for every service."
  }
  expect_failures = [check.db_max_connections]
}

run "the_pool_must_fit_the_server_limit" {
  command = plan
  variables {
    settings_dir = "../../../onboarding/settings"
    size         = { db_max_connections = 100, db_pool_per_instance = 20 }
  }
  expect_failures = [google_sql_database_instance.this, check.db_max_connections]
}

run "beyond_cloud_sqls_limit_is_refused" {
  command = plan
  variables {
    settings_dir = "../../../onboarding/settings"
    size         = { db_max_connections = 300000 }
  }
  expect_failures = [var.size]
}

run "far_above_the_tiers_default_warns" {
  command = plan
  variables {
    settings_dir = "../../../onboarding/settings"
    size         = { db_tier = "db-g1-small", db_max_connections = 400 }
  }
  expect_failures = [check.db_max_connections, check.db_max_connections_memory]
}
