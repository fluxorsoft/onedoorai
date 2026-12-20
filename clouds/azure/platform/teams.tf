# For each team on Azure (cloud: azure): its key secrets in the keys vault and its app's identity (../team).
# (The settings module itself is read in main.tf.)
locals {
  azure_teams = { for t, v in module.settings.teams : t => v if v.cloud == "azure" }
}

module "team" {
  source   = "../team"
  for_each = local.azure_teams

  team              = each.key
  place             = each.value.project
  name              = var.name
  vault_id          = azurerm_key_vault.this["keys"].id
  resource_group    = local.rg1
  location          = var.region
  members           = each.value.members
  eval_roles        = sort(keys(try(module.settings.eval_keys[each.key], {})))
  app_role          = try(each.value.app_role, null)
  keydesk_principal = local.desk_on ? local.ids["keydesk"].principal_id : null
  keydesk_on        = local.desk_on
  tags              = local.tags
  depends_on        = [time_sleep.vault_rights]
}

# a team on another cloud in this settings folder is not served here: the plan says so before anything is made
check "teams_are_on_azure" {
  assert {
    condition     = length(local.azure_teams) == length(module.settings.teams)
    error_message = "teams not on Azure are ignored by this platform: ${join(", ", [for t, v in module.settings.teams : "${t} (cloud: ${v.cloud})" if v.cloud != "azure"])}"
  }
}

# 1.1.9: settings with evals need the eval gate's evidence store (eval_gate): without it the gate has nowhere to write
# (found in the Azure live test, 2026-12-20). A warning, so an apply already running keeps working.
check "evals_need_the_gate" {
  assert {
    condition     = module.settings.evals == null || var.eval_gate
    error_message = "the settings have evals (catalogue evals:) but eval_gate is off: the gate cannot keep its evidence. Set eval_gate = true."
  }
}
