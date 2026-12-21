# The developers' door (developer_door), as on Google Cloud and AWS: the same image, settings and identity as the door,
# run as GATEWAY_ROLE=developer at developers.<domain>. It speaks what coding tools send (the Responses API, the Gemini
# API), takes a person's own key only, checks questions whole and does not hold answers back. Usage records say door
# "developers". Off unless developer_door is set.
variable "developer_door" {
  type = object({
    count = optional(number, 1)
  })
  default     = null
  description = "The developers' door at developers.<domain> for coding tools (Codex CLI, Gemini CLI) with people's own keys"
}

locals {
  dev_on = var.developer_door != null
}

resource "azurerm_container_app" "developer" {
  count                        = local.dev_on ? 1 : 0
  name                         = "${var.name}-developer"
  resource_group_name          = local.rg1
  container_app_environment_id = local.envs.core.id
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
    for_each = local.door_secrets
    content {
      name                = secret.value
      key_vault_secret_id = local.secret_ids[secret.value]
      identity            = local.ids["door"].id
    }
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
    min_replicas = var.developer_door.count
    max_replicas = max(var.developer_door.count, 1)
    container {
      name   = "door"
      image  = var.images.door
      cpu    = var.door_cpu
      memory = var.door_memory
      args   = local.door_config
      dynamic "env" {
        for_each = merge({ GATEWAY_ROLE = "developer", GATEWAY_DOOR = "developers" }, local.door_env)
        content {
          name  = env.key
          value = env.value
        }
      }
      dynamic "env" {
        for_each = local.door_secrets
        content {
          name        = env.key
          secret_name = env.value
        }
      }
      dynamic "volume_mounts" {
        for_each = local.capture_on ? [1] : []
        content {
          name = "words"
          path = "/words"
        }
      }
    }
    # with capture: the same words sidecar as the apps' door (apps.tf)
    dynamic "container" {
      for_each = local.capture_on ? [1] : []
      content {
        name    = "words"
        image   = var.images.door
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
  depends_on = [time_sleep.grants]
}

resource "azurerm_container_app_custom_domain" "developer" {
  count                                    = local.dev_on ? 1 : 0
  name                                     = "developers.${var.domain}"
  container_app_id                         = azurerm_container_app.developer[0].id
  container_app_environment_certificate_id = azurerm_container_app_environment_certificate.this["core"].id
  certificate_binding_type                 = "SniEnabled"
}

resource "azurerm_private_dns_a_record" "developer" {
  count               = local.dev_on ? 1 : 0
  name                = "developers"
  private_dns_zone_id = azurerm_private_dns_zone.this["door"].id
  ttl                 = 300
  records             = [local.envs.core.static_ip_address]
}
