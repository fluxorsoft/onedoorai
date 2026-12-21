# The Azure edition's platform, planned offline with a mock azurerm provider: what each switch adds, what is refused,
# and the guarantees (no internet route from the door's subnet, the doors' Azure OpenAI sign-in by identity only, a
# team's key read by its own app only, region 2's failover).
mock_provider "azurerm" {
  mock_data "azurerm_client_config" {
    defaults = { tenant_id = "00000000-0000-0000-0000-000000000001", object_id = "00000000-0000-0000-0000-000000000002" }
  }
  mock_data "azurerm_resource_group" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-mock", location = "swedencentral" }
  }
  mock_data "azurerm_container_registry" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-shared/providers/Microsoft.ContainerRegistry/registries/onedoorairegistry", login_server = "onedoorairegistry.azurecr.io", sku = "Premium" }
  }
  mock_data "azurerm_storage_account" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-shared/providers/Microsoft.Storage/storageAccounts/onedoorstate" }
  }
  mock_resource "azurerm_user_assigned_identity" {
    defaults = {
      id           = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-region1/providers/Microsoft.ManagedIdentity/userAssignedIdentities/mock"
      principal_id = "00000000-0000-0000-0000-00000000000a"
      client_id    = "00000000-0000-0000-0000-00000000000b"
    }
  }
  mock_resource "azurerm_container_app_environment" {
    defaults = {
      id                = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-region1/providers/Microsoft.App/managedEnvironments/mock"
      static_ip_address = "10.90.0.10"
      default_domain    = "mock.swedencentral.azurecontainerapps.io"
    }
  }
  mock_resource "azurerm_container_app" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-region1/providers/Microsoft.App/containerApps/mock" }
  }
  mock_resource "azurerm_container_app_environment_certificate" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-region1/providers/Microsoft.App/managedEnvironments/mock/certificates/mock" }
  }
  mock_resource "azurerm_key_vault" {
    defaults = {
      id        = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-shared/providers/Microsoft.KeyVault/vaults/mock"
      vault_uri = "https://mock.vault.azure.net/"
    }
  }
  mock_resource "azurerm_key_vault_secret" {
    defaults = {
      id                      = "https://mock.vault.azure.net/secrets/mock/0123456789abcdef0123456789abcdef"
      versionless_id          = "https://mock.vault.azure.net/secrets/mock"
      resource_versionless_id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-shared/providers/Microsoft.KeyVault/vaults/mock/secrets/mock"
    }
  }
  mock_resource "azurerm_private_dns_zone" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-shared/providers/Microsoft.Network/privateDnsZones/example.internal" }
  }
  mock_resource "azurerm_virtual_network" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-region1/providers/Microsoft.Network/virtualNetworks/mock" }
  }
  mock_resource "azurerm_subnet" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-region1/providers/Microsoft.Network/virtualNetworks/mock/subnets/mock" }
  }
  mock_resource "azurerm_storage_account" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-shared/providers/Microsoft.Storage/storageAccounts/mock" }
  }
  mock_resource "azurerm_storage_container" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-shared/providers/Microsoft.Storage/storageAccounts/mock/blobServices/default/containers/mock" }
  }
  mock_resource "azurerm_postgresql_flexible_server" {
    defaults = {
      id   = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-region1/providers/Microsoft.DBforPostgreSQL/flexibleServers/mock"
      fqdn = "mock.postgres.database.azure.com"
    }
  }
  mock_resource "azurerm_managed_redis" {
    defaults = {
      id       = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-region1/providers/Microsoft.Cache/redisEnterprise/mock"
      hostname = "mock.swedencentral.redis.azure.net"
    }
  }
  mock_resource "azurerm_cognitive_account" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-region1/providers/Microsoft.CognitiveServices/accounts/mock" }
  }
  mock_resource "azurerm_log_analytics_workspace" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-region1/providers/Microsoft.OperationalInsights/workspaces/mock" }
  }
  mock_resource "azurerm_network_security_group" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-region1/providers/Microsoft.Network/networkSecurityGroups/mock" }
  }
  mock_resource "azurerm_monitor_action_group" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-region1/providers/Microsoft.Insights/actionGroups/mock" }
  }
  mock_resource "azurerm_container_app_job" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-region1/providers/Microsoft.App/jobs/mock" }
  }
  mock_resource "azurerm_public_ip" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-region1/providers/Microsoft.Network/publicIPAddresses/mock" }
  }
  mock_resource "azurerm_nat_gateway" {
    defaults = { id = "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/onedoorai-region1/providers/Microsoft.Network/natGateways/mock" }
  }
}

