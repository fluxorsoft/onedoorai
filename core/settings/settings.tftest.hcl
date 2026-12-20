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
    condition     = output.teams["orders"].cloud == "gcp" && output.schema == 1 && output.key_maker == "terraform" && output.keys_follow_team == false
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
    condition     = output.teams["eng"].members[0].handle == "ann-lee" && output.teams["eng"].members[1].daily_usd == null && length(output.errors) == 0 && output.team_safety["eng"] == "strict" && output.safety["strict"].injection == "LOW_AND_ABOVE" && output.capture["eng"].days == 30 && output.agents_on && output.teams["eng"].agents[0].stopped == false && output.tool_servers["files"].transport == "http" && output.team_provider_tools["eng"] == ["google_search"] && output.keys_follow_team == true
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
  assert {
    condition     = anytrue([for e in output.errors : strcontains(e, "catalogue: keys_follow_team is true or false")])
    error_message = join("; ", output.errors)
  }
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
    condition     = output.eval_keys["evals"]["candidate"].models == ["evals-next"] && output.eval_keys["evals"]["judge"].models == ["evals-judge"] && output.eval_keys["evals"]["redteam"].name == "evals_redteam" && output.eval_keys["evals"]["judge"].budget_usd == 10 && output.eval_keys["evals"]["retest"].models == ["evals-fast"] && output.eval_keys["evals"]["redteam"].models == ["evals-next"]
    error_message = jsonencode(output.eval_keys)
  }
  assert {
    # the same digests as src/onedoorai/evidence.py (tests/test_evidence.py checks these values too)
    condition     = output.evals.models["gemini-3.5-flash"].digest == "sha256:d75bada8238a6dd20381d9e23196df135243a40c5eba1f76d78225694cad272c" && output.evals.team_models["support-chat"].digest == "sha256:731a40a06f5837ec155197bf1acbab0df442b83399c7254478672e191582fc90"
    error_message = jsonencode(output.evals)
  }
  assert {
    condition     = output.evals.models["gemini-3.1-flash-lite"].status == "approved" && output.evals.models["gemini-2.5-flash"].replaced_by == "gemini-3.5-flash"
    error_message = "a model with no status is approved, as in 1.1"
  }
  assert {
    condition = (output.evals.models["gemini-3.5-flash"].state == "approved" && output.evals.team_models["support-chat"].state == "approved"
      && output.evals.models["gemini-3.8-flash"].state == "pending" && output.evals.models["gemini-3.1-flash-lite"].state == "approved"
    && output.evals.models["gemini-3.5-flash"].provider_model == "vertex/gemini-3.5-flash" && output.evals.models["gemini-3.5-flash"].deadline == null)
    error_message = jsonencode(output.evals.models)
  }
}

run "every_eval_rule_is_checked" {
  command = plan
  variables {
    dir = "./testdata/evals-broken"
  }
  expect_failures = [output.teams, output.deployments, check.untested_team_suites]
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
      "model 'never' is approved without passing evidence",
      "model 'stale' is stale (its evidence is not for its evaluation configuration as it is now) and has no deadline",
      "the candidate key calls candidates only: 'onstale' is on 'stale', which is not a candidate",
      "the retest key calls approved models only, not \"*candidates\"",
      "orders: the retest key calls approved models only: 'fast' is on 'cand', which is candidate",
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
  assert {
    # founder, 1 December 2026: an untested team suite on an alias that keeps its model only warns
    condition     = !anytrue([for e in output.errors : strcontains(e, "orders/faq")])
    error_message = join("\n", output.errors)
  }
}

