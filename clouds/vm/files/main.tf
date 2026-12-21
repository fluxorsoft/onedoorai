# What the open edition's VM runs, from the settings: the door's LiteLLM config and the runner's lists (teams, keys). No
# provider and no cloud: the same rules as the Google Cloud edition (core/settings), turned into text. clouds/vm writes it
# to files; its tests read it here.
terraform {
  required_version = ">= 1.11"
}

variable "settings_dir" {
  type        = string
  description = "Folder with catalogue.yaml and teams/*.yaml (the teams say cloud: vm)"
}

module "settings" {
  source = "../../../core/settings"
  dir    = var.settings_dir
}

locals {
  catalogue   = yamldecode(file("${var.settings_dir}/catalogue.yaml"))
  teams       = module.settings.teams
  deployments = module.settings.deployments
  adapters    = module.settings.adapters
  providers   = ["gemini", "ollama", "vllm"]

  # 1.1.6 (D7, D8): a vLLM model's price per token: derived from GPU hours (one blended price, an estimate), configured
  # ({input, output} per million tokens), or 0 with "no price set" (as an Ollama model without a price)
  vllm_price = { for m, c in local.catalogue.models : m => can(c.price.gpu_hour_usd) ? {
    input  = tonumber(format("%.12g", c.price.gpu_hour_usd / c.price.tokens_per_hour))
    output = tonumber(format("%.12g", c.price.gpu_hour_usd / c.price.tokens_per_hour))
    basis  = jsonencode({ gpu_hour_usd = c.price.gpu_hour_usd, tokens_per_hour = c.price.tokens_per_hour, estimated_on = tostring(c.price.estimated_on) })
    } : can(c.price.input) ? {
    input  = tonumber(format("%.12g", c.price.input / 1000000))
    output = tonumber(format("%.12g", c.price.output / 1000000))
    basis  = "null"
  } : { input = 0, output = 0, basis = jsonencode("no price set") } if try(c.provider, "") == "vllm" }

  problems = concat(
    [for t, v in local.teams : "${t}: cloud '${v.cloud}': clouds/vm serves teams with cloud: vm" if v.cloud != "vm"],
    distinct([for k, d in local.deployments : "${d.name}: model '${d.model}' has provider '${d.provider}'; the open edition serves ${join(" and ", local.providers)}" if !contains(local.providers, d.provider)]),
    flatten([for t, v in local.teams : [for g in v.agents : "${t}: agent '${g.name}' has a Google identity; on the VM agents sign in by OIDC (docs/IDENTITY.md)" if !can(g.oidc)]]),
    contains(["rules", "presidio", "classifier"], local.adapters.guardrail) ? [] : ["catalogue: adapters.guardrail is '${local.adapters.guardrail}'; the open door runs rules, presidio and classifier"],
    contains(["files", "s3"], local.adapters.evidence_store) ? [] : ["catalogue: adapters.evidence_store is '${local.adapters.evidence_store}'; on the VM use s3 or files"],
    local.adapters.key_store == "files" ? [] : ["catalogue: adapters.key_store is '${local.adapters.key_store}'; on the VM use files"],
    local.adapters.cost_sink == "postgres" ? [] : ["catalogue: adapters.cost_sink is '${local.adapters.cost_sink}'; on the VM use postgres"],
  )

  # one row per deployment, as the gemini and ollama adapters make them (tests: tests/test_providers.py and
  # clouds/vm/files/tests compare both with clouds/vm/files/tests/rows.json)
  rows = [for k, d in local.deployments : jsondecode(d.provider == "gemini" ? jsonencode({
    model_name = d.name
    litellm_params = merge({ model = "gemini/${d.model}", api_key = "os.environ/GEMINI_API_KEY", timeout = tostring(d.timeout), stream_timeout = tostring(d.timeout) },
    can(local.catalogue.models[d.model].price.input) ? { input_cost_per_token = tonumber(format("%.12g", local.catalogue.models[d.model].price.input / 1000000)), output_cost_per_token = tonumber(format("%.12g", local.catalogue.models[d.model].price.output / 1000000)) } : {})
    model_info = merge({ base_model = "gemini/${d.model}" },
      can(local.catalogue.models[d.model].price.input) ? { input_cost_per_token = tonumber(format("%.12g", local.catalogue.models[d.model].price.input / 1000000)), output_cost_per_token = tonumber(format("%.12g", local.catalogue.models[d.model].price.output / 1000000)) } : {},
      can(local.catalogue.models[d.model].context_length) ? { max_input_tokens = local.catalogue.models[d.model].context_length } : {},
    can(local.catalogue.models[d.model].output_tokens) ? { max_output_tokens = local.catalogue.models[d.model].output_tokens } : {})
    }) : d.provider == "vllm" ? jsonencode({
    model_name = d.name
    litellm_params = merge({
      model                 = "hosted_vllm/${try(local.catalogue.models[d.model].served_name, d.model)}"
      api_base              = "${trimsuffix(local.catalogue.models[d.model].endpoint, "/")}/v1"
      timeout               = tostring(try(local.catalogue.models[d.model].timeout_seconds, 120))
      stream_timeout        = tostring(try(local.catalogue.models[d.model].timeout_seconds, 120))
      input_cost_per_token  = local.vllm_price[d.model].input
      output_cost_per_token = local.vllm_price[d.model].output
    }, can(local.catalogue.models[d.model].key_env) ? { api_key = "os.environ/${local.catalogue.models[d.model].key_env}" } : {})
    model_info = merge({
      base_model            = "hosted_vllm/${try(local.catalogue.models[d.model].served_name, d.model)}"
      licence               = local.catalogue.models[d.model].licence
      input_cost_per_token  = local.vllm_price[d.model].input
      output_cost_per_token = local.vllm_price[d.model].output
      location              = d.location
      }, local.vllm_price[d.model].basis == "null" ? {} : { cost_basis = jsondecode(local.vllm_price[d.model].basis) },
      can(local.catalogue.models[d.model].context_length) ? { max_input_tokens = local.catalogue.models[d.model].context_length } : {},
    can(local.catalogue.models[d.model].output_tokens) ? { max_output_tokens = local.catalogue.models[d.model].output_tokens } : {})
    }) : jsonencode({
    model_name = d.name
    litellm_params = {
      model                 = "ollama_chat/${d.model}"
      api_base              = "os.environ/OLLAMA_API_BASE"
      timeout               = tostring(try(local.catalogue.models[d.model].timeout_seconds, 120))
      stream_timeout        = tostring(try(local.catalogue.models[d.model].timeout_seconds, 120))
      input_cost_per_token  = try(tonumber(format("%.12g", local.catalogue.models[d.model].price.input / 1000000)), 0)
      output_cost_per_token = try(tonumber(format("%.12g", local.catalogue.models[d.model].price.output / 1000000)), 0)
    }
    model_info = merge({
      base_model            = "ollama_chat/${d.model}"
      input_cost_per_token  = try(tonumber(format("%.12g", local.catalogue.models[d.model].price.input / 1000000)), 0)
      output_cost_per_token = try(tonumber(format("%.12g", local.catalogue.models[d.model].price.output / 1000000)), 0)
      }, can(local.catalogue.models[d.model].price.input) ? {} : { cost_basis = "no price set" }, can(local.catalogue.models[d.model].context_length) ? { max_input_tokens = local.catalogue.models[d.model].context_length } : {},
    can(local.catalogue.models[d.model].output_tokens) ? { max_output_tokens = local.catalogue.models[d.model].output_tokens } : {})
  }))]

  # the door's LiteLLM settings: those of the Google Cloud edition's gateway (gateways/litellm/gateway/config.yaml) without
  # Redis (one door), the models in the file (no admin step for them), and the open guardrail in place of Model Armor
  litellm_config = {
    model_list = local.rows
    litellm_settings = {
      callbacks                   = length(module.settings.capture) > 0 ? ["usage.usage", "capture.capture"] : ["usage.usage"]
      turn_off_message_logging    = true
      global_disable_no_log_param = true
      drop_params                 = true
      json_logs                   = true
      request_timeout             = 600
    }
    router_settings = {
      routing_strategy     = "simple-shuffle"
      num_retries          = 1
      allowed_fails        = 2
      cooldown_time        = 120
      allowed_fails_policy = { TimeoutErrorAllowedFails = 0, InternalServerErrorAllowedFails = 1, RateLimitErrorAllowedFails = 1 }
      retry_policy         = { TimeoutErrorRetries = 0, InternalServerErrorRetries = 1, RateLimitErrorRetries = 0 }
      fallbacks            = [for k, v in module.settings.fallbacks : { (k) = [v] }]
    }
    general_settings = {
      master_key                       = "os.environ/LITELLM_MASTER_KEY"
      database_url                     = "os.environ/DATABASE_URL"
      database_connection_pool_limit   = 5
      store_model_in_db                = false
      proxy_batch_write_at             = 10
      allow_requests_on_db_unavailable = false
      user_api_key_cache_ttl           = 30 # 1.1.6: a blocked key is refused within 30 s (LiteLLM's default is 60)
      disable_error_logs               = true
    }
    guardrails = [{
      guardrail_name = "open-guardrail"
      litellm_params = { guardrail = "doorguard.DoorGuardrail", mode = ["pre_call", "post_call"], default_on = true }
    }]
  }

  names       = { for t in keys(local.teams) : t => distinct([for d in local.deployments : d.name if d.team == t]) }
  team_models = { for t, n in local.names : t => length(n) > 0 ? n : try(module.settings.withdrawn[t], n) }

  # the teams as LiteLLM keeps them (onedoorai keys --teams): the same fields gateways/litellm/config sets on Google Cloud
  team_list = { for t, v in local.teams : t => {
    models             = local.team_models[t]
    max_budget         = v.budget_monthly_usd
    budget_duration    = "monthly"
    rpm_limit          = v.limits.rpm
    tpm_limit          = v.limits.tpm
    metadata           = { owner = v.owner }
    team_member_budget = try(v.member_monthly_usd, null)
    model_aliases      = length(try(v.tool_models, {})) == 0 ? null : { for n, a in v.tool_models : n => "${t}-${a}" }
  } }

  # the key step's list: the same as gateways/litellm/config's `keys` output
  wanted = { for t, v in local.teams : t => merge({
    keys    = v.keys
    days    = v.key_days
    project = v.project
    models  = local.names[t]
    maker   = module.settings.key_maker
    members = v.members
    agents  = [for g in v.agents : merge(g, { calls_per_task = g.calls }, can(g.models) ? { models = [for m in g.models : "${t}-${m}"] } : {}) if can(g.oidc)]
    servers = try(v.tool_servers, {})
    aliases = { for n, a in try(v.tool_models, {}) : n => "${t}-${a}" }
    },
    { for k in ["candidates"] : k => module.settings.candidates[t] if contains(keys(module.settings.candidates), t) },
    { for k in ["eval_keys"] : k => module.settings.eval_keys[t] if contains(keys(module.settings.eval_keys), t) },
    { for k in ["withdrawn"] : k => try(module.settings.withdrawn[t], []) if module.settings.evals != null },
    { for k in ["follow"] : k => true if module.settings.keys_follow_team },
    # 1.1.6 (D2): key-desk members' keys last key_desk.key_days (default 7)
    { for k in ["key_desk_days"] : k => module.settings.key_desk.key_days if module.settings.key_desk != null },
  ) }
}