variables {
  subscription_id = "00000000-0000-0000-0000-000000000000"
  settings_dir    = "../../../core/settings/testdata/azure"
  domain          = "example.internal"
  registry        = "onedoorairegistry"
  state_account   = "onedoorstate"
  openai_regions  = ["swedencentral", "northeurope"]
  models = {
    "gpt-4o-mini" = { model = "gpt-4o-mini", version = "2024-07-18" }
    "nano"        = { model = "gpt-4.1-nano", version = "2025-04-14" }
  }
  images = {
    door   = "onedoorairegistry.azurecr.io/onedoorai/door@sha256:1111111111111111111111111111111111111111111111111111111111111111"
    runner = "onedoorairegistry.azurecr.io/onedoorai/runner@sha256:2222222222222222222222222222222222222222222222222222222222222222"
  }
  deletion_protection = false
}

run "the_defaults" {
  command = apply
  assert {
    condition     = length(azurerm_cognitive_account.openai) == 2 && alltrue([for a in azurerm_cognitive_account.openai : !a.local_auth_enabled && !a.public_network_access_enabled])
    error_message = "one Azure OpenAI resource per model region, signed into by identity only, with no public access"
  }
  assert {
    condition     = length(azurerm_cognitive_deployment.this) == 4 && alltrue([for d in azurerm_cognitive_deployment.this : d.version_upgrade_option == "NoAutoUpgrade"])
    error_message = "each model deployed in each region, never upgraded by Azure (a new version goes through the gate)"
  }
  assert {
    condition     = one([for r in azurerm_network_security_group.core.security_rule : r if r.name == "no-internet"]).access == "Deny"
    error_message = "the door's subnet has no internet route"
  }
  assert {
    condition     = azurerm_container_app_environment.this["core"].internal_load_balancer_enabled && azurerm_container_app_environment.this["core"].public_network_access == "Disabled"
    error_message = "the door's environment is private"
  }
  assert {
    condition = (
      one([for e in azurerm_container_app.door["primary"].template[0].container[0].env : e.value if e.name == "AZURE_CREDENTIAL"]) == "ManagedIdentityCredential"
      && length([for e in azurerm_container_app.door["primary"].template[0].container[0].env : e if can(regex("API_KEY", e.name))]) == 0
    )
    error_message = "the door signs into Azure OpenAI with its own identity; no API key anywhere"
  }
  assert {
    condition     = length(azurerm_container_app.door) == 1 && length(azurerm_virtual_network.second) == 0 && length(azurerm_container_app_job.watch) == 0
    error_message = "one region unless second_region is set"
  }
  assert {
    condition     = length(module.team) == 1 && alltrue([for t, m in module.team : contains(m.secrets, "llm-gateway-key")])
    error_message = "each Azure team gets its key secrets"
  }
  assert {
    condition     = length(azurerm_container_app.dashboard) == 0 && length(azurerm_container_app.signin) == 0 && length(azurerm_nat_gateway.this) == 0
    error_message = "no dashboard, and no internet way out, unless asked"
  }
  assert {
    condition     = keys(azurerm_container_app_environment.this) == ["core"]
    error_message = "no edge environment when nothing must reach the internet (environments count against a quota)"
  }
  assert {
    condition     = length(azurerm_cognitive_account.safety) == 0
    error_message = "Azure AI Content Safety is off unless the door's guardrails name it"
  }
}

