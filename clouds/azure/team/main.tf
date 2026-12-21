# One team on the Azure edition (cloud: azure): the team's key secrets in the platform's key vault (one secret per key,
# named <name>--<place>--<secret> as the azure-key-vault adapter names them: llm-gateway-key, each member's
# llm-key-<handle>, the eval team's llm-eval-key-<role>), and the one identity allowed to read the team's key: the
# team's app (Key Vault Secrets User on that secret only). The runner writes the values (the key step: a new version
# each time); the secrets are made here with a placeholder value so that each can carry its own grant. OneDoorAI makes
# identity and key access only, never the app's network.
terraform {
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 5.16" }
  }
}

variable "team" { type = string }
variable "place" {
  type        = string
  description = "Where the team's keys are kept: the team file's project, or its name (core/settings)"
}
variable "name" { type = string }
variable "vault_id" { type = string }
variable "resource_group" { type = string }
variable "location" { type = string }
variable "members" {
  type = list(object({ id = string, handle = string, daily_usd = optional(number), keydesk = optional(bool, false),
  google_account = optional(bool, true) }))
  default = []
}
variable "eval_roles" {
  type    = list(string)
  default = []
}
variable "app_role" {
  type        = string
  default     = null
  description = "The Entra ID object ID of the identity the team's app already runs as; none: a managed identity is made for it"
}
variable "keydesk_principal" {
  type        = string
  default     = null
  description = "The key desk's identity (object ID): it reads the keys of members with keydesk: true"
}
variable "keydesk_on" {
  type        = bool
  default     = false
  description = "The key desk is on (known at plan time, unlike its identity's object ID, which decides nothing here)"
}
variable "tags" {
  type    = map(string)
  default = {}
}

locals {
  # Key Vault takes letters, digits and dashes: anything else becomes a dash plus 8 hex of its SHA-256 (the adapter's kv_name)
  kv      = { for p in [var.name, var.place] : p => can(regex("^[A-Za-z0-9-]+$", p)) ? p : "${replace(p, "/[^A-Za-z0-9-]/", "-")}-x${substr(sha256(p), 0, 8)}" }
  prefix  = "${local.kv[var.name]}--${local.kv[var.place]}--"
  secrets = concat(["llm-gateway-key"], [for m in var.members : "llm-key-${m.handle}"], [for r in var.eval_roles : "llm-eval-key-${r}"])
  desk    = var.keydesk_on ? [for m in var.members : "llm-key-${m.handle}" if m.keydesk] : []
}

resource "azurerm_key_vault_secret" "key" {
  for_each         = toset(local.secrets)
  name             = "${local.prefix}${can(regex("^[A-Za-z0-9-]+$", each.key)) ? each.key : "${replace(each.key, "/[^A-Za-z0-9-]/", "-")}-x${substr(sha256(each.key), 0, 8)}"}"
  key_vault_id     = var.vault_id
  value_wo         = "unset" # the runner's key step writes the real value as a new version
  value_wo_version = 1
  content_type     = "onedoorai key"
  tags             = merge(var.tags, { onedoorai = "key", "onedoorai-team" = var.team })
  lifecycle {
    # the runner owns the versions after the first: never put the placeholder back
    ignore_changes = [content_type, tags, not_before_date, expiration_date]
  }
}

# the team's app: its own managed identity (or the one it already has), reading the team's key only
resource "azurerm_user_assigned_identity" "app" {
  count               = var.app_role == null ? 1 : 0
  name                = "${var.name}-${var.team}-app"
  resource_group_name = var.resource_group
  location            = var.location
  tags                = var.tags
}

locals {
  app_principal = var.app_role == null ? azurerm_user_assigned_identity.app[0].principal_id : var.app_role
}

resource "azurerm_role_assignment" "app" {
  scope                = azurerm_key_vault_secret.key["llm-gateway-key"].resource_versionless_id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = local.app_principal
}

# the key desk: a member's own key, for the members on the desk only
resource "azurerm_role_assignment" "desk" {
  for_each             = toset(local.desk)
  scope                = azurerm_key_vault_secret.key[each.key].resource_versionless_id
  role_definition_name = "Key Vault Secrets User"
  principal_id         = var.keydesk_principal
  principal_type       = "ServicePrincipal"
}

output "desk_grants" {
  value       = sort(keys(azurerm_role_assignment.desk))
  description = "The member keys the key desk may read"
}

output "app_role" {
  value       = local.app_principal
  description = "The object ID of the identity that reads the team's key"
}

output "app_client_id" {
  value       = try(azurerm_user_assigned_identity.app[0].client_id, null)
  description = "The made identity's client ID (AZURE_CLIENT_ID for the app); null with app_role"
}

output "key_secret" {
  value = azurerm_key_vault_secret.key["llm-gateway-key"].versionless_id
}

output "secrets" {
  value = sort(local.secrets)
}