output "problems" { value = local.problems }

# 1.1.9: keeping the words (a team's capture:, approved in the catalogue), as on the clouds: the teams whose words the
# door writes (the door reads CAPTURE_TEAMS_FILE), and for the runner and open/words-access.sh each team's capture.days
# and, per named reader, the teams it may read (onedoorai.words_open)
output "capture_teams" { value = jsonencode(sort(keys(module.settings.capture))) }

output "words" {
  value = jsonencode({
    teams   = { for t, c in module.settings.capture : t => { days = c.days } }
    readers = { for r in distinct(flatten([for t, c in module.settings.capture : c.readers])) : r => sort([for t, c in module.settings.capture : t if contains(c.readers, r)]) }
  })
}

# 1.1.6 (D2): the key desk's settings: the issuers people sign in with (a keydesk audience), and the members on the
# key desk, per team (nothing about anyone else). "[]" and "{}" when the key desk is off
output "keydesk_issuers" {
  value = jsonencode([for e in try(local.catalogue.identity_issuers, []) : e if try(e.keydesk_audience, null) != null])
}

output "keydesk_members" {
  value = jsonencode({ for t, v in local.teams : t => {
    project = v.project
    members = [for m in v.members : merge({ handle = m.handle, id = m.id }, can(m.email) ? { email = m.email } : {}, can(m.identity) ? { identity = m.identity } : {}) if can(m.keydesk)]
  } if length([for m in v.members : 1 if can(m.keydesk)]) > 0 })
}

