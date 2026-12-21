# One user-assigned managed identity per job, each with only what it needs (as one IAM role per task on AWS). An app
# chooses its identity by AZURE_CLIENT_ID; no app has a key or a password of its own for any Azure service.
#   door       calls the models and the guardrail, reads the platform's secrets and the key store (issuers' keys, the
#              agents' map); the developers' door uses it too
#   admin      LiteLLM's admin service and the migration: the platform's secrets only
#   runner     the config step, the key step, the gate and the scheduled jobs: writes the key store, the state, the records
#   words      the words sidecar: appends to the teams' words containers only
#   dashboard  reads the records and the usage records' reader password
#   keydesk    writes people's keys in the key store
#   watcher    region 2's failover check: may change the door's DNS zone only
#   data       the database's and storage's own key (cmk_keys), when one is given
locals {
  identities = toset(concat(["door", "admin", "runner"], local.capture_on ? ["words"] : [], local.dash_on ? ["dashboard"] : [],
  local.desk_on ? ["keydesk"] : [], local.second_on ? ["watcher"] : [], length(var.cmk_keys) > 0 ? ["data"] : []))
  # the registry: every app and job pulls with its own identity
  pullers = setsubtract(local.identities, ["data"])
  grants = concat(
    [for i in local.pullers : { who = i, role = "AcrPull", at = "registry", scope = data.azurerm_container_registry.this.id }],
    # the platform's secrets: read by reference when a container starts
    [for i in ["door", "admin", "runner", "dashboard", "keydesk"] : { who = i, role = "Key Vault Secrets User", at = "platform-vault", scope = azurerm_key_vault.this["platform"].id } if contains(local.identities, i)],
    # the key store: the runner writes it, the door reads it (the key desk reads its members' secrets only: keydesk.tf)
    [{ who = "runner", role = "Key Vault Secrets Officer", at = "keys-vault", scope = azurerm_key_vault.this["keys"].id }],
    [{ who = "door", role = "Key Vault Secrets User", at = "keys-vault", scope = azurerm_key_vault.this["keys"].id }],
    # the models and the guardrail
    [for r, a in azurerm_cognitive_account.openai : { who = "door", role = "Cognitive Services OpenAI User", at = "openai-${r}", scope = a.id }],
    local.guardrail_on ? [{ who = "door", role = "Cognitive Services User", at = "safety", scope = azurerm_cognitive_account.safety[0].id }] : [],
    # the records: the runner writes (the containers' immutability keeps every blob), the dashboard reads
    [for k, c in azurerm_storage_container.records : { who = "runner", role = "Storage Blob Data Contributor", at = "records-${k}", scope = c.id }],
    [for k, c in azurerm_storage_container.records : { who = "dashboard", role = "Storage Blob Data Reader", at = "records-${k}", scope = c.id } if local.dash_on],
    # the config step's state, in the state account's container (made by scripts/bootstrap.sh)
    [{ who = "runner", role = "Storage Blob Data Contributor", at = "state", scope = "${data.azurerm_storage_account.state.id}/blobServices/default/containers/${var.state_container}" }],
    # the words: each team's own container
    [for t, c in azurerm_storage_container.words : { who = "words", role = "Storage Blob Data Contributor", at = "words-${t}", scope = c.id }],
    # region 2's watcher points door.<domain> at the region whose door answers: that zone only
    local.second_on ? [{ who = "watcher", role = "Contributor", at = "door-zone", scope = azurerm_private_dns_zone.this["door"].id }] : [],
    # the price check reads the Azure OpenAI resources' cost, in their resource group
    var.price_check ? [{ who = "runner", role = "Cost Management Reader", at = "region1", scope = data.azurerm_resource_group.region1.id }] : [],
  )
  cmk_vault_ids = { for r, k in var.cmk_keys : r => "/subscriptions/${var.subscription_id}/resourceGroups/${var.resource_groups.shared}/providers/Microsoft.KeyVault/vaults/${split(".", trimprefix(k, "https://"))[0]}" }
}

resource "azurerm_user_assigned_identity" "this" {
  for_each            = local.identities
  name                = "${var.name}-${each.key}"
  resource_group_name = local.rg1
  location            = var.region
  tags                = local.tags
}

resource "azurerm_role_assignment" "this" {
  for_each             = { for g in local.grants : "${g.who}|${g.role}|${g.at}" => g }
  scope                = each.value.scope
  role_definition_name = each.value.role
  principal_id         = azurerm_user_assigned_identity.this[each.value.who].principal_id
  principal_type       = "ServicePrincipal"
}

# your own keys: the database and the storage accounts use them through the data identity. Granted on their own, before
# the resources that are encrypted with them are made (live test 2026-12-21: the database and the storage accounts were
# refused the key when they were made before the grant, A45)
resource "azurerm_role_assignment" "cmk" {
  for_each             = var.cmk_keys
  scope                = local.cmk_vault_ids[each.key]
  role_definition_name = "Key Vault Crypto Service Encryption User"
  principal_id         = azurerm_user_assigned_identity.this["data"].principal_id
  principal_type       = "ServicePrincipal"
}

resource "time_sleep" "cmk_rights" {
  count           = length(var.cmk_keys) > 0 ? 1 : 0
  create_duration = "60s"
  depends_on      = [azurerm_role_assignment.cmk]
}

# a role takes a minute to reach the services: the apps start after it
resource "time_sleep" "grants" {
  create_duration = "60s"
  depends_on      = [azurerm_role_assignment.this]
}

# ---- made by scripts/bootstrap.sh before the first apply: the registry (images are pushed before the apps exist) and the
# state's storage account ---------------------------------------------------------------------------------------------------
variable "registry" {
  type        = string
  description = "The container registry's name, made by scripts/bootstrap.sh in the shared resource group"
}

variable "state_account" {
  type        = string
  description = "The storage account holding Terraform state (scripts/bootstrap.sh); the runner keeps the config step's state there"
}

variable "state_container" {
  type    = string
  default = "tfstate"
}

data "azurerm_container_registry" "this" {
  name                = var.registry
  resource_group_name = local.rgs
}

data "azurerm_storage_account" "state" {
  name                = var.state_account
  resource_group_name = local.rgs
}

check "registry" {
  assert {
    condition     = data.azurerm_container_registry.this.sku == var.registry_sku
    error_message = "the registry's tier is ${data.azurerm_container_registry.this.sku}, registry_sku says ${var.registry_sku} (scripts/bootstrap.sh makes it)"
  }
}
