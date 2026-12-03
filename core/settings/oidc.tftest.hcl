# 1.1.6 (D1, D3): OIDC agents and the catalogue's identity_issuers.

run "an_oidc_agent_beside_a_google_agent" {
  command = plan
  variables {
    dir = "./testdata/oidc"
  }
  assert {
    condition     = length(output.errors) == 0
    error_message = join("; ", output.errors)
  }
  assert {
    condition     = output.teams.eng.agents[1].identity == "oidc|acme|6a1f0c2e-1111-4d2b-9c0a-000000000001" && output.teams.eng.agents[1].models == ["code"] && output.teams.eng.agents[1].oidc.issuer == "acme"
    error_message = "the OIDC agent's map key, models and issuer"
  }
  assert {
    condition     = output.teams.eng.agents[0].identity == "triage@eng-project.iam.gserviceaccount.com" && !can(output.teams.eng.agents[0].models) && !can(output.teams.eng.agents[0].oidc)
    error_message = "a Google agent stays as in 1.1.5: no models, no oidc"
  }
}

run "broken_oidc_settings_stop_the_plan" {
  command = plan
  variables {
    dir = "./testdata/oidc-broken"
  }
  expect_failures = [output.teams, output.deployments]
  assert {
    condition = alltrue([for want in [
      "OIDC agent 'no-models' needs models",
      "identity 'oidc|acme|s-2' is used by more than one agent",
      "agent 'stranger' names issuer 'nobody'",
      "agent 'off-list' lists model 'nope', which is not one of the team's models",
      "agent 'no-subject' needs a subject",
      "identity issuer 'acme' is named twice",
      "identity_issuers entry 3 needs a name without '|'",
      "door_audience and keydesk_audience must differ",
      "algorithm 'HS256' is refused",
      "eng: groups are not team settings",
      "eng: a member has groups",
    ] : anytrue([for e in output.errors : strcontains(e, want)])])
    error_message = join("; ", output.errors)
  }
}
