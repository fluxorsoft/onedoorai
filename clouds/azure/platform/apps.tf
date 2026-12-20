# Azure Container Apps: one or two private environments in region 1 (internal load balancer, no public address):
#   core  the door (door.<domain>), the admin service (reached by the runner only, by its app name), the key desk, the
#         developers' door, and the jobs: migrate (LiteLLM's schema, before a new door), the runner (the config and key
#         steps, the gate, dbinit, on demand) and its schedules (drift, budgets, the admin record)
#   edge  what must reach the internet: the dashboard with its sign-in, the key desk, and the jobs that fetch issuers'
#         keys or read Cost Management (jwks, pricecheck); made only when one of them is on
# Each app runs as its own managed identity (identity.tf), reads its secrets from Key Vault by reference and writes its
# logs to Log Analytics. An internal environment needs no public DNS check for a custom domain: door.<domain> is the
# door's own name, with the platform's own certificate, as on AWS.
locals {
  envs = merge({ for k, e in azurerm_container_app_environment.this : k => e },
  local.second_on ? { second = azurerm_container_app_environment.second[0] } : {})
  ids = { for k, i in azurerm_user_assigned_identity.this : k => i }
  common_env = {
    GATEWAY_CLOUD    = "azure"
    AZURE_TENANT_ID  = local.tenant
    REDIS_HOST       = azurerm_managed_redis.this.hostname
    REDIS_PORT       = "10000"
    REDIS_SSL        = "True"
    KEY_STORE        = "azure-key-vault"
    KEY_STORE_VAULT  = azurerm_key_vault.this["keys"].vault_uri
    KEY_STORE_PREFIX = var.name
  }
  door_config = ["--config", "/etc/litellm/config-azure.yaml", "--port", "8080", "--num_workers", "1"]
  door_switches = merge(
    length(local.gateway_settings) == 0 ? {} : { GATEWAY_SETTINGS = jsonencode(local.gateway_settings) },
    length(module.settings.tool_servers) > 0 ? merge({ MCP_ON = "1" }, var.check_tool_traffic ? { CHECK_TOOL_TRAFFIC = "1" } : {}) : {},
    length(module.settings.team_provider_tools) > 0 ? { PROVIDER_TOOLS = jsonencode(module.settings.team_provider_tools) } : {},
    local.capture_on ? { CAPTURE_TEAMS = jsonencode(sort(keys(module.settings.capture))), CAPTURE_FILE = "/words/words.jsonl" } : {},
    local.door_agents,
  )
  # both doors' settings (the apps' door, the developers' door), beyond their role
  door_env = merge(local.common_env, {
    DOOR_GUARDRAILS        = var.guardrails
    COST_SINK              = "postgres"
    AZURE_CLIENT_ID        = local.ids["door"].client_id
    AZURE_CREDENTIAL       = "ManagedIdentityCredential" # LiteLLM's Azure OpenAI token: the door's own identity
    AZURE_OPENAI_ENDPOINTS = jsonencode(local.openai_endpoints)
    }, local.door_switches, local.guardrail_on ? {
    AZURE_CONTENT_SAFETY_ENDPOINT = local.safety_endpoint
    AZURE_LANGUAGE_ENDPOINT       = local.safety_endpoint
    AZURE_CONTENT_SAFETY_RULE     = jsonencode({ injection = "MEDIUM_AND_ABOVE", harmful = "MEDIUM_AND_ABOVE", sensitive_data = true })
    AZURE_CONTENT_SAFETY_RULES    = jsonencode(local.team_rules)
  } : {})
  litellm_secrets = { DATABASE_URL = "database-url", LITELLM_MASTER_KEY = "master-key", LITELLM_SALT_KEY = "salt-key", REDIS_PASSWORD = "redis-password" }
  door_secrets    = merge(local.litellm_secrets, { COST_SINK_DSN = "usage-writer-dsn" })
  words_command   = ["/app/.venv/bin/python", "-m", "onedoorai.words", "ship"]
  words_env = local.capture_on ? {
    WORDS_ACCOUNT   = azurerm_storage_account.records["words"].name
    CAPTURE_FILE    = "/words/words.jsonl"
    AZURE_CLIENT_ID = local.ids["words"].client_id
    AZURE_TENANT_ID = local.tenant
    PYTHONPATH      = "/opt/onedoorai"
  } : {}
  lane_image = coalesce(var.canary_door, var.images.door) # the upgrade lane: the migration and the admin service first
  runner_env = merge(local.common_env, {
    MODE                          = "plan"
    STATE_BACKEND                 = "azurerm"
    STATE_ACCOUNT                 = var.state_account
    STATE_CONTAINER               = var.state_container
    AZURE_SUBSCRIPTION_ID         = var.subscription_id
    AZURE_CLIENT_ID               = local.ids["runner"].client_id
    ADMIN_URL                     = "http://${var.name}-admin"
    ADMIN_IDENTITY                = "none"
    TF_VAR_cloud                  = "azure"
    TF_VAR_azure_openai_endpoints = jsonencode(local.openai_endpoints)
    GATE_KEYS                     = "azure-key-vault"
    GATE_DOOR                     = "${local.door_url}/v1"
    LLM_CA_PEM                    = local.ca_pem
    }, var.eval_gate ? {
    EVIDENCE_STORE     = "azure-blob"
    EVIDENCE_ACCOUNT   = azurerm_storage_account.records["records"].name
    EVIDENCE_CONTAINER = "evidence"
    } : {}, var.audit_record ? {
    AUDIT_STORE      = "azure-blob"
    AUDIT_BUCKET     = "audit"
    EVIDENCE_ACCOUNT = azurerm_storage_account.records["records"].name
    } : {}, var.price_check ? {
    PRICE_CHECK_ABOVE         = tostring(var.price_check_above)
    AZURE_COST_SCOPE          = data.azurerm_resource_group.region1.id
    AZURE_OPENAI_RESOURCE_IDS = jsonencode([for a in azurerm_cognitive_account.openai : a.id])
  } : {}, local.agents_on ? { AGENTS_SECRET = local.agents_secret } : {})
  runner_secrets = { TF_VAR_master_key = "master-key", DATABASE_URL = "database-url", USAGE_WRITER_DSN = "usage-writer-dsn", USAGE_READER_DSN = "usage-reader-dsn" }
  schedules = merge(
    var.drift_check ? { drift = { mode = "plan", cron = "0 6 * * *", env = "core" } } : {},
    var.budget_alerts ? { budgets = { mode = "budgets", cron = "15 * * * *", env = "core" } } : {},
    var.audit_record ? { audit = { mode = "audit", cron = "30 5 * * *", env = "core" } } : {},
    # Mondays, after Cost Management has the last full week; from the edge (Cost Management has no private endpoint)
    var.price_check ? { pricecheck = { mode = "pricecheck", cron = "0 7 * * 1", env = "edge" } } : {},
    # agents by OIDC: the issuers' keys, hourly, for the door (which has no internet route)
    local.jwks_on ? { jwks = { mode = "jwks", cron = "5 * * * *", env = "edge" } } : {},
  )
}