# a team model's own suite (founder, 1 December 2026): untested on an alias that keeps its model, it warns and serves; an
# alias that moves to another model needs a pass first; a failed suite is rejected and serves for its grace period
run "an_untested_team_suite_warns_and_deploys" {
  command = plan
  variables {
    dir = "./testdata/evals-teamuntested"
  }
  expect_failures = [check.retiring_models, check.untested_team_suites]
  assert {
    condition     = length(output.errors) == 0 && output.evals.team_models["support-chat"].state == "pending" && contains(keys(output.deployments), "support/chat/eu") && output.withdrawn == {}
    error_message = jsonencode([output.errors, output.evals.team_models, keys(output.deployments)])
  }
}

run "an_alias_moved_to_another_model_needs_a_pass_first" {
  command = plan
  variables {
    dir      = "./testdata/evals-teammove"
    base_dir = "./testdata/evals"
  }
  expect_failures = [output.teams, output.deployments, check.retiring_models, check.untested_team_suites]
  assert {
    condition     = length(output.errors) == 1 && strcontains(output.errors[0], "support/chat: moves from model 'gemini-3.5-flash' to 'gemini-3.6-flash': its own suite needs a passed summary")
    error_message = join("\n", output.errors)
  }
}

run "an_alias_moved_without_base_dir_only_warns" {
  command = plan
  variables {
    dir = "./testdata/evals-teammove" # the deploy's own plan has no base: plan.yml, with the base, checks a move
  }
  expect_failures = [check.retiring_models, check.untested_team_suites]
  assert {
    condition     = length(output.errors) == 0
    error_message = join("\n", output.errors)
  }
}

run "a_failed_team_suite_is_rejected_and_serves_for_its_grace_period" {
  command = plan
  variables {
    dir = "./testdata/evals-teamfailed" # it never passed: the alias served before its suite was tested
  }
  expect_failures = [check.retiring_models, check.rejected_models]
  assert {
    condition = (length(output.errors) == 0 && output.evals.team_models["support-chat"].state == "rejected"
      && output.evals.team_models["support-chat"].deadline == "2099-01-15" && output.evals.team_models["support-chat"].served
    && contains(keys(output.deployments), "support/chat/eu"))
    error_message = jsonencode([output.errors, output.evals.team_models])
  }
}

run "schema_3_fields_need_schema_3" {
  command = plan
  variables {
    dir = "./testdata/evals-schema2"
  }
  expect_failures = [output.teams, output.deployments, check.untested_team_suites]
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
    condition     = output.evals == null && output.eval_keys == {} && output.candidates == {} && output.withdrawn == {} && output.adapters.guardrail == "model-armor" && length(output.errors) == 0
    error_message = "a schema 2 catalogue must read exactly as before"
  }
}

# stale evidence (founder, 2026-11-30): a change to the judge, a model's suites or its provider model makes the approved
# models stale; they keep serving until the deadline, the plan warns, and every other model deploys as before
run "a_new_judge_makes_every_approved_model_stale_and_they_keep_serving" {
  command = plan
  variables {
    dir = "./testdata/evals-newjudge"
  }
  expect_failures = [check.retiring_models, check.stale_models] # warnings, not errors
  assert {
    condition     = length(output.errors) == 0
    error_message = join("\n", output.errors)
  }
  assert {
    condition = (output.evals.models["gemini-3.5-flash"].state == "stale" && output.evals.team_models["support-chat"].state == "stale"
      && output.evals.models["gemini-3.5-flash"].deadline == "2099-01-15" && output.evals.models["gemini-3.5-flash"].served
    && contains(keys(output.deployments), "support/chat/eu"))
    error_message = jsonencode(output.evals)
  }
}

