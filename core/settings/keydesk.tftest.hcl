# 1.1.6 (D2): members on the key desk, their identities, and the key desk's expiry.

run "members_on_the_key_desk" {
  command = plan
  variables {
    dir = "./testdata/keydesk"
  }
  assert {
    condition     = length(output.errors) == 0
    error_message = join("; ", output.errors)
  }
  assert {
    condition     = output.key_desk == { key_days = 7 }
    error_message = jsonencode(output.key_desk)
  }
  assert {
    condition     = [for m in output.teams.eng.members : m.handle] == ["ann-lee", "developer-one", "dev-two"] && output.teams.eng.members[1].identity == { issuer = "entra", subject = "11111111-2222-3333-4444-555555555555" } && output.teams.eng.members[1].id == "developer@example.com" && output.teams.eng.members[2].id == "" && alltrue([for m in output.teams.eng.members : m.keydesk])
    error_message = jsonencode(output.teams.eng.members)
  }
}

run "no_key_desk_no_change" {
  command = plan
  variables {
    dir = "./testdata/people"
  }
  assert {
    condition     = output.key_desk == null && !can(output.teams.eng.members[0].keydesk) && !can(output.teams.eng.members[0].identity)
    error_message = jsonencode(output.teams.eng.members)
  }
}

run "broken_key_desk_settings_stop_the_plan" {
  command = plan
  variables {
    dir = "./testdata/keydesk-broken"
  }
  expect_failures = [output.teams, output.deployments]
  assert {
    condition = alltrue([for want in [
      "member name 'Bad_Name' is 2 to 30",
      "identity 'oidc|acme|same' is on two members",
      "member 'lost' names issuer 'nobody'",
      "member 'doorside' signs in with issuer 'door-only', which has no keydesk_audience",
      "member 'nobody-known' is on the key desk and needs an identity or an email",
      "identity 'oidc|acme|svc-bot' is both a member and an agent",
      "key_desk.key_days is a whole number of days, 1 to 30",
      "identity issuer 'multi': single_tenant is refused on a multi-tenant issuer",
    ] : anytrue([for e in output.errors : strcontains(e, want)])])
    error_message = join("; ", output.errors)
  }
}
