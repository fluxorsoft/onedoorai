# 1.1.6 (D1): the VM admits OIDC agents (never Google ones); the key step gets them with their own models, and the door
# gets the issuers with a door audience.

run "an_oidc_agent_on_the_vm" {
  command = plan
  variables {
    settings_dir = "./tests/testdata/oidc-agents"
  }
  assert {
    condition     = length(output.problems) == 0
    error_message = join("\n", output.problems)
  }
  assert {
    condition     = jsondecode(output.wanted).orders.agents[0].identity == "oidc|acme|svc-sorter" && jsondecode(output.wanted).orders.agents[0].models == ["orders-local"]
    error_message = output.wanted
  }
  assert {
    condition     = [for e in jsondecode(output.agent_issuers) : e.name] == ["acme"]
    error_message = output.agent_issuers
  }
}

run "no_issuers_no_agents" {
  command = plan
  variables {
    settings_dir = "../../../settings/open-example"
  }
  assert {
    condition     = output.agent_issuers == "[]" && jsondecode(output.wanted).orders.agents == []
    error_message = output.agent_issuers
  }
}

# 1.1.6 (D2): the key desk's files: the issuers with a keydesk audience, and the desk members only (no one else)
run "the_key_desk_files" {
  command = plan
  variables {
    settings_dir = "./tests/testdata/keydesk"
  }
  assert {
    condition     = length(output.problems) == 0
    error_message = join("\n", output.problems)
  }
  assert {
    condition     = [for e in jsondecode(output.keydesk_issuers) : e.name] == ["acme", "people-only"]
    error_message = output.keydesk_issuers
  }
  assert {
    condition     = jsondecode(output.keydesk_members) == { orders = { project = jsondecode(output.keydesk_members).orders.project, members = [{ handle = "dev-one", id = "", identity = { issuer = "people-only", subject = "kc-1" } }] } }
    error_message = output.keydesk_members
  }
  assert {
    condition     = jsondecode(output.wanted).orders.key_desk_days == 7
    error_message = output.wanted
  }
}

run "no_key_desk_no_files" {
  command = plan
  variables {
    settings_dir = "./tests/testdata/oidc-agents"
  }
  assert {
    condition     = output.keydesk_members == "{}"
    error_message = output.keydesk_members
  }
}