resource "azurerm_log_analytics_workspace" "this" {
  name                = "${var.name}-logs"
  resource_group_name = local.rg1
  location            = var.region
  sku                 = "PerGB2018"
  retention_in_days   = max(var.log_days, 30)
  tags                = local.tags
}

resource "azurerm_container_app_environment" "this" {
  for_each                       = merge({ core = azurerm_subnet.core.id }, local.edge_on ? { edge = azurerm_subnet.edge.id } : {})
  name                           = "${var.name}-${each.key}"
  resource_group_name            = each.key == "edge" ? local.edge_group : local.rg1
  location                       = each.key == "edge" ? local.edge_where : var.region
  infrastructure_subnet_id       = each.value
  internal_load_balancer_enabled = true
  zone_redundancy_enabled        = each.key == "core" && var.zone_redundant
  public_network_access          = "Disabled"
  log_analytics_workspace_id     = azurerm_log_analytics_workspace.this.id
  logs_destination               = "log-analytics"
  tags                           = local.tags
  workload_profile {
    name                  = "Consumption"
    workload_profile_type = "Consumption"
  }
  depends_on = [azurerm_subnet_network_security_group_association.this]
}

# the door's certificate (door.<domain> and the other names), signed by the platform's own CA
resource "azurerm_container_app_environment_certificate" "this" {
  for_each                     = local.envs
  name                         = "${var.name}-door"
  container_app_environment_id = each.value.id
  certificate_blob_base64      = base64encode("${tls_locally_signed_cert.door.cert_pem}${tls_private_key.door.private_key_pem}")
  certificate_password         = ""
}

resource "azurerm_private_dns_a_record" "door" {
  name                = "door"
  private_dns_zone_id = azurerm_private_dns_zone.this["door"].id
  ttl                 = 60 # the watcher's failover takes effect within a minute
  records             = [azurerm_container_app_environment.this["core"].static_ip_address]
  tags                = local.tags
  lifecycle {
    ignore_changes = [records] # region 2's watcher points it at the region whose door answers
  }
}

