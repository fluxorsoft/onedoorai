# The second region (second_region), as the other editions' second region: the same door in another region, with its own
# network (peered to the first), Container Apps environment and Redis, and door.<domain> failing over to it. Azure has
# no failover between private load balancers in two regions, so the address fails over in DNS: a watcher job in region 2
# checks region 1's door every minute and points the private zone's `door` record at region 2's environment when it has
# failed twice in a row (and back when it answers again: onedoorai.watch). The database stays in region 1; its copy in
# region 2 (db_replica) is made the database by scripts/db_failover.sh and copied back by scripts/db_failback.sh, and
# every app reaches it as db.<domain>. Redis is per region: limits are counted per region, as on the other clouds.
# Key Vault, the models, the guardrail and the records are reached through region 1's private endpoints over the
# peering. The key desk, the developers' door, the dashboard, the admin service and the jobs stay in region 1.
locals {
  r2      = try(var.second_region.region, null)
  cidr2   = try(var.second_region.vnet_cidr, null)
  replica = local.second_on && try(var.second_region.db_replica, false)
}

# ---- the network, peered to the first ------------------------------------------------------------------------------------
resource "azurerm_virtual_network" "second" {
  count               = local.second_on ? 1 : 0
  name                = "${var.name}-vnet2"
  resource_group_name = local.rg2
  location            = local.r2
  address_space       = [local.cidr2]
  tags                = local.tags
  lifecycle {
    precondition {
      condition     = local.cidr2 != var.vnet_cidr
      error_message = "second_region.vnet_cidr must not overlap vnet_cidr: the two networks are peered"
    }
  }
}

resource "azurerm_subnet" "second" {
  for_each = local.second_on ? {
    apps      = { prefix = cidrsubnet(local.cidr2, 7, 0), delegate = "Microsoft.App/environments" }
    endpoints = { prefix = cidrsubnet(local.cidr2, 8, 4), delegate = null }
    db        = { prefix = cidrsubnet(local.cidr2, 8, 5), delegate = "Microsoft.DBforPostgreSQL/flexibleServers" }
  } : {}
  name                              = each.key
  resource_group_name               = local.rg2
  virtual_network_name              = azurerm_virtual_network.second[0].name
  address_prefixes                  = [each.value.prefix]
  default_outbound_access_enabled   = false
  private_endpoint_network_policies = each.key == "endpoints" ? "Enabled" : null
  dynamic "delegation" {
    for_each = each.value.delegate == null ? [] : [each.value.delegate]
    content {
      name = each.key
      service_delegation {
        name    = delegation.value
        actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
      }
    }
  }
}

resource "azurerm_virtual_network_peering" "second" {
  for_each = local.second_on ? {
    to-second = { rg = local.rg1, vnet = azurerm_virtual_network.this.name, remote = azurerm_virtual_network.second[0].id }
    to-first  = { rg = local.rg2, vnet = azurerm_virtual_network.second[0].name, remote = azurerm_virtual_network.this.id }
  } : {}
  name                      = "${var.name}-${each.key}"
  resource_group_name       = each.value.rg
  virtual_network_name      = each.value.vnet
  remote_virtual_network_id = each.value.remote
  allow_forwarded_traffic   = false
}

# the apps subnet: the door's port in from the platform's networks and app_cidrs; out to the networks, the services
# Container Apps needs and Azure Resource Manager (the watcher's DNS change), never the internet
resource "azurerm_network_security_group" "second" {
  count               = local.second_on ? 1 : 0
  name                = "${var.name}-apps2"
  resource_group_name = local.rg2
  location            = local.r2
  tags                = local.tags
  security_rule {
    name                       = "door-from-apps"
    priority                   = 100
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_ranges    = ["443", "80"]
    source_address_prefixes    = concat([var.vnet_cidr, local.cidr2], var.app_cidrs)
    destination_address_prefix = "*"
  }
  security_rule {
    name                       = "platform"
    priority                   = 110
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "*"
    source_port_range          = "*"
    destination_port_range     = "*"
    source_address_prefix      = "AzureLoadBalancer"
    destination_address_prefix = "*"
  }
  security_rule {
    name                       = "no-other-in"
    priority                   = 4000
    direction                  = "Inbound"
    access                     = "Deny"
    protocol                   = "*"
    source_port_range          = "*"
    destination_port_range     = "*"
    source_address_prefix      = "Internet"
    destination_address_prefix = "*"
  }
  security_rule {
    name                       = "to-the-networks"
    priority                   = 100
    direction                  = "Outbound"
    access                     = "Allow"
    protocol                   = "*"
    source_port_range          = "*"
    destination_port_range     = "*"
    source_address_prefix      = "*"
    destination_address_prefix = "VirtualNetwork"
  }
  dynamic "security_rule" {
    for_each = { 110 = "AzureActiveDirectory", 111 = "AzureMonitor", 112 = "MicrosoftContainerRegistry", 113 = "AzureFrontDoor.FirstParty", 114 = "AzureResourceManager" }
    content {
      name                       = "out-${lower(replace(security_rule.value, ".", "-"))}"
      priority                   = security_rule.key
      direction                  = "Outbound"
      access                     = "Allow"
      protocol                   = "Tcp"
      source_port_range          = "*"
      destination_port_range     = "443"
      source_address_prefix      = "*"
      destination_address_prefix = security_rule.value
    }
  }
  security_rule {
    name                       = "no-internet"
    priority                   = 4000
    direction                  = "Outbound"
    access                     = "Deny"
    protocol                   = "*"
    source_port_range          = "*"
    destination_port_range     = "*"
    source_address_prefix      = "*"
    destination_address_prefix = "Internet"
  }
}

