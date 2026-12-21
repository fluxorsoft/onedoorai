# clouds/vm's files from the settings, with no provider (runs anywhere: terraform -chdir=clouds/vm/files test)
run "the_open_example_becomes_the_doors_config_and_the_runners_lists" {
  command = plan
  variables {
    settings_dir = "../../../settings/open-example"
  }
  assert {
    condition     = length(output.problems) == 0
    error_message = join("; ", output.problems)
  }
  assert {
    condition     = output.rows == jsondecode(file("${path.module}/tests/rows.json"))
    error_message = jsonencode(output.rows)
  }
  assert {
    condition = (yamldecode(output.litellm_config).guardrails[0].litellm_params.guardrail == "doorguard.DoorGuardrail"
      && yamldecode(output.litellm_config).general_settings.store_model_in_db == false
      && yamldecode(output.litellm_config).router_settings.fallbacks == [{ "support-chat" = ["support-local"] }]
      && !strcontains(output.litellm_config, "redis")
    && startswith(output.litellm_config, "# Written by clouds/vm"))
    error_message = output.litellm_config
  }
  assert {
    condition = (jsondecode(output.teams).support.models == ["support-chat", "support-local"]
      && jsondecode(output.teams).orders.max_budget == 10 && jsondecode(output.teams).orders.rpm_limit == 60
    && jsondecode(output.teams).orders.budget_duration == "monthly")
    error_message = output.teams
  }
  assert {
    condition = (jsondecode(output.wanted).orders.project == "orders" && jsondecode(output.wanted).orders.keys == [1]
    && jsondecode(output.wanted).support.models == ["support-chat", "support-local"] && jsondecode(output.wanted).orders.agents == [])
    error_message = output.wanted
  }
}

run "settings_the_vm_cannot_serve_are_refused_with_every_reason" {
  command = plan
  variables {
    settings_dir = "./tests/testdata/not-for-vm"
  }
  expect_failures = [output.rows, output.litellm_config, output.teams, output.wanted]
  assert {
    condition = alltrue([for w in ["orders: cloud 'gcp'", "provider 'vertex'", "has a Google identity; on the VM agents sign in by OIDC",
      "adapters.guardrail is 'model-armor'", "adapters.evidence_store is 'gcs'", "adapters.key_store is 'secret-manager'",
    "adapters.cost_sink is 'bigquery'"] : anytrue([for p in output.problems : strcontains(p, w)])]) && length(output.problems) == 7
    error_message = join("\n", output.problems)
  }
}

# 1.1.9: a team that keeps its words: the door gets the capture callback and the list of teams, the runner and
# open/words-access.sh each team's days and readers; without capture the door has no capture callback
run "a_team_that_keeps_its_words" {
  command = plan
  variables {
    settings_dir = "tests/testdata/capture"
  }
  assert {
    condition     = length(output.problems) == 0
    error_message = join("; ", output.problems)
  }
  assert {
    condition     = yamldecode(output.litellm_config).litellm_settings.callbacks == ["usage.usage", "capture.capture"]
    error_message = output.litellm_config
  }
  assert {
    condition     = jsondecode(output.capture_teams) == ["support"]
    error_message = output.capture_teams
  }
  assert {
    condition = (jsondecode(output.words).teams == { support = { days = 30 } }
    && jsondecode(output.words).readers == { "user:lead@example.com" = ["support"], "group:support-leads@example.com" = ["support"] })
    error_message = output.words
  }
}

run "no_capture_no_capture_callback" {
  command = plan
  variables {
    settings_dir = "../../../settings/open-example"
  }
  assert {
    condition = (yamldecode(output.litellm_config).litellm_settings.callbacks == ["usage.usage"]
    && jsondecode(output.capture_teams) == [] && jsondecode(output.words).teams == {})
    error_message = output.words
  }
}