# ---- the door ---------------------------------------------------------------------------------------------------------------
# one door per region: region 1's (primary) and, with second_region, region 2's (second.tf: its network, Redis, watcher)
locals {
  doors = merge({ primary = { env = "core", rg = local.rg1, redis = azurerm_managed_redis.this.hostname, redis_secret = "redis-password" } },
  local.second_on ? { second = { env = "second", rg = local.rg2, redis = azurerm_managed_redis.second[0].hostname, redis_secret = "redis2-password" } } : {})
}

resource "azurerm_container_app" "door" {
  for_each                     = local.doors
  name                         = "${var.name}-door"
  resource_group_name          = each.value.rg
  container_app_environment_id = local.envs[each.value.env].id
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = local.tags
  identity {
    type         = "UserAssigned"
    identity_ids = concat([local.ids["door"].id], local.capture_on ? [local.ids["words"].id] : [])
  }
  registry {
    server   = data.azurerm_container_registry.this.login_server
    identity = local.ids["door"].id
  }
  dynamic "secret" {
    for_each = merge(local.door_secrets, { REDIS_PASSWORD = each.value.redis_secret })
    content {
      name                = secret.value
      key_vault_secret_id = local.secret_ids[secret.value]
      identity            = local.ids["door"].id
    }
  }
  ingress {
    external_enabled           = true # inside the networks only: the environment has no public address
    target_port                = 8080
    transport                  = "http"
    allow_insecure_connections = false
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }
  template {
    min_replicas = each.key == "primary" ? var.door_count : try(var.second_region.door_count, 2)
    max_replicas = max(each.key == "primary" ? var.door_count : try(var.second_region.door_count, 2), 2)
    container {
      name   = "door"
      image  = each.key == "second" ? local.lane_image : var.images.door # the upgrade lane: region 2 first
      cpu    = var.door_cpu
      memory = var.door_memory
      args   = local.door_config
      dynamic "env" {
        for_each = merge({ GATEWAY_ROLE = "gateway" }, local.door_env, { REDIS_HOST = each.value.redis })
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = merge(local.door_secrets, { REDIS_PASSWORD = each.value.redis_secret })
        content {
          name        = env.key
          secret_name = env.value
        }
      }
      liveness_probe {
        transport        = "HTTP"
        port             = 8080
        path             = "/health/liveliness"
        initial_delay    = 30
        interval_seconds = 30
      }
      readiness_probe {
        transport        = "HTTP"
        port             = 8080
        path             = "/health/readiness"
        interval_seconds = 15
      }
      dynamic "volume_mounts" {
        for_each = local.capture_on ? [1] : []
        content {
          name = "words"
          path = "/words"
        }
      }
    }
    # with capture: the words sidecar ships the door's words file to the teams' containers (onedoorai.words)
    dynamic "container" {
      for_each = local.capture_on ? [1] : []
      content {
        name    = "words"
        image   = each.key == "second" ? local.lane_image : var.images.door
        cpu     = 0.25
        memory  = "0.5Gi"
        command = local.words_command
        dynamic "env" {
          for_each = local.words_env
          content {
            name  = env.key
            value = env.value
          }
        }
        volume_mounts {
          name = "words"
          path = "/words"
        }
      }
    }
    dynamic "volume" {
      for_each = local.capture_on ? [1] : []
      content {
        name         = "words"
        storage_type = "EmptyDir"
      }
    }
  }
  depends_on = [time_sleep.grants, azurerm_private_endpoint.this, azurerm_private_endpoint.second]
}

resource "azurerm_container_app_custom_domain" "door" {
  for_each                                 = local.doors
  name                                     = "door.${var.domain}"
  container_app_id                         = azurerm_container_app.door[each.key].id
  container_app_environment_certificate_id = azurerm_container_app_environment_certificate.this[each.value.env].id
  certificate_binding_type                 = "SniEnabled"
}

