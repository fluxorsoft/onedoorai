# 1.1.6 (D7, D8): vLLM models in the catalogue. Their fields are for provider vllm only; a licence and an endpoint are
# required; a price derived from GPU hours is for vllm only and needs estimated_on and basis (it is an estimate).

run "vllm_models_are_accepted" {
  command = plan
  variables {
    dir = "../../clouds/vm/files/tests/testdata/vllm"
  }
  assert {
    condition     = length(output.errors) == 0
    error_message = join("; ", output.errors)
  }
  assert {
    condition     = output.deployments["orders/derived/on-prem-eu"].provider == "vllm"
    error_message = jsonencode(output.deployments)
  }
}

run "broken_vllm_settings_stop_the_plan" {
  command = plan
  variables {
    dir = "./testdata/vllm-broken"
  }
  expect_failures = [output.teams, output.deployments]
  assert {
    condition = alltrue([for want in [
      "model 'qwen3-vllm': endpoint is vLLM's address",
      "model 'qwen3-vllm': licence is required",
      "model 'qwen3-vllm': a derived price needs estimated_on",
      "model 'qwen3-vllm': a derived price needs basis",
      "model 'priced-vllm': gpu_hour_usd is 0 or more and tokens_per_hour above 0",
      "model 'priced-vllm': key_env is VLLM_API_KEY or VLLM_API_KEY_<NAME>",
      "model 'free-vllm' sets licence, which are for provider vllm only",
    ] : anytrue([for e in output.errors : strcontains(e, want)])])
    error_message = join("; ", output.errors)
  }
}

run "a_derived_price_is_for_vllm_only" {
  command = plan
  variables {
    dir = "./testdata/vllm-broken"
  }
  expect_failures = [output.teams, output.deployments]
  assert {
    condition     = !anytrue([for e in output.errors : strcontains(e, "price is {input, output}") && strcontains(e, "qwen3-vllm")])
    error_message = "a derived price must not also be told it is not {input, output}"
  }
}
