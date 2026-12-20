# The models (Azure OpenAI: one resource per model region, with the deployments in `models`) and, when the door's
# guardrails name azure-content-safety, one Azure AI Services resource for Content Safety (Prompt Shields, moderation)
# and Language (personal data). Each has its own subdomain (needed for Entra ID sign-in), local (key) sign-in off, and no
# public network access: the door reaches them through private endpoints with its managed identity only.

resource "azurerm_cognitive_account" "openai" {
  for_each                      = toset(local.openai_regions)
  name                          = "${var.name}-openai-${each.key}-${local.sfx}"
  resource_group_name           = local.rg1
  location                      = each.key
  kind                          = "OpenAI"
  sku_name                      = "S0"
  custom_subdomain_name         = "${var.name}-openai-${each.key}-${local.sfx}"
  local_auth_enabled            = false
  public_network_access_enabled = false
  tags                          = local.tags
  network_acls {
    default_action = "Deny"
    bypass         = "None"
  }
}

resource "azurerm_cognitive_deployment" "this" {
  for_each             = { for p in setproduct(local.openai_regions, keys(var.models)) : "${p[0]}/${p[1]}" => { region = p[0], name = p[1] } }
  name                 = each.value.name
  cognitive_account_id = azurerm_cognitive_account.openai[each.value.region].id
  model {
    format  = "OpenAI"
    name    = var.models[each.value.name].model
    version = var.models[each.value.name].version
  }
  sku {
    name     = var.models[each.value.name].sku
    capacity = var.models[each.value.name].tpm_k
  }
  version_upgrade_option = "NoAutoUpgrade" # a new model version is a new candidate, through the eval gate
}

resource "azurerm_cognitive_account" "safety" {
  count                         = local.guardrail_on ? 1 : 0
  name                          = "${var.name}-safety-${local.sfx}"
  resource_group_name           = local.rg1
  location                      = var.region
  kind                          = "AIServices" # Content Safety and Language at one address
  sku_name                      = "S0"
  custom_subdomain_name         = "${var.name}-safety-${local.sfx}"
  local_auth_enabled            = false
  public_network_access_enabled = false
  tags                          = local.tags
  network_acls {
    default_action = "Deny"
    bypass         = "None"
  }
}

locals {
  # what the config step and the door are told: the resource serving each region
  openai_endpoints = { for r, a in azurerm_cognitive_account.openai : r => "https://${a.custom_subdomain_name}.openai.azure.com" }
  safety_endpoint  = local.guardrail_on ? "https://${azurerm_cognitive_account.safety[0].custom_subdomain_name}.cognitiveservices.azure.com" : ""
  # the catalogue's azure-openai models the settings serve, and where: each must be a deployment here
  served = distinct([for d in module.settings.deployments : { model = d.model, location = d.location } if d.provider == "azure-openai"])
  # the safety rule sets teams use, read by the adapter as the catalogue writes them (azure-content-safety)
  eval_team = try(module.settings.evals.team, null)
  judge_key = local.guardrail_on && local.eval_team != null ? try(module.settings.eval_keys[local.eval_team]["judge"].name, null) : null
  team_rules = merge(
    { for t, n in module.settings.team_safety : t => module.settings.safety[n] },
    # the eval team's judge key: no Prompt Shields (Inspect's grading text is the gate's own words, sent as the user's
    # message), every other check as the eval team's rules; as the judge's own guardrail on AWS
    local.judge_key == null ? {} : { (local.judge_key) = merge(
      try(module.settings.safety[module.settings.team_safety[local.eval_team]], { harmful = "MEDIUM_AND_ABOVE", sensitive_data = true }),
    { injection = "NONE" }) },
  )
}

check "models_are_deployed" {
  assert {
    condition = alltrue([for s in local.served : contains(local.openai_regions, s.location) && contains(keys(var.models),
    try(module.settings.azure_openai_models[s.model].deployment, s.model))])
    error_message = "Every azure-openai model the settings serve needs a deployment of its name in `models` and its location in `openai_regions`: ${jsonencode(local.served)}"
  }
}
