# The database (PostgreSQL Flexible Server: LiteLLM's keys, teams and spend, and the usage records' own database), Redis
# (Azure Managed Redis: shared limits and cooldowns across the door's replicas), Key Vault (the platform's secrets and
# every team's keys) and the private endpoints they are reached by.
# Passwords are made fresh in each run and written only where they are used (write-only arguments): never in state or
# plans. Redis's access key is the exception (Azure makes it and Terraform reads it back): it is in the state, as on AWS
# and Google Cloud; the state's storage account is private and versioned.

ephemeral "random_password" "db" {
  length  = 32
  special = false
}

ephemeral "random_password" "master" {
  length  = 40
  special = false
}

ephemeral "random_password" "salt" {
  length  = 40
  special = false
}

ephemeral "random_password" "usage_writer" {
  length  = 32
  special = false
}

ephemeral "random_password" "usage_reader" {
  length  = 32
  special = false
}

locals {
  # with a second region every app reaches the database as db.<domain> (second.tf): db_failover.sh points it at the copy
  db_host = "db.${var.domain}" # the name record in second.tf, made with one region or two (A46)
  # a General Purpose size is needed for the standby and for a copy in region 2
  db_gp = startswith(var.db_sku, "GP_") || startswith(var.db_sku, "MO_")
}

resource "azurerm_postgresql_flexible_server" "this" {
  name                              = "${var.name}-db-${local.sfx}"
  resource_group_name               = local.rg1
  location                          = var.region
  version                           = "16"
  sku_name                          = var.db_sku
  storage_mb                        = 32768
  storage_tier                      = "P4"
  backup_retention_days             = 7
  geo_redundant_backup_enabled      = false
  delegated_subnet_id               = azurerm_subnet.db.id
  private_dns_zone_id               = azurerm_private_dns_zone.this["postgres"].id
  public_network_access_enabled     = false
  administrator_login               = "litellm"
  administrator_password_wo         = ephemeral.random_password.db.result
  administrator_password_wo_version = var.db_password_round
  zone                              = null # Azure picks a zone with room (a pinned zone was refused for capacity, live 1)
  tags                              = local.tags
  dynamic "high_availability" {
    for_each = var.db_high_availability ? [1] : []
    content {
      mode = "ZoneRedundant" # the standby in another zone, chosen by Azure
    }
  }
  dynamic "identity" {
    for_each = local.cmk == null ? [] : [1]
    content {
      type         = "UserAssigned"
      identity_ids = [azurerm_user_assigned_identity.this["data"].id]
    }
  }
  dynamic "customer_managed_key" {
    for_each = local.cmk == null ? [] : [1]
    content {
      key_vault_key_id                  = local.cmk
      primary_user_assigned_identity_id = azurerm_user_assigned_identity.this["data"].id
    }
  }
  lifecycle {
    precondition {
      condition     = !var.db_high_availability || local.db_gp
      error_message = "db_high_availability needs a General Purpose db_sku (for example GP_Standard_D2ds_v5)"
    }
    precondition {
      condition     = !(local.second_on && try(var.second_region.db_replica, false)) || local.db_gp
      error_message = "second_region.db_replica needs a General Purpose db_sku (for example GP_Standard_D2ds_v5)"
    }
    ignore_changes = [zone, high_availability[0].standby_availability_zone] # Azure may swap them after a failover
  }
  depends_on = [azurerm_private_dns_zone_virtual_network_link.this, time_sleep.cmk_rights]
}

resource "azurerm_postgresql_flexible_server_database" "this" {
  for_each  = toset(["litellm", "usage"])
  name      = each.key
  server_id = azurerm_postgresql_flexible_server.this.id
  charset   = "UTF8"
  collation = "en_US.utf8"
}

resource "azurerm_managed_redis" "this" {
  name                      = "${var.name}-redis-${local.sfx}"
  resource_group_name       = local.rg1
  location                  = var.region
  sku_name                  = var.redis_sku
  high_availability_enabled = false
  public_network_access     = "Disabled"
  tags                      = local.tags
  default_database {
    clustering_policy                  = "EnterpriseCluster" # one address, as a client that does not speak cluster expects
    access_keys_authentication_enabled = true                # LiteLLM signs in with a password
    eviction_policy                    = "VolatileLRU"
  }
}

# ---- Key Vault: two vaults, as Azure's roles have no "deny": the platform's own secrets (written by the build identity
# only, read by the apps by reference) and the key store (the teams' keys, issuers' keys and the agents' map: written by
# the runner and the key desk, read by the door and each team's own app). On AWS one store with a deny did both.
resource "azurerm_key_vault" "this" {
  for_each                      = { platform = "pv", keys = "kv" }
  name                          = "${var.name}-${each.value}-${local.sfx}"
  resource_group_name           = local.rg1
  location                      = var.region
  tenant_id                     = local.tenant
  sku_name                      = "standard"
  rbac_authorization_enabled    = true
  purge_protection_enabled      = var.deletion_protection
  soft_delete_retention_days    = 7
  public_network_access_enabled = length(local.admin_ips) > 0 # the build machines: the platform's secrets, the teams' placeholders
  tags                          = local.tags
  network_acls {
    default_action = "Deny"
    bypass         = "None"
    ip_rules       = local.admin_ips
  }
}

