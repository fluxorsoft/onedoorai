# The Azure edition, step 1: the platform. Everything here is Azure; LiteLLM's own settings are in gateways/litellm/config
# (cloud = "azure"), applied by the runner job. Two regions (region 1: the door, the database, the models; region 2: the
# second door and the database's copy), private networks only: every Azure service is reached through a private
# endpoint, and nothing has a public address. Three resource groups made beforehand (setup): <name>-shared (state,
# registry, records, DNS), <name>-region1 and <name>-region2. Every name starts with var.name ("onedoorai").
terraform {
  required_version = ">= 1.11"
  required_providers {
    azurerm = { source = "hashicorp/azurerm", version = "~> 5.16" }
    random  = { source = "hashicorp/random", version = "~> 3.7" }
    tls     = { source = "hashicorp/tls", version = "~> 4.1" }
    time    = { source = "hashicorp/time", version = "~> 0.13" }
  }
  backend "azurerm" {}
}

provider "azurerm" {
  features {
    key_vault {
      purge_soft_delete_on_destroy = false # a deleted vault keeps its name for its soft-delete days (names carry a suffix)
    }
    cognitive_account {
      purge_soft_delete_on_destroy = false # same: Azure purges a deleted AI account after 48 hours, at no cost
    }
    resource_group {
      prevent_deletion_if_contains_resources = true
    }
  }
  subscription_id                 = var.subscription_id
  storage_use_azuread             = true   # the platform's storage accounts take no shared keys
  resource_provider_registrations = "none" # registered once by the subscription's owner (setup)
}

