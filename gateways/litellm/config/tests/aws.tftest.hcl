# The AWS edition (cloud = "aws"): Bedrock rows in the row's region, with the catalogue's price and no key; a Google
# Cloud team or a Vertex model is refused here, and the Google Cloud edition's rows are unchanged by default.
mock_provider "litellm" {}
mock_provider "google" {}

variables {
  master_key   = "sk-test"
  settings_dir = "./tests/testdata/aws"
  cloud        = "aws"
}

run "bedrock_rows_in_their_region_with_no_key" {
  command = plan
  assert {
    condition = (litellm_model.this["support/chat/eu-north-1"].custom_llm_provider == "bedrock" &&
      litellm_model.this["support/chat/eu-north-1"].base_model == "converse/eu.amazon.nova-micro-v1:0" &&
      litellm_model.this["support/chat/eu-north-1"].vertex_project == null &&
      litellm_model.this["support/chat/eu-north-1"].aws_region_name == "eu-north-1" &&
    !contains(keys(litellm_model.this["support/chat/eu-north-1"].additional_litellm_params), "aws_region_name"))
    error_message = "the bedrock row"
  }
  assert {
    condition = (litellm_model.this["support/chat/eu-north-1"].additional_litellm_params.input_cost_per_token == "4.6e-08" &&
      jsondecode(litellm_model.this["support/chat/eu-north-1"].additional_litellm_params.onedoorai_model_info).location == "eu-north-1" &&
      !can(jsondecode(litellm_model.this["support/chat/eu-north-1"].additional_litellm_params.onedoorai_model_info).base_model) &&
    !contains(keys(litellm_model.this["support/chat/eu-north-1"].additional_litellm_params), "api_key"))
    error_message = litellm_model.this["support/chat/eu-north-1"].additional_litellm_params.onedoorai_model_info
  }
  assert {
    condition     = !contains(keys(litellm_model.this["support/backup/eu-north-1"].additional_litellm_params), "input_cost_per_token")
    error_message = "no price in the catalogue: LiteLLM's own list, none guessed"
  }
  assert {
    condition     = litellm_team.this["support"].team_alias == "support"
    error_message = "the AWS team"
  }
}

run "an_aws_team_is_refused_by_the_google_cloud_edition" {
  command = plan
  variables {
    cloud = "gcp"
  }
  expect_failures = [litellm_model.this] # a vertex-edition plan stops at the first bedrock row
}