# ---- the admin service: the runner's way to LiteLLM's admin API, inside the environment only ----------------------------------
resource "azurerm_container_app" "admin" {
  name                         = "${var.name}-admin"
  resource_group_name          = local.rg1
  container_app_environment_id = local.envs.core.id
  revision_mode                = "Single"
  workload_profile_name        = "Consumption"
  tags                         = local.tags
  identity {
    type         = "UserAssigned"
    identity_ids = [local.ids["admin"].id]
  }
  registry {
    server   = data.azurerm_container_registry.this.login_server
    identity = local.ids["admin"].id
  }
  dynamic "secret" {
    for_each = local.litellm_secrets
    content {
      name                = secret.value
      key_vault_secret_id = local.secret_ids[secret.value]
      identity            = local.ids["admin"].id
    }
  }
  ingress {
    external_enabled           = false # the environment's own apps and jobs only
    target_port                = 8080
    transport                  = "http"
    allow_insecure_connections = true # plain HTTP inside the environment, as on AWS (admin.svc:8080)
    traffic_weight {
      latest_revision = true
      percentage      = 100
    }
  }
  template {
    min_replicas = 1
    max_replicas = 1
    container {
      name   = "admin"
      image  = local.lane_image
      cpu    = 0.5
      memory = "1Gi"
      args   = local.door_config
      dynamic "env" {
        for_each = merge(local.common_env, { GATEWAY_ROLE = "admin", AZURE_CLIENT_ID = local.ids["admin"].client_id })
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = local.litellm_secrets
        content {
          name        = env.key
          secret_name = env.value
        }
      }
    }
  }
  depends_on = [time_sleep.grants, azurerm_private_endpoint.this]
}

# ---- jobs: the migration and the runner, on demand; the runner's schedules -------------------------------------------------------
resource "azurerm_container_app_job" "migrate" {
  name                         = "${var.name}-migrate"
  resource_group_name          = local.rg1
  location                     = var.region
  container_app_environment_id = local.envs.core.id
  workload_profile_name        = "Consumption"
  replica_timeout_in_seconds   = 1800
  replica_retry_limit          = 0
  tags                         = local.tags
  manual_trigger_config {
    parallelism              = 1
    replica_completion_count = 1
  }
  identity {
    type         = "UserAssigned"
    identity_ids = [local.ids["admin"].id]
  }
  registry {
    server   = data.azurerm_container_registry.this.login_server
    identity = local.ids["admin"].id
  }
  secret {
    name                = "database-url"
    key_vault_secret_id = local.secret_ids["database-url"]
    identity            = local.ids["admin"].id
  }
  template {
    container {
      name    = "migrate"
      image   = local.lane_image
      cpu     = 1 # as the other editions' migrate job: less was killed for memory
      memory  = "2Gi"
      command = ["/app/.venv/bin/python", "/app/litellm/proxy/prisma_migration.py"]
      env {
        name  = "DISABLE_SCHEMA_UPDATE"
        value = "false"
      }
      env {
        name        = "DATABASE_URL"
        secret_name = "database-url"
      }
    }
  }
  depends_on = [time_sleep.grants]
}

resource "azurerm_container_app_job" "runner" {
  for_each                     = merge({ runner = { mode = "plan", env = "core", cron = null } }, local.schedules)
  name                         = each.key == "runner" ? "${var.name}-runner" : "${var.name}-${each.key}"
  resource_group_name          = each.value.env == "edge" ? local.edge_group : local.rg1
  location                     = each.value.env == "edge" ? local.edge_where : var.region
  container_app_environment_id = local.envs[each.value.env].id
  workload_profile_name        = "Consumption"
  replica_timeout_in_seconds   = 3600
  replica_retry_limit          = 0
  tags                         = local.tags
  dynamic "manual_trigger_config" {
    for_each = each.value.cron == null ? [1] : []
    content {
      parallelism              = 1
      replica_completion_count = 1
    }
  }
  dynamic "schedule_trigger_config" {
    for_each = each.value.cron == null ? [] : [1]
    content {
      cron_expression          = each.value.cron
      parallelism              = 1
      replica_completion_count = 1
    }
  }
  identity {
    type         = "UserAssigned"
    identity_ids = [local.ids["runner"].id]
  }
  registry {
    server   = data.azurerm_container_registry.this.login_server
    identity = local.ids["runner"].id
  }
  dynamic "secret" {
    for_each = local.runner_secrets
    content {
      name                = secret.value
      key_vault_secret_id = local.secret_ids[secret.value]
      identity            = local.ids["runner"].id
    }
  }
  template {
    container {
      name   = "runner"
      image  = var.images.runner
      cpu    = 1
      memory = "2Gi"
      dynamic "env" {
        for_each = merge(local.runner_env, { MODE = each.value.mode }, each.key == "jwks" ? local.jwks_job_env : {})
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = local.runner_secrets
        content {
          name        = env.key
          secret_name = env.value
        }
      }
    }
  }
  depends_on = [time_sleep.grants, azurerm_private_endpoint.this]
}
