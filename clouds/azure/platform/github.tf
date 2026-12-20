# The deploy identity for the settings repository's workflows (github_repository): GitHub's OIDC, no stored secrets. A
# user-assigned managed identity with a federated credential that accepts only the repository's `gateway` environment
# (protect it with reviewers), or, with github_environment = "" (a GitHub plan without environments), only its main
# branch. A repository with GitHub's immutable subjects names its prefix in github_subject_prefix.
# It may apply this platform and run its jobs: Contributor on the platform's three resource groups, AcrPush on the
# registry, Storage Blob Data Contributor on the state container (Terraform's state), Key Vault Secrets Officer on the two
# vaults (as the build identity) and Storage Blob Data Reader on the evidence container (the gate workflow reads the
# evidence), given here. Like the build identity it also needs the right to give the platform's own identities their
# roles (Role Based Access Control Administrator, limited to the platform's roles): an owner of the subscription gives
# that once (setup), as for the build identity; Terraform never grants that right itself.
resource "azurerm_user_assigned_identity" "deploy" {
  count               = var.github_repository == null ? 0 : 1
  name                = "${var.name}-deploy"
  resource_group_name = local.rgs
  location            = var.region
  tags                = local.tags
}

resource "azurerm_federated_identity_credential" "deploy" {
  count                     = var.github_repository == null ? 0 : 1
  name                      = "github"
  user_assigned_identity_id = azurerm_user_assigned_identity.deploy[0].id
  issuer                    = "https://token.actions.githubusercontent.com"
  audience                  = ["api://AzureADTokenExchange"]
  subject                   = "${coalesce(var.github_subject_prefix, "repo:${coalesce(var.github_repository, "-")}")}:${var.github_environment == "" ? "ref:refs/heads/main" : "environment:${var.github_environment}"}"
}

resource "azurerm_role_assignment" "deploy" {
  for_each = var.github_repository == null ? {} : merge(
    { for k, g in { shared = data.azurerm_resource_group.shared.id, region1 = data.azurerm_resource_group.region1.id } : k => { scope = g, role = "Contributor" } },
    local.second_on ? { region2 = { scope = data.azurerm_resource_group.region2[0].id, role = "Contributor" } } : {},
    { registry = { scope = data.azurerm_container_registry.this.id, role = "AcrPush" } },
    # the gate workflow lists and copies the gate's evidence and summaries (gate.sh list, cp; live test 2026-12-20)
    { for k, c in azurerm_storage_container.records : "records-${k}" => { scope = c.id, role = "Storage Blob Data Reader" } if k == "evidence" },
    # Terraform's state (the backend signs in with Entra ID: Contributor alone cannot read blobs; live test 2026-12-20)
    { state = { scope = "${data.azurerm_storage_account.state.id}/blobServices/default/containers/${var.state_container}", role = "Storage Blob Data Contributor" } },
    # the platform's secrets, as the build identity (Terraform reads them while it refreshes; live test 2026-12-20)
    { for k, v in azurerm_key_vault.this : "vault-${k}" => { scope = v.id, role = "Key Vault Secrets Officer" } },
  )
  scope                = each.value.scope
  role_definition_name = each.value.role
  principal_id         = azurerm_user_assigned_identity.deploy[0].principal_id
  principal_type       = "ServicePrincipal"
}

output "deploy_identity" {
  value       = try({ client_id = azurerm_user_assigned_identity.deploy[0].client_id, principal_id = azurerm_user_assigned_identity.deploy[0].principal_id }, null)
  description = "For the workflow (azure/login with client-id, tenant-id, subscription-id) and the owner's one-time role grant"
}
