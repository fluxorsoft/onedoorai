run "the_example_is_valid" {
  command = plan
  variables {
    dir = "../../settings/example"
  }
  expect_failures = [check.key_maker] # a schema 1 file keeps the 1.0.0 key way, and is warned
  assert {
    condition     = length(output.errors) == 0
    error_message = join("; ", output.errors)
  }
  assert {
    condition     = output.teams["orders"].cloud == "gcp" && output.schema == 1 && output.key_maker == "terraform"
    error_message = "a 1.0.0 file must read as Google Cloud, schema 1"
  }
  assert {
    condition     = output.deployments["support/chat/global"].order == 2 && output.fallbacks["orders-fast"] == "orders-backup"
    error_message = "the failover order or the fallback is wrong"
  }
}

run "people_get_a_handle_and_a_share" {
  command = plan
  variables {
    dir = "./testdata/people"
  }
  assert {
    condition     = output.teams["eng"].members[0].handle == "ann-lee" && output.teams["eng"].members[1].daily_usd == null && length(output.errors) == 0 && output.team_safety["eng"] == "strict" && output.safety["strict"].injection == "LOW_AND_ABOVE" && output.capture["eng"].days == 30 && output.agents_on && output.teams["eng"].agents[0].stopped == false && output.tool_servers["files"].transport == "http" && output.team_provider_tools["eng"] == ["google_search"]
    error_message = jsonencode(output.teams["eng"].members)
  }
}

run "a_tool_name_cannot_take_another_models_name_or_go_unmapped" {
  command = plan
  variables {
    dir = "./testdata/sneaky"
  }
  expect_failures = [output.teams, output.deployments, check.key_maker]
}

run "what_this_version_cannot_serve_is_refused" {
  command = plan
  variables {
    dir = "./testdata/later"
  }
  expect_failures = [output.teams, output.deployments]
}

run "broken_settings_stop_the_plan" {
  command = plan
  variables {
    dir = "./testdata/broken"
  }
  expect_failures = [output.teams, output.deployments, check.key_maker]
}

# ---- governed evaluation (schema 3) -------------------------------------------------------------------------------------

run "a_candidate_is_only_for_eval_keys_and_approval_needs_evidence" {
  command = plan
  variables {
    dir = "./testdata/evals"
  }
  expect_failures = [check.retiring_models] # a retiring model in use: every plan names the team
  assert {
    condition     = length(output.errors) == 0 && output.schema == 3
    error_message = join("; ", output.errors)
  }
  assert {
    condition     = output.candidates == { evals = ["evals-next"] } && output.evals.candidates == ["evals-next"] && output.evals.judge == "evals-judge"
    error_message = "only the eval team's model on the candidate is a candidate"
  }
  assert {
    condition     = output.eval_keys["evals"]["candidate"].models == ["evals-next"] && output.eval_keys["evals"]["judge"].models == ["evals-judge"] && output.eval_keys["evals"]["redteam"].name == "evals_redteam" && output.eval_keys["evals"]["judge"].budget_usd == 10
    error_message = jsonencode(output.eval_keys)
  }
  assert {
    # the same digests as src/onedoorai/evidence.py (tests/test_evidence.py checks these values too)
    condition     = output.evals.models["gemini-3.5-flash"].digest == "sha256:d94a1263686416fca0ab4dd28258fa49d65c8f665b25bc156d82f531047be4fa" && output.evals.team_models["support-chat"].digest == "sha256:d1a12c27c5e4b876f841e537861c806c2a7ba445a657fc588938ba30e85a76f6"
    error_message = jsonencode(output.evals)
  }
  assert {
    condition     = output.evals.models["gemini-3.1-flash-lite"].status == "approved" && output.evals.models["gemini-2.5-flash"].replaced_by == "gemini-3.5-flash"
    error_message = "a model with no status is approved, as in 1.1"
  }
}