run "past_the_deadline_only_the_stale_models_stop_being_served" {
  command = plan
  variables {
    dir = "./testdata/evals-pastdeadline"
  }
  expect_failures = [check.retiring_models, check.stale_models]
  assert {
    condition     = length(output.errors) == 0
    error_message = join("\n", output.errors)
  }
  assert {
    # support/chat (its suite is stale) leaves; support/old (another model) and the eval team still deploy
    condition = (!output.evals.models["gemini-3.5-flash"].served && !output.evals.team_models["support-chat"].served
      && !contains(keys(output.deployments), "support/chat/eu") && contains(keys(output.deployments), "support/old/eu")
    && contains(keys(output.deployments), "evals/next/eu") && contains(keys(output.deployments), "evals/judge/eu"))
    error_message = jsonencode(keys(output.deployments))
  }
  assert {
    # founder, 2026-11-30: they also leave the keys' model lists (the key step reads withdrawn), so a caller is refused by
    # its key; the retest key, left with no model, is deleted by the key step (never an empty list)
    condition     = output.withdrawn == { evals = ["evals-fast"], support = ["support-chat"] } && output.eval_keys["evals"]["retest"].models == [] && output.eval_keys["evals"]["judge"].models == ["evals-judge"]
    error_message = jsonencode([output.withdrawn, output.eval_keys])
  }
}

# founder, 2026-11-30: a pull request that changes a model's suites, the judge or a model's provider model sets (or moves)
# evals.changed; the plan compares with the pull request's base and refuses it otherwise
run "a_change_that_makes_evidence_stale_must_move_evals_changed" {
  command = plan
  variables {
    dir      = "./testdata/evals-suitechange"
    base_dir = "./testdata/evals-newjudge"
  }
  expect_failures = [output.teams, output.deployments, check.retiring_models, check.stale_models]
  assert {
    condition = (length(output.errors) == 2
      && anytrue([for e in output.errors : strcontains(e, "catalogue: model 'gemini-3.5-flash': this change alters its suites, so its evidence is stale: set evals.changed to today's date")])
    && anytrue([for e in output.errors : strcontains(e, "support/chat: this change alters its own suite")]))
    error_message = join("\n", output.errors)
  }
}

# 1.1.4: a change to a task or sample file alone also makes evidence stale (the suite digest covers them), so it needs
# evals.changed too
run "a_task_file_change_must_move_evals_changed" {
  command = plan
  variables {
    dir      = "./testdata/evals-taskfile"
    base_dir = "./testdata/evals-taskfile-base"
  }
  expect_failures = [output.teams, output.deployments, check.retiring_models, check.stale_models]
  assert {
    condition = (length(output.errors) == 2
      && anytrue([for e in output.errors : strcontains(e, "catalogue: model 'gemini-3.5-flash': this change alters its task or sample files, so its evidence is stale: set evals.changed")])
    && anytrue([for e in output.errors : strcontains(e, "support/chat: this change alters its own suite's task or sample files")]))
    error_message = join("; ", output.errors)
  }
}

run "the_same_task_files_need_nothing" {
  command = plan
  variables {
    dir      = "./testdata/evals-taskfile-base"
    base_dir = "./testdata/evals-taskfile-base"
  }
  expect_failures = [check.retiring_models, check.stale_models]
  assert {
    condition     = length(output.errors) == 0
    error_message = join("; ", output.errors)
  }
}

run "a_new_judge_with_evals_changed_set_in_the_same_change_plans" {
  command = plan
  variables {
    dir      = "./testdata/evals-newjudge"
    base_dir = "./testdata/evals"
  }
  expect_failures = [check.retiring_models, check.stale_models]
  assert {
    condition     = length(output.errors) == 0
    error_message = join("\n", output.errors)
  }
}

run "without_base_dir_the_date_rule_is_not_applied" {
  command = plan
  variables {
    dir = "./testdata/evals-suitechange" # the stale safety net still needs a deadline, which evals.changed gives
  }
  expect_failures = [check.retiring_models, check.stale_models]
  assert {
    condition     = length(output.errors) == 0
    error_message = join("\n", output.errors)
  }
}