# the build identity writes the platform's secrets and makes the teams' empty secrets (clouds/azure/team): Terraform never
# sees a key's value, which the runner writes
resource "azurerm_role_assignment" "builder_secrets" {
  for_each             = azurerm_key_vault.this
  scope                = each.value.id
  role_definition_name = "Key Vault Secrets Officer"
  principal_id         = data.azurerm_client_config.this.object_id
  lifecycle {
    # the identity of the first apply (a laptop: the build identity) keeps it; a later apply by the GitHub deploy
    # identity (its own assignment: github.tf) must not move it away and back (live test 2026-12-20)
    ignore_changes = [principal_id]
  }
}

resource "time_sleep" "vault_rights" {
  create_duration = "60s" # a new role assignment takes a minute to reach Key Vault
  depends_on      = [azurerm_role_assignment.builder_secrets]
}

locals {
  platform_secrets = {
    "database-url"     = { value = "postgresql://litellm:${ephemeral.random_password.db.result}@${local.db_host}:5432/litellm?sslmode=require", round = var.db_password_round }
    "master-key"       = { value = "sk-${ephemeral.random_password.master.result}", round = 1 }
    "salt-key"         = { value = "sk-${ephemeral.random_password.salt.result}", round = 1 }
    "usage-writer-dsn" = { value = "postgresql://usage_writer:${ephemeral.random_password.usage_writer.result}@${local.db_host}:5432/usage?sslmode=require", round = 1 }
    "usage-reader-dsn" = { value = "postgresql://usage_reader:${ephemeral.random_password.usage_reader.result}@${local.db_host}:5432/usage?sslmode=require", round = 1 }
  }
  # every secret the apps are given, by name
  secret_ids = merge(
    { for k, s in azurerm_key_vault_secret.platform : k => s.versionless_id },
    { "redis-password" = azurerm_key_vault_secret.redis.versionless_id },
    local.second_on ? { "redis2-password" = azurerm_key_vault_secret.redis2[0].versionless_id } : {},
  )
}

resource "azurerm_key_vault_secret" "platform" {
  for_each         = local.platform_secrets
  name             = each.key
  key_vault_id     = azurerm_key_vault.this["platform"].id
  value_wo         = each.value.value
  value_wo_version = each.value.round
  content_type     = "text/plain"
  depends_on       = [time_sleep.vault_rights]
}

resource "azurerm_key_vault_secret" "redis" {
  name         = "redis-password"
  key_vault_id = azurerm_key_vault.this["platform"].id
  value        = azurerm_managed_redis.this.default_database[0].primary_access_key
  content_type = "text/plain"
  depends_on   = [time_sleep.vault_rights]
}

# ---- private endpoints ------------------------------------------------------------------------------------------------------
locals {
  endpoints = merge({
    vault = { id = azurerm_key_vault.this["platform"].id, group = "vault", zone = "vault" }
    keys  = { id = azurerm_key_vault.this["keys"].id, group = "vault", zone = "vault" }
    redis = { id = azurerm_managed_redis.this.id, group = "redisEnterprise", zone = "redis" }
    }, { for r, a in azurerm_cognitive_account.openai : "openai-${r}" => { id = a.id, group = "account", zone = "openai" } },
    local.guardrail_on ? { safety = { id = azurerm_cognitive_account.safety[0].id, group = "account", zone = "cognitve" } } : {},
    { for k, a in azurerm_storage_account.records : "records-${k}" => { id = a.id, group = "blob", zone = "blob" } },
    # the state account (scripts/bootstrap.sh): the runner's config step keeps its state there, from inside the network
    { state = { id = data.azurerm_storage_account.state.id, group = "blob", zone = "blob" } },
    var.registry_sku == "Premium" ? { acr = { id = data.azurerm_container_registry.this.id, group = "registry", zone = "acr" } } : {},
  )
}

resource "azurerm_private_endpoint" "this" {
  for_each            = local.endpoints
  name                = "${var.name}-${each.key}"
  resource_group_name = local.rg1
  location            = var.region
  subnet_id           = azurerm_subnet.endpoints.id
  tags                = local.tags
  private_service_connection {
    name                           = "${var.name}-${each.key}"
    private_connection_resource_id = each.value.id
    subresource_names              = [each.value.group]
    is_manual_connection           = false
  }
  private_dns_zone_group {
    name                 = each.value.zone
    private_dns_zone_ids = [azurerm_private_dns_zone.this[each.value.zone].id]
  }
}
