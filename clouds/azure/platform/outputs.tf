output "door_url" {
  value       = "${local.door_url}/v1"
  description = "What apps call (inside the networks, or from the ranges in app_cidrs through the customer's own networking)"
}

output "door_ca_pem" {
  value       = local.ca_pem
  description = "The certificate authority apps trust for the door (LLM_CA_PEM)"
}

output "door_ip" {
  value       = local.envs.core.static_ip_address
  description = "Region 1's environment address (door.<domain> in the private zone)"
}

output "resource_groups" {
  value = { shared = local.rgs, region1 = local.rg1, region2 = local.rg2 }
}

output "environment" { value = local.envs.core.name }
output "log_workspace" { value = azurerm_log_analytics_workspace.this.workspace_id }
output "platform_vault" { value = azurerm_key_vault.this["platform"].name }
output "runner_job" { value = azurerm_container_app_job.runner["runner"].name }
output "migrate_job" { value = azurerm_container_app_job.migrate.name }
output "door_app" { value = azurerm_container_app.door["primary"].name }
output "admin_app" { value = azurerm_container_app.admin.name }
output "vaults" {
  value = { platform = azurerm_key_vault.this["platform"].name, keys = azurerm_key_vault.this["keys"].name }
}

output "teams" {
  value       = { for t, m in module.team : t => { app_role = m.app_role, app_client_id = m.app_client_id, key_secret = m.key_secret } }
  description = "Each team's app identity and the secret it reads its key from (the current version only)"
}

output "records_account" { value = try(azurerm_storage_account.records["records"].name, null) }
output "words_account" { value = try(azurerm_storage_account.records["words"].name, null) }
output "openai_endpoints" { value = local.openai_endpoints }

output "images" {
  value       = var.images
  description = "The images this platform runs (deploy.sh reuses them for a platform-only apply or a destroy)"
}