# founder, 2026-11-30: a failed re-test gets its own grace period from the failed summary's timestamp, with a loud warning
run "a_failed_retest_serves_for_its_own_grace_period" {
  command = plan
  variables {
    dir = "./testdata/evals-rejected" # no evals.changed: a rejection needs none
  }
  expect_failures = [check.retiring_models, check.rejected_models]
  assert {
    condition     = length(output.errors) == 0
    error_message = join("\n", output.errors)
  }
  assert {
    condition = (output.evals.models["gemini-3.5-flash"].state == "rejected" && output.evals.models["gemini-3.5-flash"].deadline == "2099-01-15"
      && output.evals.models["gemini-3.5-flash"].served && output.evals.team_models["support-chat"].state == "rejected"
      && output.evals.team_models["support-chat"].deadline == "2000-01-15" && !output.evals.team_models["support-chat"].served
    && !contains(keys(output.deployments), "support/chat/eu") && contains(keys(output.deployments), "evals/fast/eu") && output.withdrawn == { support = ["support-chat"] })
    error_message = jsonencode([output.evals, keys(output.deployments)])
  }
}

run "no_team_adopts_a_stale_model" {
  command = plan
  variables {
    dir      = "./testdata/evals-adopt"
    base_dir = "./testdata/evals-newjudge"
  }
  expect_failures = [output.teams, output.deployments, check.retiring_models, check.stale_models]
  assert {
    condition     = length(output.errors) == 1 && strcontains(output.errors[0], "orders/fast: model 'gemini-3.5-flash' is stale: no team may start using it")
    error_message = join("\n", output.errors)
  }
}

