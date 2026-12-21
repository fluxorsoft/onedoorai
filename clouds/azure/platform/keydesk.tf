# ---- the key desk (as on Google Cloud and AWS): a signed-in person gets their own key, nothing else ------------------------
# On when the settings put a member on the key desk (`keydesk: true`); nothing here exists otherwise. One container app
# (the door image, GATEWAY_ROLE=keydesk: no LiteLLM is started) at keydesk.<domain>, in the edge environment: it fetches
# the people's issuers' keys (HTTPS out through the NAT gateway), never beside the door. What it may do, and no more:
# - read <name>--<place>--llm-key-<handle> of each member on the key desk (the team module gives it that secret only:
#   not the platform's secrets, a team's key or an eval key);
# - write its audit objects into the evidence container (the container's immutability keeps them).
variable "key_desk" {
  type = object({
    count  = optional(number, 1)
    cpu    = optional(number, 0.25)
    memory = optional(string, "0.5Gi")
  })
  default     = {}
  description = "The key desk's size, when the settings put members on it (keydesk: true)"
}

locals {
  desk_on      = module.settings.key_desk != null
  desk_issuers = [for e in coalesce(module.settings.identity_issuers, []) : e if try(e.keydesk_audience, null) != null]
  desk_members = { for t, v in module.settings.teams : t => {
    project = v.project
    members = [for m in v.members : merge({ handle = m.handle, id = m.id }, can(m.email) ? { email = m.email } : {}, can(m.identity) ? { identity = m.identity } : {}) if can(m.keydesk)]
  } if length([for m in v.members : 1 if can(m.keydesk)]) > 0 }
}

resource "azurerm_role_assignment" "keydesk_audit" {
  count                = local.desk_on ? 1 : 0
  scope                = try(azurerm_storage_container.records["evidence"].id, "")
  role_definition_name = "Storage Blob Data Contributor"
  principal_id         = local.ids["keydesk"].principal_id
  principal_type       = "ServicePrincipal"
  lifecycle {
    precondition {
      condition     = var.eval_gate
      error_message = "the key desk keeps an audit object for every retrieval and refusal in the evidence container: set eval_gate (its immutability keeps them)."
    }
  }
}

resource "azurerm_container_app" "keydesk" {
  count                        = local.desk_on ? 1 : 0
  name                         = "${var.name}-keydesk"
  resource_group_name          = local.rg1
  container_app_environment_id = local.envs.edge.id
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = local.tags
  identity {
    type         = "UserAssigned"
    identity_ids = [local.ids["keydesk"].id]
  }
  registry {
    server   = data.azurerm_container_registry.this.login_server
    identity = local.ids["keydesk"].id
  }
  ingress {
    external_enabled = true
    target_port      = 8080
    transport        = "http"
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }
  template {
    min_replicas = var.key_desk.count
    max_replicas = max(var.key_desk.count, 1)
    container {
      name   = "keydesk"
      image  = var.images.door
      cpu    = var.key_desk.cpu
      memory = var.key_desk.memory
      dynamic "env" {
        for_each = {
          GATEWAY_ROLE     = "keydesk"
          GATEWAY_CLOUD    = "azure"
          AZURE_TENANT_ID  = local.tenant
          AZURE_CLIENT_ID  = local.ids["keydesk"].client_id
          KEYDESK_HOST     = "0.0.0.0"
          KEYDESK_PORT     = "8080"
          KEYDESK_ISSUERS  = jsonencode(local.desk_issuers)
          KEYDESK_MEMBERS  = jsonencode(local.desk_members)
          KEY_STORE        = "azure-key-vault"
          KEY_STORE_VAULT  = azurerm_key_vault.this["keys"].vault_uri
          KEY_STORE_PREFIX = var.name
          AUDIT_STORE      = "azure-blob"
          AUDIT_BUCKET     = "evidence"
          EVIDENCE_ACCOUNT = try(azurerm_storage_account.records["records"].name, "")
        }
        content {
          name  = env.key
          value = env.value
        }
      }
    }
  }
  lifecycle {
    precondition {
      condition     = var.eval_gate
      error_message = "the key desk keeps an audit object for every retrieval and refusal in the evidence container: set eval_gate (its immutability keeps them)."
    }
    precondition {
      condition     = length(local.desk_issuers) > 0
      error_message = "the key desk needs an identity issuer with a keydesk_audience in the catalogue's identity_issuers."
    }
  }
  depends_on = [time_sleep.grants]
}

resource "azurerm_container_app_custom_domain" "keydesk" {
  count                                    = local.desk_on ? 1 : 0
  name                                     = "keydesk.${var.domain}"
  container_app_id                         = azurerm_container_app.keydesk[0].id
  container_app_environment_certificate_id = azurerm_container_app_environment_certificate.this["edge"].id
  certificate_binding_type                 = "SniEnabled"
}

resource "azurerm_private_dns_a_record" "keydesk" {
  count               = local.desk_on ? 1 : 0
  name                = "keydesk"
  private_dns_zone_id = azurerm_private_dns_zone.this["door"].id
  ttl                 = 300
  records             = [local.envs.edge.static_ip_address]
}