run "content_safety_when_chosen" {
  command = apply
  variables {
    guardrails = "rules,azure-content-safety"
  }
  assert {
    condition     = length(azurerm_cognitive_account.safety) == 1 && !azurerm_cognitive_account.safety[0].local_auth_enabled
    error_message = "one AI Services resource for Content Safety and Language, identity only"
  }
  assert {
    condition     = contains([for e in azurerm_container_app.door["primary"].template[0].container[0].env : e.name], "AZURE_CONTENT_SAFETY_ENDPOINT")
    error_message = "the door is told where Content Safety is"
  }
}

run "the_eval_gate_adds_its_evidence_container_locked" {
  command = apply
  variables {
    eval_gate    = true
    lock_records = true
  }
  assert {
    condition     = contains(keys(azurerm_storage_container.records), "evidence") && azurerm_storage_container_immutability_policy.records["evidence"].locked
    error_message = "the evidence container is write-once and locked"
  }
  assert {
    condition     = azurerm_storage_account.records["records"].public_network_access == "Enabled" && !azurerm_storage_account.records["records"].shared_access_key_enabled
    error_message = "the records are reached by identity from anywhere (the gate workflow), with no shared keys, as S3 and GCS"
  }
  assert {
    condition     = one([for e in azurerm_container_app_job.runner["runner"].template[0].container[0].env : e.value if e.name == "EVIDENCE_STORE"]) == "azure-blob"
    error_message = "the gate writes its evidence to Blob"
  }
}

run "every_switch_off_adds_nothing" {
  command = plan
  variables {
    drift_check   = false
    budget_alerts = false
    audit_record  = false
    price_check   = false
  }
  assert {
    condition     = keys(azurerm_container_app_job.runner) == ["runner"] && length(azurerm_monitor_scheduled_query_rules_alert_v2.this) == 0
    error_message = "no schedules and no log alerts with every switch off"
  }
}

run "images_not_pinned_by_digest_are_refused" {
  command = plan
  variables {
    images = { door = "onedoorairegistry.azurecr.io/onedoorai/door:latest", runner = "onedoorairegistry.azurecr.io/onedoorai/runner:latest" }
  }
  expect_failures = [var.images]
}

run "the_dashboard_behind_its_sign_in_proxy" {
  command = apply
  variables {
    images = {
      door      = "onedoorairegistry.azurecr.io/onedoorai/door@sha256:1111111111111111111111111111111111111111111111111111111111111111"
      runner    = "onedoorairegistry.azurecr.io/onedoorai/runner@sha256:2222222222222222222222222222222222222222222222222222222222222222"
      dashboard = "onedoorairegistry.azurecr.io/onedoorai/dashboard@sha256:3333333333333333333333333333333333333333333333333333333333333333"
      signin    = "onedoorairegistry.azurecr.io/onedoorai/signin@sha256:4444444444444444444444444444444444444444444444444444444444444444"
    }
    dashboard = { oidc_issuer = "https://login.microsoftonline.com/00000000-0000-0000-0000-000000000001/v2.0", client_id = "00000000-0000-0000-0000-0000000000cc", email_domains = ["example.com"] }
  }
  assert {
    condition     = azurerm_container_app.signin[0].container_app_environment_id == azurerm_container_app_environment.this["edge"].id && azurerm_container_app.dashboard[0].container_app_environment_id == azurerm_container_app_environment.this["core"].id
    error_message = "the sign-in proxy in the edge environment (it reaches the provider), the dashboard beside the door"
  }
  assert {
    condition     = contains([for e in azurerm_container_app.signin[0].template[0].container[0].env : "${e.name}=${e.value}" if e.value != null], "OAUTH2_PROXY_OIDC_EMAIL_CLAIM=email")
    error_message = "the sign-in proxy checks the email claim unless told otherwise"
  }
  assert {
    condition     = contains([for e in azurerm_container_app.signin[0].template[0].container[0].env : "${e.name}=${e.value}" if e.value != null], "OAUTH2_PROXY_PASS_HOST_HEADER=false")
    error_message = "the proxy calls the dashboard by the dashboard's own name (Container Apps routes by host)"
  }
  assert {
    condition     = contains([for e in azurerm_container_app.dashboard[0].template[0].container[0].env : "${e.name}=${e.value}" if e.value != null], "DASHBOARD_PROXY_FROM=100.100.0.0/17")
    error_message = "the dashboard trusts its ingress (Container Apps' envoy range), not the core subnet"
  }
  assert {
    condition     = azurerm_container_app.dashboard[0].ingress[0].ip_security_restriction[0].ip_address_range == azurerm_subnet.edge.address_prefixes[0]
    error_message = "the dashboard takes the sign-in proxy's subnet only"
  }
  assert {
    condition     = length(azurerm_nat_gateway.this) == 1 && keys(azurerm_container_app_environment.this) == ["core", "edge"]
    error_message = "the edge environment and its subnet's way out for the sign-in"
  }
}