variable "subscription_id" {
  type        = string
  description = "The subscription OneDoorAI runs in (always given: Terraform never guesses it from a login)"
  validation {
    condition     = can(regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", var.subscription_id))
    error_message = "subscription_id is a subscription's GUID"
  }
}

variable "name" {
  type        = string
  default     = "onedoorai"
  description = "The prefix of every name. Lower case letters and digits, 3 to 12 (storage account and vault names are short)."
  validation {
    condition     = can(regex("^[a-z][a-z0-9]{2,11}$", var.name))
    error_message = "name is 3 to 12 lower-case letters and digits, starting with a letter"
  }
}

variable "resource_groups" {
  type = object({
    shared  = string
    region1 = string
    region2 = optional(string)
  })
  default     = { shared = "onedoorai-shared", region1 = "onedoorai-region1", region2 = "onedoorai-region2" }
  description = "The resource groups, made beforehand by the subscription's owner (the build identity has rights in these only)"
}

variable "region" {
  type        = string
  default     = "swedencentral"
  description = "Region 1: the door, the database, Redis, Key Vault and the Azure OpenAI resource"
}

variable "vnet_cidr" {
  type    = string
  default = "10.90.0.0/16"
}

variable "app_cidrs" {
  type        = list(string)
  default     = []
  description = "The address ranges allowed to call the door (port 443), besides the platform's own networks. Teams' apps reach the door through the customer's own networking (peering, VPN, ExpressRoute): OneDoorAI owns the door, not the roads to it."
}

variable "admin_cidrs" {
  type        = list(string)
  default     = []
  description = "The public addresses of the machines that run this Terraform and push images (a build machine, a self-hosted runner): the only addresses allowed through the firewalls of Key Vault, the registry and the records storage. Empty: those services take no public traffic at all (then run Terraform from inside the network)."
}

variable "deploy_cidr" {
  type        = string
  default     = null
  description = "The address this apply runs from (deploy.sh sets it): the two vaults' firewall lets it in, as admin_cidrs, so the build can write the platform's secrets. Ignored with data_perimeter (deploy from inside the network then)"
}

variable "domain" {
  type        = string
  default     = "onedoorai.internal"
  description = "The private DNS zone: door.<domain> is the door's address"
}

variable "settings_dir" {
  type    = string
  default = "../../../settings/example"
}

variable "images" {
  type = object({
    door      = string           # the door image (gateways/litellm/open/Dockerfile, target door), pinned by digest
    runner    = string           # the runner image built with AZURE=on (and GATE=on for the eval gate), pinned by digest
    dashboard = optional(string) # the dashboard, built with the settings and their history (DASHBOARD=on)
    signin    = optional(string) # oauth2-proxy, copied into this registry (DASHBOARD=on)
  })
  description = "Images in this platform's registry, each pinned by @sha256 digest"
  validation {
    condition     = alltrue([for k, v in var.images : v == null || can(regex("@sha256:[0-9a-f]{64}$", v))])
    error_message = "images are pinned by digest (...@sha256:<64 hex>)"
  }
}

variable "door_count" {
  type        = number
  default     = 2
  description = "Door replicas (Container Apps spreads them over the region's zones when the environment is zone redundant)"
}

variable "door_cpu" {
  type    = number
  default = 1
}

variable "door_memory" {
  type    = string
  default = "2Gi"
}

variable "zone_redundant" {
  type        = bool
  default     = true
  description = "The Container Apps environment over the region's availability zones (as two zones on AWS)"
}

variable "db_sku" {
  type        = string
  default     = "B_Standard_B1ms"
  description = "PostgreSQL Flexible Server: Burstable B1ms by default; a General Purpose size (GP_Standard_D2ds_v5) is needed for db_high_availability and second_region.db_replica"
}

variable "db_high_availability" {
  type        = bool
  default     = false
  description = "A standby in another zone (zone-redundant high availability; General Purpose only), as db_multi_az on AWS"
}

variable "db_password_round" {
  type        = number
  default     = 1
  description = "Raise by one to set a new database password (written only to the database and Key Vault, never to state)"
}

variable "redis_sku" {
  type    = string
  default = "Balanced_B0"
}

variable "registry_sku" {
  type        = string
  default     = "Premium"
  description = "Premium: images pulled over a private endpoint. Basic: cheaper, pulled over the NAT gateway (nat_gateway is then on)"
  validation {
    condition     = contains(["Basic", "Premium"], var.registry_sku)
    error_message = "registry_sku is Premium or Basic"
  }
}

variable "models" {
  type = map(object({
    model   = string                       # the model's name at Azure OpenAI, e.g. gpt-4o-mini
    version = string                       # e.g. 2024-07-18
    sku     = optional(string, "Standard") # Standard (regional), DataZoneStandard, GlobalStandard...
    tpm_k   = optional(number, 10)         # capacity, thousands of tokens a minute
  }))
  default     = { "gpt-4.1-mini" = { model = "gpt-4.1-mini", version = "2025-04-14", sku = "GlobalStandard" } }
  description = "The deployments to make in each Azure OpenAI resource (the catalogue's deployment name => the model). The catalogue names them by `deployment` (or the model's name)."
}

variable "openai_regions" {
  type        = list(string)
  default     = null
  description = "The regions to make an Azure OpenAI resource in (each gets the deployments in `models`): the catalogue's azure-openai locations. Null: region 1 only"
}

variable "guardrails" {
  type        = string
  default     = "rules,presidio"
  description = "DOOR_GUARDRAILS: the door's guardrail layers. azure-content-safety (Azure AI Content Safety, with Language for personal data) is off unless named here"
}

variable "eval_gate" {
  type        = bool
  default     = false
  description = "The eval gate: an evidence container (write-once) and the gate's settings on the runner"
}

variable "evidence_retention_days" {
  type        = number
  default     = 365
  description = "Retention of the evidence and the admin record (the containers' time-based immutability). Use 1 for a test platform."
}

variable "lock_records" {
  type        = bool
  default     = false
  description = "Lock the records' immutability policies (cannot be undone: no one can shorten them or delete the storage account before they end). Leave false on a test platform; lock after choosing the retention, as lock_evidence.sh does on Google Cloud"
}

variable "audit_record" {
  type    = bool
  default = true
}

variable "drift_check" {
  type    = bool
  default = true
}

variable "budget_alerts" {
  type    = bool
  default = true
}

variable "log_days" {
  type    = number
  default = 30
}

variable "alarm_email" {
  type        = string
  default     = null
  description = "Where Azure Monitor alerts are sent (an action group); none: the alerts exist without a receiver"
}

variable "github_repository" {
  type        = string
  default     = null
  description = "owner/repo of the settings repository: a deploy identity it may use by GitHub's OIDC (a user-assigned managed identity with a federated credential), from its 'gateway' environment only (no stored keys)"
}

variable "github_environment" {
  type    = string
  default = "gateway"
}

variable "github_subject_prefix" {
  type        = string
  default     = null
  description = "The repository's OIDC subject prefix when it uses GitHub's immutable subjects (repo:owner@123/repo@456). Null: repo:<github_repository>."
  validation {
    condition     = var.github_subject_prefix == null || can(regex("^repo:[^:]+$", var.github_subject_prefix))
    error_message = "github_subject_prefix starts with repo: and holds no colon after it"
  }
}

variable "spend_log_days" {
  type    = number
  default = null
  validation {
    condition     = var.spend_log_days == null || try(var.spend_log_days >= 1, false)
    error_message = "spend_log_days is 1 or more, or null."
  }
}

variable "db_pool_per_task" {
  type    = number
  default = null
  validation {
    condition     = var.db_pool_per_task == null || try(var.db_pool_per_task >= 1, false)
    error_message = "db_pool_per_task is 1 or more, or null."
  }
}

variable "check_tool_traffic" {
  type    = bool
  default = false
}

variable "cmk_keys" {
  type        = map(string) # region => https://<vault>.vault.azure.net/keys/<name>
  default     = {}
  description = "Your own Key Vault keys (versionless key IDs), one per platform region, for the database, the storage accounts and the registry (as cmek_keys on Google Cloud and kms_keys on AWS). Key Vault secrets are always protected by Key Vault's own keys (Azure offers no key of your own for them). Each key's vault needs purge protection; this platform's identities are given Key Vault Crypto Service Encryption User on the key."
  validation {
    condition     = alltrue([for r, k in var.cmk_keys : can(regex("^https://[a-z0-9-]+\\.vault\\.azure\\.net/keys/[A-Za-z0-9-]+$", k))])
    error_message = "Each cmk_keys value is a versionless key ID: https://<vault>.vault.azure.net/keys/<name>."
  }
}

variable "data_perimeter" {
  type        = bool
  default     = false
  description = "A data perimeter (as vpc_sc on Google Cloud): the network's outbound traffic is denied except to Azure's own services the apps need (no internet at all, even for the sign-in proxy), and every service's firewall takes private endpoints only (admin_cidrs is ignored: run Terraform from inside the network)"
}

variable "nat_gateway" {
  type        = bool
  default     = null
  description = "A NAT gateway for outbound internet (the dashboard's sign-in, issuers' keys for agents, a Basic registry). Null: on only when one of those needs it"
}

variable "price_check" {
  type        = bool
  default     = false
  description = "Mondays: the door's own cost against the Azure OpenAI resources' actual cost in Cost Management for the last full week; an alert when they differ by more than price_check_above per cent"
}

variable "price_check_above" {
  type    = number
  default = 10
  validation {
    condition     = var.price_check_above > 0
    error_message = "price_check_above is a percentage above 0"
  }
}

variable "deletion_protection" {
  type    = bool
  default = true
}

variable "second_region" {
  type = object({
    region     = string                           # another region (or the same one: a test of the failover in one region)
    vnet_cidr  = optional(string, "10.91.0.0/16") # must not overlap vnet_cidr: the two networks are peered
    door_count = optional(number, 2)
    db_replica = optional(bool, true) # a copy of the database there (General Purpose db_sku), promoted by db_failover.sh
  })
  default     = null
  description = "Failover to a second region, as regions on Google Cloud: a second network peered to the first, its own Container Apps environment, Redis and door; door.<domain> fails over to it (a watcher job there points the private DNS record at it when region 1's door fails twice in a row, and back); the database's copy there (db_replica) is made the database by db_failover.sh and copied back by db_failback.sh. Null: one region"
}

variable "edge_region" {
  type = object({
    region    = string                           # another region for the edge environment
    vnet_cidr = optional(string, "10.92.0.0/16") # must not overlap vnet_cidr (or second_region's): the networks are peered
  })
  default     = null
  description = "Where the edge environment (the dashboard's sign-in, the key desk, the issuers' keys and the price check) runs. Null: in region 1's network beside the core, as usual. Set: in its own network in that region, peered to region 1's and linked to the same private DNS zones, with the NAT gateway there. For a subscription whose Container Apps quota allows one environment per region (the core takes region 1's). Uses resource_groups.region2"
  validation {
    condition     = var.edge_region == null || try(var.edge_region.vnet_cidr != var.vnet_cidr, true)
    error_message = "edge_region.vnet_cidr must not overlap vnet_cidr: the two networks are peered"
  }
}

variable "canary_door" {
  type        = string
  default     = null
  description = "The upgrade lane (deploy.sh upgrade): a new door image, by digest, that the migration, the admin service and the second region's door take first; region 1 keeps images.door until the checks pass. Needs second_region"
  validation {
    condition     = var.canary_door == null || can(regex("@sha256:[0-9a-f]{64}$", var.canary_door))
    error_message = "canary_door is pinned by digest (...@sha256:<64 hex>)"
  }
}

module "settings" {
  source = "../../../core/settings"
  dir    = var.settings_dir
}

data "azurerm_client_config" "this" {}

data "azurerm_resource_group" "shared" {
  name = var.resource_groups.shared
}

data "azurerm_resource_group" "region1" {
  name = var.resource_groups.region1
}

data "azurerm_resource_group" "region2" {
  count = var.second_region != null || var.edge_region != null ? 1 : 0
  name  = var.resource_groups.region2
}

# a short suffix for the names Azure keeps worldwide (storage accounts, Key Vault, the registry, the AI resources)
resource "random_string" "suffix" {
  length  = 6
  special = false
  upper   = false
}

locals {
  tenant         = data.azurerm_client_config.this.tenant_id
  sfx            = random_string.suffix.result
  rg1            = data.azurerm_resource_group.region1.name
  rgs            = data.azurerm_resource_group.shared.name
  rg2            = try(data.azurerm_resource_group.region2[0].name, null)
  second_on      = var.second_region != null
  openai_regions = coalesce(var.openai_regions, [var.region])
  guardrail_on   = contains(split(",", var.guardrails), "azure-content-safety")
  door_url       = "https://door.${var.domain}"
  ca_pem         = tls_self_signed_cert.ca.cert_pem
  cmk            = try(var.cmk_keys[var.region], null)
  # a firewall's public addresses: the build machines', unless the data perimeter is on
  admin_ips = var.data_perimeter ? [] : distinct(concat(var.admin_cidrs, var.deploy_cidr == null ? [] : [var.deploy_cidr]))
  tags      = { project = var.name, "onedoorai-edition" = "azure" }
  # LiteLLM's switches, laid over its config when the door starts (onedoorai.litellm.guard), as on the other clouds
  general_settings = merge(
    var.spend_log_days == null ? {} : { maximum_spend_logs_retention_period = "${var.spend_log_days}d" },
    length(module.settings.tool_servers) > 0 ? { require_key_mcp_access_defined = true } : {},
    var.db_pool_per_task == null ? {} : { database_connection_pool_limit = var.db_pool_per_task },
  )
  gateway_settings = merge(
    length(local.general_settings) == 0 ? {} : { general_settings = local.general_settings },
    local.capture_on ? { litellm_settings = { callbacks = ["usage.usage", "capture.capture"] } } : {},
    length(module.settings.tool_servers) > 0 ? { mcp_servers = module.settings.tool_servers } : {},
  )
}

check "settings" {
  assert {
    condition     = length(module.settings.errors) == 0
    error_message = join("\n", module.settings.errors)
  }
}
