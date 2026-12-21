# Step 2: what LiteLLM serves. Models, teams, failover and keys, from the settings files, through the admin service.
# Runs in the runner (a Cloud Run job inside the VPC on Google Cloud, an ECS task on AWS); see gateways/litellm/runner/.
# cloud (gcp, the default, aws or azure) says which edition's rows it makes: vertex and vllm rows on Google Cloud; bedrock
# and vllm rows on AWS; azure-openai and vllm rows on Azure. On AWS the runner replaces the gcs backend with s3, on Azure
# with azurerm (run.sh, STATE_BACKEND).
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

variable "cloud" {
  type        = string
  default     = "gcp"
  description = "the edition this runs for: gcp (Vertex AI rows, Google Cloud teams), aws (Bedrock rows, AWS teams) or azure (Azure OpenAI rows, Azure teams)"
  validation {
    condition     = contains(["gcp", "aws", "azure"], var.cloud)
    error_message = "cloud is gcp, aws or azure"
  }
}

# the Azure edition: the Azure OpenAI resource serving each region, {region: "https://<resource>.openai.azure.com"}
# (the Azure platform module's azure_openai_endpoints). A row in a region not listed is refused.
variable "azure_openai_endpoints" {
  type    = map(string)
  default = {}
  validation {
    condition     = alltrue([for r, u in var.azure_openai_endpoints : can(regex("^https://[a-z0-9][a-z0-9.-]*[a-z0-9]/?$", u))])
    error_message = "an Azure OpenAI endpoint is https://<resource>.openai.azure.com"
  }
}

variable "admin_url" {
  type    = string
  default = "http://127.0.0.1:9000" # onedoorai admin (src/onedoorai/admin.py)
}

# 1.1.6 (D6): the customer's own vLLM servers this platform may call, at private addresses only (docs/OWN-MODELS.md).
# Empty (the default): a vllm row is refused, as in 1.1.5. Given by the platform's own_model_endpoints.
variable "own_model_endpoints" {
  type = list(object({
    name             = string
    url              = string
    insecure_private = optional(bool, false) # http:// allowed, for a private address only
    key_env          = optional(string)      # the gateway's variable holding vLLM's --api-key (from key_secret)
  }))
  default = []
}

variable "vpc_ranges" {
  description = "The platform network's subnet ranges: an address in one is private, as is RFC 1918's."
  type        = list(string)
  default     = []
}

variable "private_dns_suffixes" {
  description = "Names served only by a private Cloud DNS zone on the platform's network (for example models.corp.example.com)."
  type        = list(string)
  default     = []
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

  # 1.1.6 (D6): a vllm row only at a listed endpoint whose host is private. An IPv4 address is private in RFC 1918 or the
  # network's ranges (as integers: no cidrcontains in Terraform); a name is private under .internal or a listed suffix.
  vllm    = module.settings.vllm_models
  bedrock = module.settings.bedrock_models
  azure   = module.settings.azure_openai_models
  # the providers this edition's rows are made for
  providers = { gcp = ["vertex", "vllm"], aws = ["bedrock", "vllm"], azure = ["azure-openai", "vllm"] }[var.cloud]
  # the providers that need no Google project or location in their rows
  not_vertex = ["vllm", "bedrock", "azure-openai"]
  # the catalogue's price of a Bedrock or Azure OpenAI row's model (null: LiteLLM's own price list)
  priced = { for k, d in module.settings.deployments : k => (
    d.provider == "bedrock" ? (local.bedrock[d.model].input == null ? null : local.bedrock[d.model])
    : d.provider == "azure-openai" ? (local.azure[d.model].input == null ? null : local.azure[d.model]) : null
  ) }
  endpoints = { for e in var.own_model_endpoints : trimsuffix(e.url, "/") => e }
  ranges = [for r in concat(["10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"], var.vpc_ranges) : {
    base = sum([for i, o in split(".", cidrhost(r, 0)) : tonumber(o) * pow(256, 3 - i)])
    size = pow(2, 32 - tonumber(split("/", r)[1]))
  }]
  endpoint_problems = { for u, e in local.endpoints : u => compact([
    can(regex("^https?://[^/:[:space:]]+(:[0-9]+)?$", u)) ? "" : "${e.name}: url is scheme://host[:port], nothing after it",
    !can(regex("^https?://", u)) || startswith(u, "https://") || e.insecure_private ? "" : "${e.name}: http:// needs insecure_private = true (and a private address)",
    can(regex("^https?://([^/:]+)", u)) && (
      can(regex("^[0-9]+[.][0-9]+[.][0-9]+[.][0-9]+$", try(regex("^https?://([^/:]+)", u)[0], ""))) ? anytrue([for r in local.ranges : (
        sum([for i, o in split(".", regex("^https?://([^/:]+)", u)[0]) : tonumber(o) * pow(256, 3 - i)]) >= r.base &&
        sum([for i, o in split(".", regex("^https?://([^/:]+)", u)[0]) : tonumber(o) * pow(256, 3 - i)]) < r.base + r.size
      )]) : anytrue([for x in concat([".internal"], var.private_dns_suffixes) : endswith(lower(regex("^https?://([^/:]+)", u)[0]), lower(startswith(x, ".") ? x : ".${x}"))])
    ) ? "" : "${e.name}: ${u} is not a private address (RFC 1918, the network's ranges, .internal, or a private_dns_suffixes name); public endpoints are refused",
  ]) }
}