run "the_edge_in_its_own_region" {
  command = apply
  variables {
    images = {
      door      = "onedoorairegistry.azurecr.io/onedoorai/door@sha256:1111111111111111111111111111111111111111111111111111111111111111"
      runner    = "onedoorairegistry.azurecr.io/onedoorai/runner@sha256:2222222222222222222222222222222222222222222222222222222222222222"
      dashboard = "onedoorairegistry.azurecr.io/onedoorai/dashboard@sha256:3333333333333333333333333333333333333333333333333333333333333333"
      signin    = "onedoorairegistry.azurecr.io/onedoorai/signin@sha256:4444444444444444444444444444444444444444444444444444444444444444"
    }
    dashboard   = { oidc_issuer = "https://login.microsoftonline.com/00000000-0000-0000-0000-000000000001/v2.0", client_id = "00000000-0000-0000-0000-0000000000cc", email_domains = ["example.com"] }
    price_check = true
    edge_region = { region = "northeurope" }
  }
  assert {
    condition     = azurerm_container_app_environment.this["edge"].location == "northeurope" && azurerm_container_app_environment.this["core"].location == "swedencentral" && azurerm_container_app_job.runner["pricecheck"].location == "northeurope"
    error_message = "the edge environment and its jobs in edge_region, the core in region 1"
  }
  assert {
    condition     = azurerm_subnet.edge.virtual_network_name == azurerm_virtual_network.edge[0].name && azurerm_subnet.edge.address_prefixes[0] == "10.92.0.0/23" && azurerm_nat_gateway.this[0].location == "northeurope"
    error_message = "the edge subnet and its way out in the edge's own network"
  }
  assert {
    condition     = length(azurerm_virtual_network_peering.edge) == 2 && length([for k, l in azurerm_private_dns_zone_virtual_network_link.this : k if endswith(k, "-edge")]) == length(azurerm_private_dns_zone.this)
    error_message = "the two networks peered both ways, every private zone linked to the edge's network"
  }
  assert {
    condition     = contains(azurerm_network_security_group.core.security_rule[*].source_address_prefixes[0], "10.92.0.0/16") || anytrue([for r in azurerm_network_security_group.core.security_rule : contains(coalesce(r.source_address_prefixes, []), "10.92.0.0/16")])
    error_message = "the core takes the edge's network (the sign-in proxy reaches the dashboard)"
  }
  assert {
    condition     = length(azurerm_private_dns_zone_virtual_network_link.core_env_edge) == 1 && azurerm_private_dns_zone_virtual_network_link.core_env_edge[0].virtual_network_id == azurerm_virtual_network.edge[0].id
    error_message = "the edge's network resolves the dashboard's name (the core environment's zone is linked to it)"
  }
}

