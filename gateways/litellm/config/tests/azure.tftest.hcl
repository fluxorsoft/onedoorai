# The Azure edition (cloud = "azure"): Azure OpenAI rows at the region's resource, with the catalogue's price, the
# deployment's name and no key; a row in a region without a resource is refused, and an Azure team is refused by the
# other editions.
mock_provider "litellm" {}
mock_provider "google" {}

variables {
  master_key   = "sk-test"
  settings_dir = "./tests/testdata/azure"
  cloud        = "azure"
  azure_openai_endpoints = {
    swedencentral = "https://od-se.openai.azure.com/"
    northeurope   = "https://od-ne.openai.azure.com"
  }
}

run "azure_openai_rows_at_each_regions_resource_with_no_key" {
  command = plan
  assert {
    condition = (litellm_model.this["support/chat/swedencentral"].custom_llm_provider == "azure" &&
      litellm_model.this["support/chat/swedencentral"].base_model == "gpt-4o-mini" &&
      litellm_model.this["support/chat/swedencentral"].pricing_base_model == "azure/gpt-4o-mini" &&
      litellm_model.this["support/chat/swedencentral"].api_version == "2024-10-21" &&
      litellm_model.this["support/chat/swedencentral"].model_api_base == "https://od-se.openai.azure.com" &&
      litellm_model.this["support/chat/northeurope"].model_api_base == "https://od-ne.openai.azure.com" &&
      litellm_model.this["support/chat/northeurope"].additional_litellm_params.order == "2" &&
      litellm_model.this["support/chat/swedencentral"].vertex_project == null &&
    litellm_model.this["support/chat/swedencentral"].model_api_key == null)
    error_message = "the azure-openai row"
  }
  assert {
    condition = (litellm_model.this["support/chat/swedencentral"].additional_litellm_params.input_cost_per_token == "1.5e-07" &&
      jsondecode(litellm_model.this["support/chat/swedencentral"].additional_litellm_params.onedoorai_model_info).location == "swedencentral" &&
    !contains(keys(litellm_model.this["support/chat/swedencentral"].additional_litellm_params), "api_key"))
    error_message = litellm_model.this["support/chat/swedencentral"].additional_litellm_params.onedoorai_model_info
  }
  assert {
    condition = (litellm_model.this["support/backup/swedencentral"].base_model == "nano" &&
      litellm_model.this["support/backup/swedencentral"].api_version == "2025-01-01-preview" &&
    !contains(keys(litellm_model.this["support/backup/swedencentral"].additional_litellm_params), "input_cost_per_token"))
    error_message = "the deployment's own name and API version; no price in the catalogue: LiteLLM's own list"
  }
}

run "a_region_without_a_resource_is_refused" {
  command = plan
  variables {
    azure_openai_endpoints = { swedencentral = "https://od-se.openai.azure.com" }
  }
  expect_failures = [litellm_model.this]
}

run "an_azure_team_is_refused_by_the_google_cloud_edition" {
  command = plan
  variables {
    cloud = "gcp"
  }
  expect_failures = [litellm_model.this]
}

run "an_azure_team_is_refused_by_the_aws_edition" {
  command = plan
  variables {
    cloud = "aws"
  }
  expect_failures = [litellm_model.this]
}