resource "litellm_model" "this" {
  for_each            = module.settings.deployments
  model_name          = each.value.name
  custom_llm_provider = lookup({ vllm = "hosted_vllm", bedrock = "bedrock", azure-openai = "azure" }, each.value.provider, "vertex_ai")
  # a Bedrock row (the AWS edition): bedrock/converse/<model id or profile>, in the row's region, with the door's task role.
  # An Azure OpenAI row (the Azure edition): azure/<deployment> at the region's resource, with the door's managed identity
  base_model = (each.value.provider == "vllm" ? local.vllm[each.value.model].served : each.value.provider == "bedrock" ? "converse/${each.value.model}"
  : each.value.provider == "azure-openai" ? local.azure[each.value.model].deployment : each.value.model)
  # Azure: the price list's name for the model (azure/<model>), apart from the deployment's name the call is routed to
  pricing_base_model = each.value.provider == "azure-openai" ? "azure/${each.value.model}" : null
  api_version        = each.value.provider == "azure-openai" ? local.azure[each.value.model].api_version : null
  vertex_project     = contains(local.not_vertex, each.value.provider) ? null : each.value.project
  vertex_location    = contains(local.not_vertex, each.value.provider) ? null : each.value.location
  # the provider's own field: it reads the region back here, so a region in additional_litellm_params would differ on
  # every plan (live test 1: the drift check failed right after an apply)
  aws_region_name = each.value.provider == "bedrock" ? each.value.location : null
  model_api_base = (each.value.provider == "vllm" ? "${local.vllm[each.value.model].endpoint}/v1"
  : each.value.provider == "azure-openai" ? trimsuffix(try(var.azure_openai_endpoints[each.value.location], ""), "/") : null)
  mode = "chat"
  # a vllm row (1.1.6, D6): its price per token, its key by reference (os.environ/, never the value), and its model_info
  # (licence, location, cost_basis), which the admin step moves out of litellm_params (onedoorai.admin)
  additional_litellm_params = contains(["bedrock", "azure-openai"], each.value.provider) ? merge({
    order          = tostring(each.value.order)
    timeout        = tostring(each.value.timeout)
    stream_timeout = tostring(each.value.timeout)
    # the row's region and price, for the usage record and evaluators (moved into model_info by onedoorai.admin); not
    # base_model, which the provider keeps in model_info itself and reads back (a second one differed on every plan)
    onedoorai_model_info = jsonencode(merge({ location = each.value.location },
    local.priced[each.key] == null ? {} : { input_cost_per_token = local.priced[each.key].input, output_cost_per_token = local.priced[each.key].output }))
    }, local.priced[each.key] == null ? {} : {
    input_cost_per_token  = format("%.12g", local.priced[each.key].input)
    output_cost_per_token = format("%.12g", local.priced[each.key].output)
    }) : each.value.provider != "vllm" ? {
    order          = tostring(each.value.order)
    timeout        = tostring(each.value.timeout)
    stream_timeout = tostring(each.value.timeout)
    } : merge({
      order                 = tostring(each.value.order)
      timeout               = local.vllm[each.value.model].timeout
      stream_timeout        = local.vllm[each.value.model].timeout
      input_cost_per_token  = format("%.12g", local.vllm[each.value.model].input)
      output_cost_per_token = format("%.12g", local.vllm[each.value.model].output)
      onedoorai_model_info = jsonencode(merge({
        licence               = local.vllm[each.value.model].licence
        location              = each.value.location
        input_cost_per_token  = local.vllm[each.value.model].input
        output_cost_per_token = local.vllm[each.value.model].output
      }, local.vllm[each.value.model].basis == "null" ? {} : { cost_basis = jsondecode(local.vllm[each.value.model].basis) }))
  }, local.vllm[each.value.model].key_env == null ? {} : { api_key = "os.environ/${local.vllm[each.value.model].key_env}" })
  lifecycle {
    # since 1.1.5 the settings may name the open edition's providers (gemini, ollama): those rows are made by clouds/vm.
    # 1.1.6 (D6): vllm rows too, at a private endpoint the platform lists (own_model_endpoints)
    precondition {
      condition     = contains(local.providers, try(each.value.provider, "vertex"))
      error_message = var.cloud == "aws" ? "${each.value.name}: model '${each.value.model}' has provider '${try(each.value.provider, "vertex")}'; the AWS edition serves bedrock and vllm models" : var.cloud == "azure" ? "${each.value.name}: model '${each.value.model}' has provider '${try(each.value.provider, "vertex")}'; the Azure edition serves azure-openai and vllm models" : "${each.value.name}: model '${each.value.model}' has provider '${try(each.value.provider, "vertex")}'; the Google Cloud edition serves vertex models (the open edition's are written by clouds/vm)"
    }
    precondition {
      condition     = each.value.provider != "azure-openai" || contains(keys(var.azure_openai_endpoints), each.value.location)
      error_message = "${each.value.name}: model '${each.value.model}' is served in '${each.value.location}', where the platform has no Azure OpenAI resource (azure_openai_endpoints)"
    }
    precondition {
      condition     = each.value.provider != "vllm" || contains(keys(local.endpoints), try(local.vllm[each.value.model].endpoint, ""))
      error_message = "${each.value.name}: model '${each.value.model}' is a vllm model at ${try(local.vllm[each.value.model].endpoint, "?")}, which is not in the platform's own_model_endpoints; on Google Cloud vLLM is called at a listed private endpoint only (docs/OWN-MODELS.md)"
    }
    precondition {
      condition     = each.value.provider != "vllm" || length(try(local.endpoint_problems[local.vllm[each.value.model].endpoint], [])) == 0
      error_message = "${each.value.name}: ${join("; ", try(local.endpoint_problems[local.vllm[each.value.model].endpoint], []))}"
    }
    precondition {
      condition     = each.value.provider != "vllm" || try(local.vllm[each.value.model].key_env, null) == try(local.endpoints[local.vllm[each.value.model].endpoint].key_env, null)
      error_message = "${each.value.name}: the catalogue's key_env and the platform's own_model_endpoints key_env for this endpoint differ: the gateway has the key under the platform's name"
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
      condition     = each.value.cloud == var.cloud
      error_message = each.value.cloud == "vm" ? "${each.key}: cloud 'vm': this settings folder's team is for the open edition (clouds/vm), not ${var.cloud == "aws" ? "AWS" : "Google Cloud"}" : "${each.key}: cloud '${each.value.cloud}': this platform is the ${var.cloud == "aws" ? "AWS" : "Google Cloud"} edition (cloud: ${var.cloud})"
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
