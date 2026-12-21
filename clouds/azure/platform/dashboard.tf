# ---- the dashboard (dashboard): read-only, behind a sign-in proxy ------------------------------------------------------
# Off unless `dashboard` is set: nothing here exists then. Two container apps, as on AWS:
#   signin     oauth2-proxy (the same proxy as the open edition) at dashboard.<domain>, in the edge environment: it signs
#              people in with Entra ID (or another OIDC provider), so it must reach the provider (the NAT gateway). It
#              holds the OIDC client secret and a cookie secret, nothing else.
#   dashboard  the OneDoorAI dashboard, in the core environment with the door (no internet route). Its ingress takes
#              the edge subnet only (the sign-in proxy), and it reads: the usage records (the read-only database user)
#              and the evidence container (Storage Blob Data Reader). No LiteLLM key, no master key, no admin service.
# The settings and their Git history are baked into the dashboard's image at deploy time (deploy.sh, DASHBOARD=on).
variable "dashboard" {
  type = object({
    oidc_issuer   = string                    # e.g. https://login.microsoftonline.com/<tenant>/v2.0
    client_id     = string                    # the app registration made for the dashboard (setup)
    email_domains = list(string)              # who may sign in, by e-mail domain (narrow it further at the provider: an Entra group)
    allowed_group = optional(string)          # an Entra group's object ID: only its members get in (oauth2-proxy's allowed groups)
    email_claim   = optional(string, "email") # the claim checked against email_domains; Entra: preferred_username (users without a mailbox have no email claim)
    cpu           = optional(number, 0.5)
    memory        = optional(string, "1Gi")
    days          = optional(number, 90)
  })
  default     = null
  description = "The read-only dashboard behind oauth2-proxy at dashboard.<domain>. Needs images.dashboard and images.signin, and the OIDC client's secret in the platform vault as dashboard-client-secret (deploy.sh with DASHBOARD=on puts it there)."
  validation {
    condition     = var.dashboard == null || try(length(var.dashboard.email_domains) > 0 && startswith(var.dashboard.oidc_issuer, "https://") && var.dashboard.days >= 1, false)
    error_message = "dashboard needs an https oidc_issuer, at least one e-mail domain, and days of 1 or more."
  }
}

ephemeral "random_password" "cookie" {
  length  = 32 # oauth2-proxy takes a 32-byte cookie secret as it is
  special = false
}

locals {
  dash_on = var.dashboard != null
}

# the cookie secret, made here (write-only)
resource "azurerm_key_vault_secret" "cookie" {
  count            = local.dash_on ? 1 : 0
  name             = "dashboard-cookie-secret"
  key_vault_id     = azurerm_key_vault.this["platform"].id
  value_wo         = ephemeral.random_password.cookie.result
  value_wo_version = 1
  depends_on       = [time_sleep.vault_rights]
}

# the OIDC client's secret: made here with a placeholder (write-only, never replaced by Terraform); deploy.sh puts the
# real value in as a new version (DASHBOARD_CLIENT_SECRET) and restarts the sign-in proxy, so it is never in a plan or state
resource "azurerm_key_vault_secret" "client" {
  count            = local.dash_on ? 1 : 0
  name             = "dashboard-client-secret"
  key_vault_id     = azurerm_key_vault.this["platform"].id
  value_wo         = "unset"
  value_wo_version = 1
  depends_on       = [time_sleep.vault_rights]
  lifecycle {
    ignore_changes = [content_type, tags, not_before_date, expiration_date]
  }
}

# the core environment's own names (<app>.<default domain>), resolved inside the networks: the proxy's way to the dashboard
resource "azurerm_private_dns_zone" "core_env" {
  count               = local.dash_on ? 1 : 0
  name                = local.envs.core.default_domain
  resource_group_name = local.rgs
  tags                = local.tags
}

resource "azurerm_private_dns_a_record" "core_env" {
  count               = local.dash_on ? 1 : 0
  name                = "*"
  private_dns_zone_id = azurerm_private_dns_zone.core_env[0].id
  ttl                 = 300
  records             = [local.envs.core.static_ip_address]
}

resource "azurerm_private_dns_zone_virtual_network_link" "core_env" {
  count               = local.dash_on ? 1 : 0
  name                = "${var.name}-region1"
  private_dns_zone_id = azurerm_private_dns_zone.core_env[0].id
  virtual_network_id  = azurerm_virtual_network.this.id
}

# edge_region: the sign-in proxy runs in the edge's own network, which must resolve the dashboard's name as well
resource "azurerm_private_dns_zone_virtual_network_link" "core_env_edge" {
  count               = local.dash_on && local.edge_away ? 1 : 0
  name                = "${var.name}-edge"
  private_dns_zone_id = azurerm_private_dns_zone.core_env[0].id
  virtual_network_id  = azurerm_virtual_network.edge[0].id
}