run "every_eval_rule_is_checked" {
  command = plan
  variables {
    dir = "./testdata/evals-broken"
  }
  expect_failures = [output.teams, output.deployments]
  assert {
    condition = alltrue([for w in [
      "'base' entry 1: names only string-match scorers",
      "'base' entry 2: needs a task",
      "'base' entry 3: needs thresholds",
      "'base' entry 3: limit is a whole number",
      "model 'odd' has status 'maybe'",
      "model 'odd' replaced_by 'nowhere'",
      "model 'odd' names suite 'missing'",
      "model 'odd' price",
      "model 'bare' says status: approved but names no suites",
      "model 'stale' is approved without passing evidence",
      "orders/faq: its own suite has no passing evidence",
      "orders/fast: model 'cand' is a candidate: only the eval team",
      "evals.judge 'judge' uses 'judged', which is a candidate",
      "orders: eval_keys are for the eval team",
      "eval key 'auditor' is one of",
      "eval key 'redteam' names 'nobody'",
      "eval key 'judge' budget_usd",
      "the judge key may not call candidates",
      "the candidate key may not call the judge",
    ] : anytrue([for e in output.errors : strcontains(e, w)])])
    error_message = join("\n", output.errors)
  }
}

run "schema_3_fields_need_schema_3" {
  command = plan
  variables {
    dir = "./testdata/evals-schema2"
  }
  expect_failures = [output.teams, output.deployments]
  assert {
    condition = alltrue([for w in ["evals needs schema: 3", "model 'good' sets status, which need schema: 3", "orders: eval_keys need schema: 3", "orders/chat: a model's own suite needs schema: 3"] :
    anytrue([for e in output.errors : strcontains(e, w)])])
    error_message = join("\n", output.errors)
  }
}

run "schema_2_settings_have_nothing_new" {
  command = plan
  variables {
    dir = "./testdata/people"
  }
  assert {
    condition     = output.evals == null && output.eval_keys == {} && output.candidates == {} && output.adapters.guardrail == "model-armor" && length(output.errors) == 0
    error_message = "a schema 2 catalogue must read exactly as before"
  }
}

run "a_new_judge_makes_every_summary_stale" {
  command = plan
  variables {
    dir = "./testdata/evals-newjudge"
  }
  expect_failures = [output.teams, output.deployments, check.retiring_models]
  assert {
    condition = alltrue([for w in ["model 'gemini-3.5-flash' is approved without passing evidence", "support/chat: its own suite has no passing evidence"] :
    anytrue([for e in output.errors : strcontains(e, w)])]) && length(output.errors) == 2
    error_message = join("\n", output.errors)
  }
}

run "adapters_are_chosen_by_name" {
  command = plan
  variables {
    dir = "./testdata/adapters"
  }
  assert {
    condition     = length(output.errors) == 0 && output.adapters == { model_provider = "vertex", guardrail = "model-armor", identity = "google", cost_sink = "bigquery", evidence_store = "gcs" }
    error_message = jsonencode([output.errors, output.adapters])
  }
}

run "an_adapter_not_installed_is_refused" {
  command = plan
  variables {
    dir = "./testdata/adapters-broken"
  }
  expect_failures = [output.teams, output.deployments]
  assert {
    condition = alltrue([for w in ["adapters.guardrail 'presidio' is not installed in this release", "adapters.evidence_store 's3' is not installed", "adapters.vector_store is not a kind of adapter"] :
    anytrue([for e in output.errors : strcontains(e, w)])]) && length(output.errors) == 3
    error_message = join("\n", output.errors)
  }
}

run "adapters_need_schema_3" {
  command = plan
  variables {
    dir = "./testdata/adapters-schema2"
  }
  expect_failures = [output.teams, output.deployments]
  assert {
    condition     = anytrue([for e in output.errors : strcontains(e, "adapters needs schema: 3")])
    error_message = join("\n", output.errors)
  }
}
