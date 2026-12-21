# The network of region 1: one VNet, private only. Subnets:
#   core      the door, the admin service, the key desk, the developers' door and the runner's jobs (a Container Apps
#             environment): no route to the internet at all
#   edge      the jobs and apps that must reach the internet (the dashboard's sign-in with Entra ID, the issuers' keys
#             for agents, the price check's Cost Management API): a second, small Container Apps environment, the only
#             subnet with the NAT gateway (when one is needed), as the egress subnets on AWS
#   endpoints the private endpoints of every Azure service the platform uses
#   db        PostgreSQL Flexible Server (delegated)
# Teams' apps reach the door through the customer's own networking (app_cidrs): OneDoorAI owns the door, not the roads.
locals {
  # the edge environment only when something must reach the internet: the dashboard's sign-in, the key desk and the
  # agents' issuers' keys, the price check (Container Apps environments count against a per-region quota)
  edge_on = local.dash_on || local.desk_on || local.jwks_on || var.price_check
  nat_on  = coalesce(var.nat_gateway, !var.data_perimeter && (local.edge_on || var.registry_sku == "Basic"))
  # where each private DNS zone serves (Azure's own names, resolved to private addresses inside the networks)
  dns_zones = merge({
    vault    = "privatelink.vaultcore.azure.net"
    blob     = "privatelink.blob.core.windows.net"
    openai   = "privatelink.openai.azure.com"
    cognitve = "privatelink.cognitiveservices.azure.com"
    redis    = "privatelink.redis.azure.net"
    postgres = "${var.name}.private.postgres.database.azure.com"
    door     = var.domain
  }, var.registry_sku == "Premium" ? { acr = "privatelink.azurecr.io" } : {})
  vnets = merge({ region1 = azurerm_virtual_network.this.id }, local.second_on ? { region2 = azurerm_virtual_network.second[0].id } : {},
  local.edge_away ? { edge = azurerm_virtual_network.edge[0].id } : {})
  # edge_region: the edge environment in its own network in another region (peered), else beside the core
  edge_away   = var.edge_region != null && local.edge_on
  edge_where  = local.edge_away ? var.edge_region.region : var.region
  edge_group  = local.edge_away ? local.rg2 : local.rg1
  edge_ranges = local.edge_away ? [var.edge_region.vnet_cidr] : []
}

resource "azurerm_virtual_network" "edge" {
  count               = local.edge_away ? 1 : 0
  name                = "${var.name}-vnet-edge"
  resource_group_name = local.rg2
  location            = var.edge_region.region
  address_space       = [var.edge_region.vnet_cidr]
  tags                = local.tags
  lifecycle {
    precondition {
      condition     = !local.second_on || try(var.second_region.vnet_cidr != var.edge_region.vnet_cidr, true)
      error_message = "edge_region.vnet_cidr must not overlap second_region.vnet_cidr"
    }
  }
}

resource "azurerm_virtual_network_peering" "edge" {
  for_each = local.edge_away ? {
    to-edge = { rg = local.rg1, vnet = azurerm_virtual_network.this.name, remote = azurerm_virtual_network.edge[0].id }
    to-core = { rg = local.rg2, vnet = azurerm_virtual_network.edge[0].name, remote = azurerm_virtual_network.this.id }
  } : {}
  name                      = "${var.name}-${each.key}"
  resource_group_name       = each.value.rg
  virtual_network_name      = each.value.vnet
  remote_virtual_network_id = each.value.remote
  allow_forwarded_traffic   = false
}

resource "azurerm_virtual_network" "this" {
  name                = "${var.name}-vnet"
  resource_group_name = local.rg1
  location            = var.region
  address_space       = [var.vnet_cidr]
  tags                = local.tags
}

