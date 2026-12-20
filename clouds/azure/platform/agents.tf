# Agents sign in with their own identity (OIDC), as on Google Cloud and AWS. Off unless a team lists agents and
# agent_issuers names their issuers: nothing here exists then, and the door gets no new setting.
#
# The key step (the runner's apply) gives each agent its own key and writes the agents' map to the key store
# (<name>--agents--map in the keys vault). The door has no internet route, so it cannot fetch an issuer's keys: an hourly
# job (the runner, MODE=jwks, in the edge environment) fetches the keys of the issuers named here only, checks them and
# writes <name>--jwks--<issuer> when the set changes. The door verifies tokens against the published keys only. On Azure
# an agent's issuer is usually Entra ID itself (an agent running in Azure gets a token from its managed identity, for the
# door's application ID URI as audience), or any OIDC provider (Okta, Keycloak...).
variable "agent_issuers" {
  type        = list(string)
  default     = []
  description = "Agents by OIDC: names of the catalogue's identity_issuers (with a door_audience) whose agents the door accepts. Their keys are published hourly by the jwks job."
}

locals {
  agents_on     = module.settings.agents_on
  jwks_on       = length(var.agent_issuers) > 0
  jwks_issuers  = [for e in coalesce(module.settings.identity_issuers, []) : e if contains(var.agent_issuers, e.name)]
  agents_secret = "agents/map"
  door_agents = local.agents_on ? merge({ AGENTS_SECRET = local.agents_secret }, local.jwks_on ? {
    AGENT_ISSUERS     = jsonencode(local.jwks_issuers)
    AGENT_JWKS_PREFIX = "jwks/"
  } : {}) : {}
  jwks_job_env = { JWKS_ISSUERS = jsonencode(local.jwks_issuers), JWKS_PREFIX = "jwks/" }
}

check "agent_issuers" {
  assert {
    condition     = length(local.jwks_issuers) == length(var.agent_issuers)
    error_message = "agent_issuers names an issuer that is not in the catalogue's identity_issuers: ${jsonencode(var.agent_issuers)}"
  }
}