# 1.1.6 (D1): the issuers whose agents the door accepts (the catalogue's identity_issuers with a door audience); "[]"
# when there are none, and the door then refuses every identity token
output "agent_issuers" {
  value = jsonencode([for e in try(local.catalogue.identity_issuers, []) : e if try(e.door_audience, null) != null])
}

output "rows" {
  value = local.rows
  precondition {
    condition     = length(local.problems) == 0
    error_message = "The settings cannot run on the VM:\n- ${join("\n- ", local.problems)}"
  }
}

output "litellm_config" {
  value = "# Written by clouds/vm from the settings; do not edit (change the settings and apply again).\n${yamlencode(local.litellm_config)}"
  precondition {
    condition     = length(local.problems) == 0
    error_message = "The settings cannot run on the VM:\n- ${join("\n- ", local.problems)}"
  }
}

output "teams" {
  value = jsonencode(local.team_list)
  precondition {
    condition     = length(local.problems) == 0
    error_message = "The settings cannot run on the VM:\n- ${join("\n- ", local.problems)}"
  }
}

output "wanted" {
  value = jsonencode(local.wanted)
  precondition {
    condition     = length(local.problems) == 0
    error_message = "The settings cannot run on the VM:\n- ${join("\n- ", local.problems)}"
  }
}