run "every_apps_subnet_lets_its_load_balancer_probe" {
  command = plan
  variables {
    price_check   = true
    db_sku        = "GP_Standard_D2ds_v5"
    second_region = { region = "northeurope" }
  }
  assert {
    condition     = alltrue([for g in [azurerm_network_security_group.core, azurerm_network_security_group.edge, azurerm_network_security_group.second[0]] : anytrue([for r in g.security_rule : r.source_address_prefix == "AzureLoadBalancer" && r.access == "Allow" && r.priority < 4000])])
    error_message = "the core, edge and second region subnets each allow AzureLoadBalancer before their deny rules"
  }
}

run "the_dashboard_needs_its_images" {
  command = plan
  variables {
    dashboard = { oidc_issuer = "https://login.microsoftonline.com/x/v2.0", client_id = "c", email_domains = ["example.com"] }
  }
  expect_failures = [azurerm_container_app.dashboard]
}

run "litellm_switches_reach_the_door" {
  command = apply
  variables {
    spend_log_days   = 30
    db_pool_per_task = 5
  }
  assert {
    condition     = jsondecode(one([for e in azurerm_container_app.door["primary"].template[0].container[0].env : e.value if e.name == "GATEWAY_SETTINGS"])).general_settings.maximum_spend_logs_retention_period == "30d"
    error_message = "LiteLLM's settings are laid over its config, as on the other clouds"
  }
}

run "a_second_region_with_its_watcher" {
  command = apply
  variables {
    db_sku        = "GP_Standard_D2ds_v5"
    second_region = { region = "northeurope" }
  }
  assert {
    condition     = length(azurerm_container_app.door) == 2 && azurerm_container_app.door["second"].resource_group_name == "onedoorai-region2"
    error_message = "a door in each region"
  }
  assert {
    condition     = length(azurerm_virtual_network_peering.second) == 2 && length(azurerm_managed_redis.second) == 1 && length(azurerm_postgresql_flexible_server.replica) == 1
    error_message = "region 2: a peered network, its own Redis, the database's copy"
  }
  assert {
    condition     = azurerm_container_app_job.watch[0].schedule_trigger_config[0].cron_expression == "* * * * *"
    error_message = "the watcher checks every minute"
  }
  assert {
    condition     = one([for e in azurerm_container_app.door["second"].template[0].container[0].env : e.value if e.name == "REDIS_HOST"]) == azurerm_managed_redis.second[0].hostname
    error_message = "region 2's door counts its limits in its own Redis"
  }
  assert {
    condition     = azurerm_private_dns_cname_record.db.name == "db"
    error_message = "every app reaches the database as db.<domain>"
  }
}

run "a_database_copy_needs_general_purpose" {
  command = plan
  variables {
    second_region = { region = "northeurope" }
  }
  expect_failures = [azurerm_postgresql_flexible_server.this]
}

run "the_upgrade_lane_takes_region_2_first" {
  command = apply
  variables {
    db_sku        = "GP_Standard_D2ds_v5"
    second_region = { region = "northeurope", db_replica = false }
    canary_door   = "onedoorairegistry.azurecr.io/onedoorai/door@sha256:5555555555555555555555555555555555555555555555555555555555555555"
  }
  assert {
    condition = (
      endswith(azurerm_container_app.door["second"].template[0].container[0].image, "5555555555555555555555555555555555555555555555555555555555555555")
      && endswith(azurerm_container_app.door["primary"].template[0].container[0].image, "1111111111111111111111111111111111111111111111111111111111111111")
    )
    error_message = "the canary door runs in region 2; region 1 keeps its door until the checks pass"
  }
}

# a fresh install with people on the key desk: the desk's grants are planned before its identity exists (live, 1.1.9)
run "people_on_the_key_desk_plan_on_a_fresh_install" {
  command = plan
  variables {
    settings_dir  = "../../../core/settings/testdata/azure-people"
    agent_issuers = ["entra"]
    eval_gate     = true
  }
  assert {
    condition     = length(module.team["support"].desk_grants) == 1
    error_message = "one grant: the member on the desk reads their own key"
  }
}