resource "azurerm_network_security_group" "second_endpoints" {
  count               = local.second_on ? 1 : 0
  name                = "${var.name}-endpoints2"
  resource_group_name = local.rg2
  location            = local.r2
  tags                = local.tags
  security_rule {
    name                       = "from-the-networks"
    priority                   = 100
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_range     = "*"
    source_address_prefix      = "VirtualNetwork"
    destination_address_prefix = "*"
  }
  security_rule {
    name                       = "nothing-else"
    priority                   = 4000
    direction                  = "Inbound"
    access                     = "Deny"
    protocol                   = "*"
    source_port_range          = "*"
    destination_port_range     = "*"
    source_address_prefix      = "*"
    destination_address_prefix = "*"
  }
}

resource "azurerm_subnet_network_security_group_association" "second" {
  for_each                  = local.second_on ? { apps = 0, endpoints = 0 } : {}
  subnet_id                 = azurerm_subnet.second[each.key].id
  network_security_group_id = each.key == "apps" ? azurerm_network_security_group.second[0].id : azurerm_network_security_group.second_endpoints[0].id
}

# ---- the database's name, and its copy -------------------------------------------------------------------------------------
# every app reaches the database as db.<domain>, with one region or two: db_failover.sh points it at the copy. Always made,
# so the address in the database secrets stays the same when a second region is added or taken away (live test 2026-12-21:
# taking the second region away left the secrets on a name that no longer existed, A46)
resource "azurerm_private_dns_cname_record" "db" {
  name                = "db"
  private_dns_zone_id = azurerm_private_dns_zone.this["door"].id
  ttl                 = 60
  record              = azurerm_postgresql_flexible_server.this.fqdn
  tags                = local.tags
  lifecycle {
    ignore_changes = [record] # db_failover.sh and db_failback.sh move it
  }
}

moved {
  from = azurerm_private_dns_cname_record.db[0]
  to   = azurerm_private_dns_cname_record.db
}

resource "azurerm_postgresql_flexible_server" "replica" {
  count                         = local.replica ? 1 : 0
  name                          = "${var.name}-db2-${local.sfx}"
  resource_group_name           = local.rg2
  location                      = local.r2
  create_mode                   = "Replica"
  source_server_id              = azurerm_postgresql_flexible_server.this.id
  version                       = "16"
  sku_name                      = var.db_sku
  storage_mb                    = 32768
  storage_tier                  = "P4"
  delegated_subnet_id           = azurerm_subnet.second["db"].id
  private_dns_zone_id           = azurerm_private_dns_zone.this["postgres"].id
  public_network_access_enabled = false
  tags                          = local.tags
  dynamic "identity" {
    for_each = try(var.cmk_keys[local.r2], null) == null ? [] : [1]
    content {
      type         = "UserAssigned"
      identity_ids = [azurerm_user_assigned_identity.this["data"].id]
    }
  }
  dynamic "customer_managed_key" {
    for_each = try(var.cmk_keys[local.r2], null) == null ? [] : [1]
    content {
      key_vault_key_id                  = var.cmk_keys[local.r2]
      primary_user_assigned_identity_id = azurerm_user_assigned_identity.this["data"].id
    }
  }
  lifecycle {
    # promoted by db_failover.sh: it is then a server of its own, which Terraform leaves as it is
    ignore_changes = [create_mode, source_server_id, zone]
  }
  depends_on = [azurerm_private_dns_zone_virtual_network_link.this, time_sleep.cmk_rights]
}

# ---- Redis ------------------------------------------------------------------------------------------------------------------
resource "azurerm_managed_redis" "second" {
  count                     = local.second_on ? 1 : 0
  name                      = "${var.name}-redis2-${local.sfx}"
  resource_group_name       = local.rg2
  location                  = local.r2
  sku_name                  = var.redis_sku
  high_availability_enabled = false
  public_network_access     = "Disabled"
  tags                      = local.tags
  default_database {
    clustering_policy                  = "EnterpriseCluster"
    access_keys_authentication_enabled = true
    eviction_policy                    = "VolatileLRU"
  }
}

