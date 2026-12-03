# 1.1.6 (D6): on Google Cloud a vllm row is made only for a listed endpoint at a private address; nothing else changes.
mock_provider "litellm" {}
mock_provider "google" {}

variables {
  master_key   = "sk-test"
  settings_dir = "./tests/testdata/vllm"
  own_model_endpoints = [
    { name = "qwen", url = "http://10.20.0.5:8000", insecure_private = true },
    { name = "priced", url = "https://vllm.models.corp.example.com", key_env = "VLLM_API_KEY_PRICED" },
  ]
  private_dns_suffixes = ["models.corp.example.com"]
}

run "listed_private_endpoints_are_served" {
  command = plan
  assert {
    condition = (litellm_model.this["orders/derived/europe-west2"].custom_llm_provider == "hosted_vllm" &&
      litellm_model.this["orders/derived/europe-west2"].base_model == "Qwen/Qwen3-0.6B" &&
    litellm_model.this["orders/derived/europe-west2"].model_api_base == "http://10.20.0.5:8000/v1")
    error_message = "the derived row"
  }
  assert {
    condition = jsondecode(litellm_model.this["orders/derived/europe-west2"].additional_litellm_params.onedoorai_model_info) == {
      licence              = "Apache-2.0", location = "europe-west2",
      input_cost_per_token = 5e-07, output_cost_per_token = 5e-07,
      cost_basis           = { gpu_hour_usd = 0.35, tokens_per_hour = 700000, estimated_on = "2026-12-03" }
    }
    error_message = litellm_model.this["orders/derived/europe-west2"].additional_litellm_params.onedoorai_model_info
  }
  assert {
    condition     = litellm_model.this["orders/priced/europe-west2"].additional_litellm_params.api_key == "os.environ/VLLM_API_KEY_PRICED"
    error_message = "the key is by reference"
  }
  assert {
    condition = (litellm_model.this["orders/priced/europe-west2"].additional_litellm_params.input_cost_per_token == "1e-07" &&
    !can(jsondecode(litellm_model.this["orders/priced/europe-west2"].additional_litellm_params.onedoorai_model_info).cost_basis))
    error_message = "a configured price has no cost_basis"
  }
  assert {
    condition = (litellm_model.this["orders/chat/europe-west2"].custom_llm_provider == "vertex_ai" &&
      litellm_model.this["orders/chat/europe-west2"].model_api_base == null &&
    jsonencode(keys(litellm_model.this["orders/chat/europe-west2"].additional_litellm_params)) == jsonencode(["order", "stream_timeout", "timeout"]))
    error_message = "the vertex row is as in 1.1.5"
  }
}

run "no_endpoints_listed_refuses_vllm_rows" {
  command = plan
  variables {
    own_model_endpoints = []
  }
  expect_failures = [litellm_model.this]
}

run "a_public_address_is_refused" {
  command = plan
  variables {
    own_model_endpoints = [
      { name = "qwen", url = "http://10.20.0.5:8000", insecure_private = true },
      { name = "priced", url = "https://vllm.models.corp.example.com", key_env = "VLLM_API_KEY_PRICED" },
    ]
    private_dns_suffixes = [] # the name is no longer known to be private
  }
  expect_failures = [litellm_model.this]
}

run "http_without_the_flag_is_refused" {
  command = plan
  variables {
    own_model_endpoints = [
      { name = "qwen", url = "http://10.20.0.5:8000" },
      { name = "priced", url = "https://vllm.models.corp.example.com", key_env = "VLLM_API_KEY_PRICED" },
    ]
  }
  expect_failures = [litellm_model.this]
}

run "a_network_range_counts_as_private" {
  command = plan
  variables {
    settings_dir = "./tests/testdata/vllm"
    own_model_endpoints = [
      { name = "qwen", url = "http://10.20.0.5:8000", insecure_private = true },
      { name = "priced", url = "https://vllm.models.corp.example.com", key_env = "VLLM_API_KEY_PRICED" },
    ]
  }
  assert {
    condition     = length(local.endpoint_problems["http://10.20.0.5:8000"]) == 0
    error_message = "10.20.0.5 is RFC 1918"
  }
}

run "an_open_edition_model_keeps_the_1_1_5_message" {
  command = plan
  variables {
    settings_dir        = "./tests/testdata/ollama"
    own_model_endpoints = []
  }
  expect_failures = [litellm_model.this]
}