run "the_key_desk_needs_the_eval_gate" {
  command = plan
  variables {
    settings_dir = "../../../core/settings/testdata/azure-people"
  }
  expect_failures = [azurerm_role_assignment.keydesk_audit, azurerm_container_app.keydesk]
}

run "a_team_keeps_its_words_in_its_own_container" {
  command = apply
  variables {
    settings_dir = "../../../core/settings/testdata/azure-capture"
  }
  assert {
    condition     = length(azurerm_storage_container.words) > 0 && length(azurerm_container_app.door["primary"].template[0].container) == 2
    error_message = "the words container and the door's words sidecar"
  }
  assert {
    condition     = azurerm_storage_account.records["words"].public_network_access == "Disabled"
    error_message = "the words account is always private"
  }
}

run "a_deploy_identity_from_the_gateway_environment_only" {
  command = plan
  variables {
    github_repository = "example/settings"
  }
  assert {
    condition     = azurerm_federated_identity_credential.deploy[0].subject == "repo:example/settings:environment:gateway"
    error_message = "the deploy identity is accepted from the gateway environment only"
  }
  assert {
    condition     = azurerm_role_assignment.deploy["state"].role_definition_name == "Storage Blob Data Contributor" && endswith(azurerm_role_assignment.deploy["state"].scope, "/containers/tfstate")
    error_message = "the deploy identity reads and writes Terraform's state (the state container only)"
  }
  assert {
    condition     = azurerm_role_assignment.deploy["vault-keys"].role_definition_name == "Key Vault Secrets Officer" && azurerm_role_assignment.deploy["vault-platform"].role_definition_name == "Key Vault Secrets Officer"
    error_message = "the deploy identity reads and writes the platform's secrets in both vaults, as the build identity"
  }
}

run "the_gate_workflow_reads_the_evidence" {
  command = plan
  variables {
    github_repository = "example/settings"
    eval_gate         = true
  }
  assert {
    condition     = azurerm_role_assignment.deploy["records-evidence"].role_definition_name == "Storage Blob Data Reader"
    error_message = "the deploy identity reads the evidence (gate.sh list and cp), nothing more"
  }
}

run "own_keys_granted_on_their_own_before_use" {
  command = apply
  variables {
    cmk_keys = { swedencentral = "https://onedoorai-cmk-a.vault.azure.net/keys/onedoorai-data" }
  }
  assert {
    condition     = length(azurerm_role_assignment.cmk) == 1 && azurerm_role_assignment.cmk["swedencentral"].role_definition_name == "Key Vault Crypto Service Encryption User" && endswith(azurerm_role_assignment.cmk["swedencentral"].scope, "/vaults/onedoorai-cmk-a")
    error_message = "the data identity is granted the key's vault on its own (A45)"
  }
  assert {
    condition     = length(time_sleep.cmk_rights) == 1 && azurerm_postgresql_flexible_server.this.customer_managed_key[0].key_vault_key_id == "https://onedoorai-cmk-a.vault.azure.net/keys/onedoorai-data"
    error_message = "the database uses the key after the grant has had time to reach Key Vault"
  }
  assert {
    condition     = length([for k, g in azurerm_role_assignment.this : k if strcontains(k, "Crypto")]) == 0
    error_message = "the key grant is not in the shared set, which waits on resources made later"
  }
}

run "one_region_reaches_the_database_by_its_name_too" {
  command = apply
  assert {
    condition     = azurerm_private_dns_cname_record.db.name == "db" && azurerm_private_dns_cname_record.db.private_dns_zone_id == azurerm_private_dns_zone.this["door"].id
    error_message = "db.<domain> is made with one region too, so the secrets keep one address when a second region comes or goes (A46)"
  }
}