resource "azurerm_key_vault_secret" "redis2" {
  count        = local.second_on ? 1 : 0
  name         = "redis2-password"
  key_vault_id = azurerm_key_vault.this["platform"].id
  value        = azurerm_managed_redis.second[0].default_database[0].primary_access_key
  content_type = "text/plain"
  depends_on   = [time_sleep.vault_rights]
}

resource "azurerm_private_endpoint" "second" {
  count               = local.second_on ? 1 : 0
  name                = "${var.name}-redis2"
  resource_group_name = local.rg2
  location            = local.r2
  subnet_id           = azurerm_subnet.second["endpoints"].id
  tags                = local.tags
  private_service_connection {
    name                           = "${var.name}-redis2"
    private_connection_resource_id = azurerm_managed_redis.second[0].id
    subresource_names              = ["redisEnterprise"]
    is_manual_connection           = false
  }
  private_dns_zone_group {
    name                 = "redis"
    private_dns_zone_ids = [azurerm_private_dns_zone.this["redis"].id]
  }
}

# ---- the environment (the door itself is apps.tf's, one per region) ---------------------------------------------------------
resource "azurerm_container_app_environment" "second" {
  count                          = local.second_on ? 1 : 0
  name                           = "${var.name}-second"
  resource_group_name            = local.rg2
  location                       = local.r2
  infrastructure_subnet_id       = azurerm_subnet.second["apps"].id
  internal_load_balancer_enabled = true
  zone_redundancy_enabled        = var.zone_redundant
  public_network_access          = "Disabled"
  log_analytics_workspace_id     = azurerm_log_analytics_workspace.this.id
  logs_destination               = "log-analytics"
  tags                           = local.tags
  workload_profile {
    name                  = "Consumption"
    workload_profile_type = "Consumption"
  }
  depends_on = [azurerm_subnet_network_security_group_association.second]
}

# ---- failover: the watcher ---------------------------------------------------------------------------------------------------
resource "azurerm_container_app_job" "watch" {
  count                        = local.second_on ? 1 : 0
  name                         = "${var.name}-watch"
  resource_group_name          = local.rg2
  location                     = local.r2
  container_app_environment_id = azurerm_container_app_environment.second[0].id
  workload_profile_name        = "Consumption"
  replica_timeout_in_seconds   = 55
  replica_retry_limit          = 0
  tags                         = local.tags
  schedule_trigger_config {
    cron_expression          = "* * * * *"
    parallelism              = 1
    replica_completion_count = 1
  }
  identity {
    type         = "UserAssigned"
    identity_ids = [local.ids["watcher"].id]
  }
  registry {
    server   = data.azurerm_container_registry.this.login_server
    identity = local.ids["watcher"].id
  }
  template {
    container {
      name    = "watch"
      image   = var.images.door
      cpu     = 0.25
      memory  = "0.5Gi"
      command = ["/app/.venv/bin/python", "-m", "onedoorai.watch"]
      dynamic "env" {
        for_each = {
          PYTHONPATH      = "/opt/onedoorai"
          WATCH_HOST      = "door.${var.domain}"
          WATCH_PRIMARY   = local.envs.core.static_ip_address
          WATCH_SECOND    = azurerm_container_app_environment.second[0].static_ip_address
          WATCH_RECORD    = "${azurerm_private_dns_zone.this["door"].id}/A/door"
          WATCH_CHECKS    = "3"
          WATCH_PAUSE     = "15"
          LLM_CA_PEM      = local.ca_pem
          AZURE_TENANT_ID = local.tenant
          AZURE_CLIENT_ID = local.ids["watcher"].client_id
        }
        content {
          name  = env.key
          value = env.value
        }
      }
    }
  }
  depends_on = [time_sleep.grants, azurerm_private_dns_a_record.door]
}

output "second_region" {
  value = local.second_on ? {
    region   = local.r2
    door_ip  = azurerm_container_app_environment.second[0].static_ip_address
    watch    = azurerm_container_app_job.watch[0].name
    resource = local.rg2
  } : null
}

output "db_failover" {
  value = local.second_on ? {
    name          = var.name
    primary       = azurerm_postgresql_flexible_server.this.name
    primary_fqdn  = azurerm_postgresql_flexible_server.this.fqdn
    replica       = try(azurerm_postgresql_flexible_server.replica[0].name, null)
    replica_fqdn  = try(azurerm_postgresql_flexible_server.replica[0].fqdn, null)
    record        = "${azurerm_private_dns_zone.this["door"].id}/CNAME/db"
    group         = local.rg1
    group2        = local.rg2
    state_account = var.state_account
    # every app with a database connection (as on AWS): the doors, the admin service, the developers' door, the
    # dashboard (the usage reader). Region 2 has the door only; db_common.sh skips the rest there.
    apps = concat(["${var.name}-door", "${var.name}-admin"], local.dev_on ? ["${var.name}-developer"] : [],
    local.dash_on ? ["${var.name}-dashboard"] : [])
  } : null
  description = "What scripts/db_failover.sh and db_failback.sh act on"
}