run "adapters_are_chosen_by_name" {
  command = plan
  variables {
    dir = "./testdata/adapters"
  }
  assert {
    condition     = length(output.errors) == 0 && output.adapters == { model_provider = "vertex", guardrail = "model-armor", identity = "google", cost_sink = "bigquery", evidence_store = "gcs", key_store = "secret-manager" }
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
    condition = alltrue([for w in ["adapters.guardrail 'content-safety' is not installed in this release", "adapters.evidence_store 'tape-library' is not installed", "adapters.vector_store is not a kind of adapter"] :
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

run "teams_on_the_vm_need_no_google_project" {
  command = plan
  variables {
    dir = "../../settings/open-example"
  }
  assert {
    condition = (length(output.errors) == 0 && output.teams["orders"].cloud == "vm" && output.teams["orders"].project == "orders"
      && output.deployments["support/chat/global"].provider == "gemini" && output.deployments["orders/local/local"].provider == "ollama"
    && output.adapters.key_store == "files" && output.adapters.evidence_store == "s3")
    error_message = jsonencode([output.errors, output.deployments])
  }
}

run "a_google_team_still_needs_its_project_and_service_account" {
  command = plan
  variables {
    dir = "./testdata/vm-and-gcp"
  }
  expect_failures = [output.teams, output.deployments]
  assert {
    condition = (anytrue([for e in output.errors : strcontains(e, "onprem: missing app_service_account, project")])
      # 1.1.7 (F3): a team that names no cloud and lacks only these two is told about cloud: vm
      && anytrue([for e in output.errors : strcontains(e, "onprem: missing app_service_account, project (a team on the open edition's machine says cloud: vm")])
    && !anytrue([for e in output.errors : strcontains(e, "onvm:")]))
    error_message = join("\n", output.errors)
  }
}

# The AWS edition: a team with cloud: aws needs no Google project or service account (its project is its own name, the
# place of its keys), and its Bedrock models make rows with the bedrock provider
run "an_aws_team_with_bedrock_models" {
  command = plan
  variables {
    dir = "./testdata/aws"
  }
  assert {
    condition = (length(output.errors) == 0 && output.teams["support"].cloud == "aws" && output.teams["support"].project == "support"
      && output.deployments["support/chat/eu-north-1"].provider == "bedrock" && output.deployments["support/chat/eu-north-1"].order == 1
    && output.adapters.key_store == "aws-secrets-manager" && output.adapters.model_provider == "bedrock")
    error_message = jsonencode([output.errors, output.deployments])
  }
}

run "a_bedrock_model_is_for_aws_teams_only" {
  command = plan
  variables {
    dir = "./testdata/aws-broken"
  }
  expect_failures = [output.teams, output.deployments]
  assert {
    condition     = anytrue([for e in output.errors : strcontains(e, "ongcp/chat: model 'eu.amazon.nova-micro-v1:0' is a Bedrock model, served only to a team with cloud: aws")])
    error_message = join("\n", output.errors)
  }
}

run "an_aws_team_keeps_its_words_for_iam_readers" {
  command = plan
  variables {
    dir = "./testdata/aws-capture"
  }
  assert {
    condition     = length(output.errors) == 0 && output.capture["support"].days == 30 && output.capture["support"].readers == ["arn:aws:iam::123456789012:role/support-leads"]
    error_message = jsonencode([output.errors, output.capture])
  }
}

run "on_aws_a_capture_reader_is_an_iam_arn" {
  command = plan
  variables {
    dir = "./testdata/aws-capture-broken"
  }
  expect_failures = [output.teams, output.deployments]
  assert {
    condition     = anytrue([for e in output.errors : strcontains(e, "support: on AWS a capture reader is an IAM role or user ARN")]) && !anytrue([for e in output.errors : strcontains(e, "user:, group: or serviceAccount:")])
    error_message = join("\n", output.errors)
  }
}

# The Azure edition (1.1.9): a team with cloud: azure needs no Google project or service account either, and its Azure
# OpenAI models make rows with the azure-openai provider, one per region in failover order
run "an_azure_team_with_azure_openai_models" {
  command = plan
  variables {
    dir = "./testdata/azure"
  }
  assert {
    condition = (length(output.errors) == 0 && output.teams["support"].cloud == "azure" && output.teams["support"].project == "support"
      && output.deployments["support/chat/swedencentral"].provider == "azure-openai" && output.deployments["support/chat/swedencentral"].order == 1
      && output.deployments["support/chat/northeurope"].order == 2
      && output.adapters.key_store == "azure-key-vault" && output.adapters.model_provider == "azure-openai" && output.adapters.evidence_store == "azure-blob"
      && output.azure_openai_models["gpt-4o-mini"].deployment == "gpt-4o-mini" && output.azure_openai_models["gpt-4o-mini"].api_version == "2024-10-21"
      && output.azure_openai_models["gpt-4o-mini"].input == 1.5e-07
    && output.azure_openai_models["gpt-4.1-nano"].deployment == "nano" && output.azure_openai_models["gpt-4.1-nano"].input == null)
    error_message = jsonencode([output.errors, output.deployments, output.azure_openai_models])
  }
}

run "an_azure_openai_model_is_for_azure_teams_only" {
  command = plan
  variables {
    dir = "./testdata/azure-broken"
  }
  expect_failures = [output.teams, output.deployments]
  assert {
    condition     = anytrue([for e in output.errors : strcontains(e, "ongcp/chat: model 'gpt-4o-mini' is an Azure OpenAI model, served only to a team with cloud: azure")])
    error_message = join("\n", output.errors)
  }
}

run "an_azure_team_keeps_its_words_for_entra_readers" {
  command = plan
  variables {
    dir = "./testdata/azure-capture"
  }
  assert {
    condition     = length(output.errors) == 0 && output.capture["support"].days == 30 && output.capture["support"].readers == ["11111111-2222-3333-4444-555555555555"]
    error_message = jsonencode([output.errors, output.capture])
  }
}

run "on_azure_a_capture_reader_is_an_entra_object_id" {
  command = plan
  variables {
    dir = "./testdata/azure-capture-broken"
  }
  expect_failures = [output.teams, output.deployments]
  assert {
    condition     = anytrue([for e in output.errors : strcontains(e, "support: on Azure a capture reader is an Entra ID object ID")]) && !anytrue([for e in output.errors : strcontains(e, "user:, group: or serviceAccount:")])
    error_message = join("\n", output.errors)
  }
}
