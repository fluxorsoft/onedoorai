# 1.1.6 (D6): own vLLM servers. With own_model_endpoints empty nothing changes; listed, the runner gets the list, the
# network's ranges and the private suffixes (the config step checks each vllm row against them), and a key_secret is read
# by the gateways only, as the row's key_env.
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


run "off_by_default" {
  command = plan
  variables {
    settings_dir = "./testdata/jwks"
  }
  assert {
    condition     = length([for e in google_cloud_run_v2_job.runner.template[0].template[0].containers[0].env : e if startswith(e.name, "TF_VAR_own")]) == 0
    error_message = "The runner gets no own-model setting while own_model_endpoints is empty."
  }
}

run "on_with_a_key" {
  command = plan
  variables {
    settings_dir         = "./testdata/jwks"
    private_dns_suffixes = ["models.corp.example.com"]
    own_model_endpoints = [
      { name = "qwen", url = "http://10.60.0.9:8000", insecure_private = true },
      { name = "priced", url = "https://vllm.models.corp.example.com", key_env = "VLLM_API_KEY_PRICED", key_secret = "vllm-priced-key" },
    ]
  }
  assert {
    condition     = jsonencode(sort(jsondecode(local.own_models_runner_env.TF_VAR_vpc_ranges))) == jsonencode(["10.60.0.0/24", "10.60.1.0/24"])
    error_message = local.own_models_runner_env.TF_VAR_vpc_ranges
  }
  assert {
    condition     = length(jsondecode(local.own_models_runner_env.TF_VAR_own_model_endpoints)) == 2 && !strcontains(local.own_models_runner_env.TF_VAR_own_model_endpoints, "vllm-priced-key")
    error_message = "The runner gets the endpoints, never the key's secret name"
  }
  assert {
    condition     = google_secret_manager_secret_iam_member.own_model_key["priced"].member == "serviceAccount:llmgw-gateway@example-project.iam.gserviceaccount.com" && google_secret_manager_secret_iam_member.own_model_key["priced"].role == "roles/secretmanager.secretAccessor"
    error_message = "Only the gateway reads the key"
  }
  assert {
    condition     = alltrue([for k, e in local.secret_environment : contains(keys(e), "VLLM_API_KEY_PRICED") == (k != "admin")])
    error_message = "The gateways have the key; the admin service does not"
  }
}

run "a_key_secret_without_its_name_is_refused" {
  command = plan
  variables {
    settings_dir        = "./testdata/jwks"
    own_model_endpoints = [{ name = "priced", url = "https://vllm.internal", key_secret = "vllm-priced-key" }]
  }
  expect_failures = [check.own_model_endpoints]
}
