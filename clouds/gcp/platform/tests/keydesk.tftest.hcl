# 1.1.6 (D2): the key desk on Google Cloud. Its service account may read the llm-key secret of each member on the key
# desk and nothing else; it may create audit objects under evidence/audit/keydesk- only; it is not given run.invoker on
# anything, and the service holds no master key or database address. Off for settings with no member on the key desk.
mock_provider "google" {
  mock_data "google_project" {
    defaults = { number = "123456789012" }
  }
  mock_data "google_bigquery_default_service_account" {
    defaults = { email = "bq-123456789012@bigquery-encryption.iam.gserviceaccount.com" }
  }
}

override_resource {
  target          = google_service_account.keydesk
  override_during = plan
  values          = { email = "llm-keydesk@example-project.iam.gserviceaccount.com" }
}

override_resource {
  target          = google_service_account.runner
  override_during = plan
  values          = { email = "llm-runner@example-project.iam.gserviceaccount.com" }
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

run "key_desk_off_without_desk_members" {
  command = plan
  variables {
    settings_dir = "../../../onboarding/settings"
  }
  assert {
    condition     = length(google_cloud_run_v2_service.keydesk) == 0 && length(google_service_account.keydesk) == 0 && length(google_storage_bucket_iam_member.keydesk_audit) == 0
    error_message = "No key desk without members on it."
  }
  assert {
    condition     = length(module.team["orders"].keydesk_secrets) == 0
    error_message = "No secret binding for a key desk that is off."
  }
}

run "key_desk_on" {
  command = plan
  variables {
    settings_dir = "./testdata/keydesk"
    eval_gate    = { days = 30 }
  }
  assert {
    condition     = google_cloud_run_v2_service.keydesk[0].ingress == "INGRESS_TRAFFIC_INTERNAL_LOAD_BALANCER" && google_cloud_run_v2_service.keydesk[0].default_uri_disabled
    error_message = "The key desk is reached through the internal load balancer only."
  }
  assert {
    # only the member on the key desk; ann (no keydesk) is not readable by it
    condition     = jsonencode(module.team["orders"].keydesk_secrets) == jsonencode(["llm-key-dev-one"])
    error_message = "The key desk reads the key-desk members' secrets only."
  }
  assert {
    condition = alltrue([for e in google_cloud_run_v2_service.keydesk[0].template[0].containers[0].env :
    !can(regex("MASTER|DATABASE|ADMIN|SALT|REDIS", e.name))])
    error_message = "The key desk's environment holds no master key, database, admin or Redis setting."
  }
  assert {
    condition     = length([for e in google_cloud_run_v2_service.keydesk[0].template[0].containers[0].env : e if e.value_source != null && length(e.value_source) > 0]) == 0
    error_message = "The key desk is given no secret through its environment."
  }
  assert {
    condition     = google_storage_bucket_iam_member.keydesk_audit[0].role == "roles/storage.objectCreator" && strcontains(google_storage_bucket_iam_member.keydesk_audit[0].condition[0].expression, "/objects/evidence/audit/keydesk-")
    error_message = "The key desk may only create its audit objects."
  }
  assert {
    condition     = jsondecode([for e in google_cloud_run_v2_service.keydesk[0].template[0].containers[0].env : e.value if e.name == "KEYDESK_MEMBERS"][0]) == { orders = { project = "orders-project-id", members = [{ handle = "dev-one", id = "", identity = { issuer = "acme", subject = "kc-1" } }] } }
    error_message = "The key desk is told about the key-desk members only."
  }
  assert {
    condition     = !contains([for k, b in google_cloud_run_v2_service_iam_member.admin : b.member], "serviceAccount:llm-keydesk@example-project.iam.gserviceaccount.com") && google_service_account.keydesk[0].email == "llm-keydesk@example-project.iam.gserviceaccount.com"
    error_message = "The key desk may not call the admin service."
  }
  assert {
    # found live (1.1.6): a member with an email but no Google account (`id`) was granted user:<email> on its secret
    condition     = jsonencode(module.team["orders"].person_grants) == jsonencode(["user:ann@example.com"])
    error_message = "Only a member with a Google account (id) is granted its own secret in IAM."
  }
  assert {
    condition     = output.keydesk_address == "https://keydesk.${var.domain}"
    error_message = output.keydesk_address
  }
}

run "key_desk_needs_the_evidence_bucket" {
  command = plan
  variables {
    settings_dir = "./testdata/keydesk"
  }
  expect_failures = [google_cloud_run_v2_service.keydesk]
}