resource "azurerm_container_app" "dashboard" {
  count                        = local.dash_on ? 1 : 0
  name                         = "${var.name}-dashboard"
  resource_group_name          = local.rg1
  container_app_environment_id = local.envs.core.id
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = local.tags
  identity {
    type         = "UserAssigned"
    identity_ids = [local.ids["dashboard"].id]
  }
  registry {
    server   = data.azurerm_container_registry.this.login_server
    identity = local.ids["dashboard"].id
  }
  secret {
    name                = "usage-reader-dsn"
    key_vault_secret_id = local.secret_ids["usage-reader-dsn"]
    identity            = local.ids["dashboard"].id
  }
  ingress {
    external_enabled = true
    target_port      = 8080
    transport        = "http"
    # the sign-in proxy only: its subnet, checked by the ingress on the real source address
    ip_security_restriction {
      name             = "signin"
      action           = "Allow"
      ip_address_range = azurerm_subnet.edge.address_prefixes[0]
    }
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }
  template {
    min_replicas = 1
    max_replicas = 1
    container {
      name   = "dashboard"
      image  = var.images.dashboard
      cpu    = var.dashboard.cpu
      memory = var.dashboard.memory
      dynamic "env" {
        for_each = {
          GATEWAY_CLOUD  = "azure"
          DASHBOARD_AUTH = "proxy"
          # the ingress is the dashboard's peer: Container Apps' own envoy, from the range Azure reserves for it in a
          # workload-profile environment (100.100.0.0/17; seen live as 100.100.0.25), never the core subnet. The ingress
          # takes the sign-in proxy's subnet only (ip_security_restriction), so only the proxy's requests reach it.
          DASHBOARD_PROXY_FROM = "100.100.0.0/17"
          DASHBOARD_DAYS       = tostring(var.dashboard.days)
          COST_SINK            = "postgres"
          AZURE_TENANT_ID      = local.tenant
          AZURE_CLIENT_ID      = local.ids["dashboard"].client_id
          EVIDENCE_STORE       = "azure-blob"
          EVIDENCE_ACCOUNT     = try(azurerm_storage_account.records["records"].name, "")
          EVIDENCE_CONTAINER   = "evidence"
        }
        content {
          name  = env.key
          value = env.value
        }
      }
      env {
        name        = "COST_SINK_DSN"
        secret_name = "usage-reader-dsn"
      }
    }
  }
  lifecycle {
    precondition {
      condition     = try(var.images.dashboard, null) != null && try(var.images.signin, null) != null
      error_message = "dashboard needs its images: images.dashboard and images.signin (deploy.sh with DASHBOARD=on)."
    }
  }
  depends_on = [time_sleep.grants]
}

resource "azurerm_container_app" "signin" {
  count                        = local.dash_on ? 1 : 0
  name                         = "${var.name}-signin"
  resource_group_name          = local.rg1
  container_app_environment_id = local.envs.edge.id
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = local.tags
  identity {
    type         = "UserAssigned"
    identity_ids = [local.ids["dashboard"].id]
  }
  registry {
    server   = data.azurerm_container_registry.this.login_server
    identity = local.ids["dashboard"].id
  }
  secret {
    name                = "client-secret"
    key_vault_secret_id = azurerm_key_vault_secret.client[0].versionless_id
    identity            = local.ids["dashboard"].id
  }
  secret {
    name                = "cookie-secret"
    key_vault_secret_id = azurerm_key_vault_secret.cookie[0].versionless_id
    identity            = local.ids["dashboard"].id
  }
  ingress {
    external_enabled = true
    target_port      = 4180
    transport        = "http"
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }
  template {
    min_replicas = 1
    max_replicas = 1
    container {
      name   = "signin"
      image  = var.images.signin
      cpu    = 0.25
      memory = "0.5Gi"
      dynamic "env" {
        for_each = merge({
          OAUTH2_PROXY_PROVIDER             = "oidc"
          OAUTH2_PROXY_OIDC_ISSUER_URL      = var.dashboard.oidc_issuer
          OAUTH2_PROXY_CLIENT_ID            = var.dashboard.client_id
          OAUTH2_PROXY_EMAIL_DOMAINS        = join(",", var.dashboard.email_domains)
          OAUTH2_PROXY_HTTP_ADDRESS         = "0.0.0.0:4180"
          OAUTH2_PROXY_REDIRECT_URL         = "https://dashboard.${var.domain}/oauth2/callback"
          OAUTH2_PROXY_UPSTREAMS            = "https://${azurerm_container_app.dashboard[0].ingress[0].fqdn}"
          OAUTH2_PROXY_PASS_USER_HEADERS    = "true"
          OAUTH2_PROXY_COOKIE_SECURE        = "true"
          OAUTH2_PROXY_REVERSE_PROXY        = "true"
          OAUTH2_PROXY_PASS_HOST_HEADER     = "false" # Container Apps routes by host: the dashboard's own name, not dashboard.<domain>
          OAUTH2_PROXY_SKIP_PROVIDER_BUTTON = "true"
          OAUTH2_PROXY_SCOPE                = "openid email profile"
          OAUTH2_PROXY_OIDC_EMAIL_CLAIM     = var.dashboard.email_claim
          }, try(var.dashboard.allowed_group, null) == null ? {} : {
          OAUTH2_PROXY_ALLOWED_GROUPS    = var.dashboard.allowed_group
          OAUTH2_PROXY_OIDC_GROUPS_CLAIM = "groups"
        })
        content {
          name  = env.key
          value = env.value
        }
      }
      env {
        name        = "OAUTH2_PROXY_CLIENT_SECRET"
        secret_name = "client-secret"
      }
      env {
        name        = "OAUTH2_PROXY_COOKIE_SECRET"
        secret_name = "cookie-secret"
      }
    }
  }
  depends_on = [time_sleep.grants]
}

resource "azurerm_container_app_custom_domain" "signin" {
  count                                    = local.dash_on ? 1 : 0
  name                                     = "dashboard.${var.domain}"
  container_app_id                         = azurerm_container_app.signin[0].id
  container_app_environment_certificate_id = azurerm_container_app_environment_certificate.this["edge"].id
  certificate_binding_type                 = "SniEnabled"
}

resource "azurerm_private_dns_a_record" "dashboard" {
  count               = local.dash_on ? 1 : 0
  name                = "dashboard"
  private_dns_zone_id = azurerm_private_dns_zone.this["door"].id
  ttl                 = 300
  records             = [local.envs.edge.static_ip_address]
}
