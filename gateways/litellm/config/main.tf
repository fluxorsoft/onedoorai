# Step 2: what LiteLLM serves. Models, teams, failover and keys, from the settings files, through the admin service.
# Runs in the runner (a Cloud Run job inside the VPC); see gateways/litellm/runner/.
terraform {
  required_version = ">= 1.11"
  required_providers {
    litellm = { source = "BerriAI/litellm", version = "~> 1.110.0" } # the version of the proxy
    google  = { source = "hashicorp/google", version = "~> 7.46" }
    random  = { source = "hashicorp/random", version = "~> 3.7" }
  }
  backend "gcs" {}
}

variable "settings_dir" {
  type    = string
  default = "../../../settings/example"
}

variable "admin_url" {
  type    = string
  default = "http://127.0.0.1:9000" # onedoorai admin (src/onedoorai/admin.py)
}

variable "master_key" {
  type      = string
  sensitive = true
  ephemeral = true
}

provider "litellm" {
  api_base = var.admin_url
  api_key  = var.master_key
}

module "settings" {
  source = "../../../core/settings"
  dir    = var.settings_dir
}

locals {
  teams = module.settings.teams
  names = { for t in keys(local.teams) : t => distinct([for d in module.settings.deployments : d.name if d.team == t]) }
  # LiteLLM reads a team's empty model list as every model: a team whose every model is past its deadline (settings
  # schema 3) keeps the names of its withdrawn models, none of which is deployed, so it can call nothing
  team_models = { for t, n in local.names : t => length(n) > 0 ? n : try(module.settings.withdrawn[t], n) }
}

resource "litellm_model" "this" {
  for_each            = module.settings.deployments
  model_name          = each.value.name
  custom_llm_provider = "vertex_ai"
  base_model          = each.value.model
  vertex_project      = each.value.project
  vertex_location     = each.value.location
  mode                = "chat"
  additional_litellm_params = {
    order          = tostring(each.value.order)
    timeout        = tostring(each.value.timeout)
    stream_timeout = tostring(each.value.timeout)
  }
  lifecycle {
    # since 1.1.5 the settings may name the open edition's providers (gemini, ollama): those rows are made by clouds/vm
    precondition {
      condition     = try(each.value.provider, "vertex") == "vertex"
      error_message = "${each.value.name}: model '${each.value.model}' has provider '${try(each.value.provider, "vertex")}'; the Google Cloud edition serves vertex models (the open edition's are written by clouds/vm)"
    }
  }
}

resource "litellm_fallback" "this" {
  for_each        = module.settings.fallbacks
  model           = each.key
  fallback_models = [each.value]
  depends_on      = [litellm_model.this]
}

resource "litellm_team" "this" {
  for_each        = local.teams
  team_alias      = each.key
  models          = local.team_models[each.key]
  max_budget      = each.value.budget_monthly_usd
  budget_duration = "monthly"
  rpm_limit       = each.value.limits.rpm
  tpm_limit       = each.value.limits.tpm
  metadata        = { owner = each.value.owner }
  # each person's share of the team's budget, when the team has people (null leaves 1.0.0 teams as they were)
  team_member_budget = try(each.value.member_monthly_usd, null)
  # the names coding tools ask for, each pointing at one of the team's own models (checked by the settings' rules)
  model_aliases               = length(try(each.value.tool_models, {})) == 0 ? null : { for n, a in each.value.tool_models : n => "${each.key}-${a}" }
  team_member_budget_duration = try(each.value.member_monthly_usd, null) == null ? null : "1mo"
  depends_on                  = [litellm_model.this]
  lifecycle {
    precondition {
      condition     = each.value.cloud == "gcp"
      error_message = "${each.key}: cloud '${each.value.cloud}': this settings folder's team is for the open edition (clouds/vm), not Google Cloud"
    }
  }
}

# Keys are made by the key step after this one (onedoorai keys, run by the runner), so a key's value is never in Terraform
# state. The keys and secret versions that 1.0.0 made here stay where they are: Terraform forgets them, the key step adopts
# them by name, and nothing is revoked.
removed {
  from = litellm_key.this
  lifecycle {
    destroy = false
  }
}

removed {
  from = google_secret_manager_secret_version.key
  lifecycle {
    destroy = false
  }
}

# what the key step makes, keeps or deletes. A team with candidates or eval keys (settings schema 3) also gets those, and
# with an evals block every team gets its withdrawn models; without one, the entries are as in 1.1, so plans do not change.
output "keys" {
  value = { for t, v in local.teams : t => merge({
    keys    = v.keys
    days    = v.key_days
    project = v.project
    models  = local.names[t]
    maker   = module.settings.key_maker
    members = v.members
    agents  = [for g in v.agents : merge(g, { calls_per_task = g.calls }, can(g.models) ? { models = [for m in g.models : "${t}-${m}"] } : {})]
    servers = try(v.tool_servers, {})
    # the tools' names on each person's key too: LiteLLM's Gemini route applies a key's names, not the team's
    aliases = { for n, a in try(v.tool_models, {}) : n => "${t}-${a}" }
    },
    { for k in ["candidates"] : k => module.settings.candidates[t] if contains(keys(module.settings.candidates), t) },
    { for k in ["eval_keys"] : k => module.settings.eval_keys[t] if contains(keys(module.settings.eval_keys), t) },
    # with governed evaluation: the team's models past their deadline, taken off its keys (and given back when served)
    { for k in ["withdrawn"] : k => try(module.settings.withdrawn[t], []) if module.settings.evals != null },
    # catalogue keys_follow_team: existing keys follow the team file (models given added, taken away removed)
    { for k in ["follow"] : k => true if module.settings.keys_follow_team },
    # 1.1.6 (D2): key-desk members' keys last key_desk.key_days (default 7)
    { for k in ["key_desk_days"] : k => module.settings.key_desk.key_days if module.settings.key_desk != null },
  ) }
}

output "names" { value = local.names }