resource "azurerm_subnet" "core" {
  name                            = "core"
  resource_group_name             = local.rg1
  virtual_network_name            = azurerm_virtual_network.this.name
  address_prefixes                = [cidrsubnet(var.vnet_cidr, 7, 0)] # /23
  default_outbound_access_enabled = false
  delegation {
    name = "apps"
    service_delegation {
      name    = "Microsoft.App/environments"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}

resource "azurerm_subnet" "edge" {
  name                            = "edge"
  resource_group_name             = local.edge_group
  virtual_network_name            = local.edge_away ? azurerm_virtual_network.edge[0].name : azurerm_virtual_network.this.name
  address_prefixes                = [local.edge_away ? cidrsubnet(var.edge_region.vnet_cidr, 7, 0) : cidrsubnet(var.vnet_cidr, 7, 1)] # /23
  default_outbound_access_enabled = false
  delegation {
    name = "apps"
    service_delegation {
      name    = "Microsoft.App/environments"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}

resource "azurerm_subnet" "endpoints" {
  name                              = "endpoints"
  resource_group_name               = local.rg1
  virtual_network_name              = azurerm_virtual_network.this.name
  address_prefixes                  = [cidrsubnet(var.vnet_cidr, 8, 4)] # /24
  default_outbound_access_enabled   = false
  private_endpoint_network_policies = "Enabled" # the NSG below applies to the endpoints too
}

resource "azurerm_subnet" "db" {
  name                            = "db"
  resource_group_name             = local.rg1
  virtual_network_name            = azurerm_virtual_network.this.name
  address_prefixes                = [cidrsubnet(var.vnet_cidr, 8, 5)] # /24
  default_outbound_access_enabled = false
  delegation {
    name = "postgres"
    service_delegation {
      name    = "Microsoft.DBforPostgreSQL/flexibleServers"
      actions = ["Microsoft.Network/virtualNetworks/subnets/join/action"]
    }
  }
}

# ---- network security groups ------------------------------------------------------------------------------------------------
# core: in, the door's port from the platform's networks and app_cidrs; out, the platform's networks only (and the
# Azure services Container Apps itself needs, by service tag), never the internet
resource "azurerm_network_security_group" "core" {
  name                = "${var.name}-core"
  resource_group_name = local.rg1
  location            = var.region
  tags                = local.tags
  security_rule {
    name                       = "door-from-apps"
    priority                   = 100
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_ranges    = ["443", "80"]
    source_address_prefixes    = concat([var.vnet_cidr], local.second_on ? [var.second_region.vnet_cidr] : [], local.edge_ranges, var.app_cidrs)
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
    for_each = { 110 = "AzureActiveDirectory", 111 = "AzureMonitor", 112 = "MicrosoftContainerRegistry", 113 = "AzureFrontDoor.FirstParty" }
    content {
      name                       = "container-apps-${lower(replace(security_rule.value, ".", "-"))}"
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

# edge: out to the internet on 443 only (the sign-in, issuers' keys, Cost Management), unless the data perimeter is on
resource "azurerm_network_security_group" "edge" {
  name                = "${var.name}-edge"
  resource_group_name = local.edge_group
  location            = local.edge_where
  tags                = local.tags
  security_rule {
    name                       = "from-the-networks"
    priority                   = 100
    direction                  = "Inbound"
    access                     = "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_ranges    = ["443", "80"]
    source_address_prefixes    = concat([var.vnet_cidr], local.second_on ? [var.second_region.vnet_cidr] : [], local.edge_ranges, var.app_cidrs)
    destination_address_prefix = "*"
  }
  # the environment's own load balancer: its health probes come from AzureLoadBalancer, which the deny below would
  # otherwise catch before Azure's default allow (found live: the edge's apps were healthy, its address answered nothing)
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
    name                       = "web-out"
    priority                   = 100
    direction                  = "Outbound"
    access                     = var.data_perimeter ? "Deny" : "Allow"
    protocol                   = "Tcp"
    source_port_range          = "*"
    destination_port_range     = "443"
    source_address_prefix      = "*"
    destination_address_prefix = "Internet"
  }
  security_rule {
    name                       = "no-other-internet"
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

resource "azurerm_network_security_group" "endpoints" {
  name                = "${var.name}-endpoints"
  resource_group_name = local.rg1
  location            = var.region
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

resource "azurerm_subnet_network_security_group_association" "this" {
  for_each                  = { core = azurerm_subnet.core.id, edge = azurerm_subnet.edge.id, endpoints = azurerm_subnet.endpoints.id }
  subnet_id                 = each.value
  network_security_group_id = { core = azurerm_network_security_group.core.id, edge = azurerm_network_security_group.edge.id, endpoints = azurerm_network_security_group.endpoints.id }[each.key]
}

# ---- outbound for the edge subnet only ----------------------------------------------------------------------------------------
resource "azurerm_public_ip" "nat" {
  count               = local.nat_on ? 1 : 0
  name                = "${var.name}-nat"
  resource_group_name = local.edge_group
  location            = local.edge_where
  allocation_method   = "Static"
  sku                 = "Standard"
  zones               = ["1"]
  tags                = local.tags
}

resource "azurerm_nat_gateway" "this" {
  count               = local.nat_on ? 1 : 0
  name                = "${var.name}-nat"
  resource_group_name = local.edge_group
  location            = local.edge_where
  sku_name            = "Standard"
  zones               = ["1"]
  tags                = local.tags
}

resource "azurerm_nat_gateway_public_ip_association" "this" {
  count                = local.nat_on ? 1 : 0
  nat_gateway_id       = azurerm_nat_gateway.this[0].id
  public_ip_address_id = azurerm_public_ip.nat[0].id
}

resource "azurerm_subnet_nat_gateway_association" "edge" {
  count          = local.nat_on ? 1 : 0
  subnet_id      = azurerm_subnet.edge.id
  nat_gateway_id = azurerm_nat_gateway.this[0].id
}

# ---- private DNS: Azure's services and the door's own name, in both networks ---------------------------------------------------
resource "azurerm_private_dns_zone" "this" {
  for_each            = local.dns_zones
  name                = each.value
  resource_group_name = local.rgs
  tags                = local.tags
}

resource "azurerm_private_dns_zone_virtual_network_link" "this" {
  for_each             = { for p in setproduct(keys(local.dns_zones), keys(local.vnets)) : "${p[0]}-${p[1]}" => { zone = p[0], vnet = p[1] } }
  name                 = "${var.name}-${each.value.vnet}"
  private_dns_zone_id  = azurerm_private_dns_zone.this[each.value.zone].id
  virtual_network_id   = local.vnets[each.value.vnet]
  registration_enabled = false
  tags                 = local.tags
}

# ---- a self-signed certificate authority for door.<domain> (as on AWS): apps trust LLM_CA_PEM ---------------------------------
resource "tls_private_key" "ca" {
  algorithm = "RSA"
  rsa_bits  = 2048
}

resource "tls_self_signed_cert" "ca" {
  private_key_pem       = tls_private_key.ca.private_key_pem
  is_ca_certificate     = true
  validity_period_hours = 24 * 365
  allowed_uses          = ["cert_signing", "crl_signing", "digital_signature"]
  subject {
    common_name  = "${var.name} private CA"
    organization = var.name
  }
}

resource "tls_private_key" "door" {
  algorithm = "RSA"
  rsa_bits  = 2048
}

resource "tls_cert_request" "door" {
  private_key_pem = tls_private_key.door.private_key_pem
  dns_names       = ["door.${var.domain}", "developers.${var.domain}", "keydesk.${var.domain}", "dashboard.${var.domain}"]
  subject {
    common_name = "door.${var.domain}"
  }
}

resource "tls_locally_signed_cert" "door" {
  cert_request_pem      = tls_cert_request.door.cert_request_pem
  ca_private_key_pem    = tls_private_key.ca.private_key_pem
  ca_cert_pem           = tls_self_signed_cert.ca.cert_pem
  validity_period_hours = 24 * 180
  allowed_uses          = ["digital_signature", "key_encipherment", "server_auth"]
}
