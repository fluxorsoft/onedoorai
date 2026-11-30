# Reads the catalogue and the team files, checks them, and hands both Terraform steps the same answer. A broken rule
# stops the plan, with every broken rule listed.
terraform {
  required_version = ">= 1.11"
}

variable "dir" {
  type        = string
  description = "Folder with catalogue.yaml and teams/*.yaml"
}

locals {
  catalogue = yamldecode(file("${var.dir}/catalogue.yaml"))
  teams     = { for f in fileset("${var.dir}/teams", "*.yaml") : trimsuffix(f, ".yaml") => yamldecode(file("${var.dir}/teams/${f}")) }
  required  = ["owner", "project", "residency", "models", "budget_monthly_usd", "limits", "keys", "key_days", "app_service_account"]

  # The settings name no cloud and no gateway unless they must. Every field below defaults to what 1.0.0 did, so its files
  # plan unchanged. A value this version cannot serve yet is refused here, with the reason, rather than half-applied.
  schema    = try(local.catalogue.schema, 1)
  readable  = 3 # the newest settings schema this version reads
  clouds    = ["gcp"]
  providers = local.installed_adapters.model_provider

  # adapters (schema 3): the ones installed in this release, by kind; the same names as the entry points in pyproject.toml
  # (tests/test_adapters.py keeps the two lists equal). A kind not named in the catalogue gets the Google Cloud adapter.
  installed_adapters = {
    model_provider = ["vertex"]
    guardrail      = ["model-armor"]
    identity       = ["google"]
    cost_sink      = ["bigquery"]
    evidence_store = ["gcs"]
  }
  default_adapters = { model_provider = "vertex", guardrail = "model-armor", identity = "google", cost_sink = "bigquery", evidence_store = "gcs" }
  adapters_given   = try(local.catalogue.adapters, {})
  adapter_names    = try({ for k, v in local.adapters_given : k => try(tostring(v), tostring(v.name), "") }, {})

  # people with a personal key (the developers' door): a handle from the address names their key and their secret
  members = { for t, v in local.whole : t => [for m in try(v.members, []) : {
    id        = try(m.id, "")
    handle    = substr(trim(replace(lower(split("@", try(m.id, ""))[0]), "/[^a-z0-9]+/", "-"), "-"), 0, 30)
    daily_usd = try(m.daily_usd, null)
  }] }

  # coding tools ask for models by their provider's names; a team maps each name to one of its own models. LiteLLM's team
  # aliases are not limited by the key's model list, so the rules below are what keep a team to its own models.
  tools          = try(local.catalogue.tools, {})
  all_model_keys = [for k, m in local.models : "${m.team}-${m.alias}"]

  # safety rules per team: named rule sets in the catalogue (Model Armor confidence levels), chosen by a team's `safety:`
  safety = try(local.catalogue.safety, {})
  levels = ["LOW_AND_ABOVE", "MEDIUM_AND_ABOVE", "HIGH"]

  # keeping the words: only for teams the catalogue approves, for at most its max_days
  capture_ok   = try(local.catalogue.capture.approved_teams, [])
  capture_days = try(local.catalogue.capture.max_days, 90)

  # agents: a named entry with its own Google identity, budget and limits; stopped blocks its key at once
  agents = { for t, v in local.whole : t => [for g in try(v.agents, []) : {
    name      = try(g.name, "")
    identity  = try(g.identity, "")
    owner     = try(g.owner, v.owner)
    daily_usd = try(g.daily_usd, null)
    rpm       = try(g.rpm, null)
    stopped   = try(g.stopped, false)
    calls     = try(g.calls_per_task, null) # calls per X-Task-Id, a day
    tools     = try(g.tools, {})            # {server: [tool]}: within the team's tool_servers
  }] }
  # tool servers (MCP): listed in the catalogue, allowed per team with the tools it may call ("*" for all)
  servers          = try(local.catalogue.tool_servers, {})
  team_servers     = { for t, v in local.whole : t => try(v.tool_servers, {}) }
  agent_identities = flatten([for t, gs in local.agents : [for g in gs : g.identity]])

  # provider tools (they act outside the network): named in the catalogue with a reason, a residency note and a price
  provider_tools = try(local.catalogue.provider_tools, {})

  # Who chooses a key's value: LiteLLM (schema 2 and later), or we do, as 1.0.0 did (schema 1, until switched).
  key_maker = try(local.catalogue.key_maker, local.schema >= 2 ? "litellm" : "terraform")

  # a file with a missing field is reported once, and left out of the other checks
  whole = { for t, v in local.teams : t => v if alltrue([for f in local.required : contains(keys(v), f)]) }

  models = merge([for t, v in local.whole : { for a, m in v.models : "${t}/${a}" => {
    team      = t
    alias     = a
    residency = v.residency
    model     = m.model
    locations = m.locations
    fallback  = try(m.fallback, null)
    suite     = try(m.suite, null)
  } }]...)

  # ---- governed evaluation (schema 3). Every field is optional; without them nothing here changes anything. -------------
  # catalogue: evals {team, judge, suites}; a model's status (candidate | approved | retiring; approved when not set, as in
  # 1.1), suites, replaced_by, price; a team model's own suite; the eval team's eval_keys (made by the key step).
  evals            = try(local.catalogue.evals, null)
  eval_team        = try(tostring(local.evals.team), null)
  eval_judge       = try(tostring(local.evals.judge), null)
  suites           = try(local.evals.suites, {})
  statuses         = ["candidate", "approved", "retiring"]
  status           = { for m, c in local.catalogue.models : m => try(c.status, "approved") }
  candidates       = [for m, st in local.status : m if st == "candidate"]
  string_match     = ["includes", "match", "exact", "pattern"] # scorers that only compare strings (finding 11)
  new_model_fields = ["status", "suites", "replaced_by", "price", "context_length", "output_tokens"]
  eval_roles       = ["candidate", "judge", "redteam"]
  eval_key_name    = "^[a-z][a-z0-9-]{1,19}_(candidate|judge|redteam)$" # team_role: valid for LiteLLM and the filter
  judge_model      = try(local.whole[local.eval_team].models[local.eval_judge].model, null)

  # every task entry of every suite, read safely: the catalogue's named suites and the team models' own
  suite_entries = concat(
    flatten([for n, x in local.suites : [for i, e in try(concat(x, []), []) : { where = "catalogue: suite '${n}' entry ${i + 1}", e = e }]]),
    flatten([for k, m in local.models : [for i, e in try(concat(m.suite, []), []) : { where = "${k}: suite entry ${i + 1}", e = e }]]),
  )
  entries = [for x in local.suite_entries : {
    where      = x.where
    task       = try(tostring(x.e.task), "")
    thresholds = try({ for k, v in x.e.thresholds : k => tonumber(v) }, null)
    exact_only = try(tostring(x.e.exact_only), "")
    limit      = try(x.e.limit, null)
  }]

  # what approves a model: a passing evidence summary for its suites as they are now (src/onedoorai/evidence.py)
  model_suites = { for m, c in local.catalogue.models : m => try([for n in c.suites : tostring(n)], []) }
  suites_ok    = { for m, c in local.catalogue.models : m => !can(c.suites) || can([for n in c.suites : tostring(n)]) }
  # the digest covers the judge too (founder, 2026-11-30): a new judge alias, or the judge on another model, makes evidence stale
  judge_digest  = local.evals == null ? null : { alias = "${coalesce(local.eval_team, "-")}-${coalesce(local.eval_judge, "-")}", model = local.judge_model }
  model_digest  = { for m, c in local.catalogue.models : m => try("sha256:${sha256(jsonencode({ judge = local.judge_digest, suites = { for n in local.model_suites[m] : n => local.suites[n] } }))}", null) }
  alias_digest  = { for k, m in local.models : k => "sha256:${sha256(jsonencode({ judge = local.judge_digest, suite = m.suite }))}" if m.suite != null }
  evidence      = { for m in keys(local.catalogue.models) : m => try(jsondecode(file("${var.dir}/evidence/${m}.json")), null) }
  team_evidence = { for k, m in local.models : k => try(jsondecode(file("${var.dir}/evidence/teams/${k}.json")), null) if m.suite != null }
  approved      = { for m in keys(local.catalogue.models) : m => try(local.evidence[m].format == 1 && local.evidence[m].model == m && local.evidence[m].suite_digest == local.model_digest[m] && local.evidence[m].verdict == "pass", false) }
  team_approved = { for k, m in local.models : k => try(local.team_evidence[k].format == 1 && local.team_evidence[k].model == m.model && local.team_evidence[k].suite_digest == local.alias_digest[k] && local.team_evidence[k].verdict == "pass", false) if m.suite != null }

  # eval keys: {team: {role: {name, models (the team's model names), budget}}}; only the eval team may have them
  eval_keys = { for t, v in local.whole : t => { for r, x in v.eval_keys : r => {
    name       = "${t}_${r}"
    candidates = try(x.models == "*candidates", false)
    models     = try(x.models == "*candidates", false) ? [for a, m in v.models : a if contains(local.candidates, m.model)] : try([for a in x.models : tostring(a)], [])
    models_ok  = try(x.models == "*candidates", false) || can([for a in x.models : tostring(a)])
    budget     = try(tonumber(x.budget_usd), null)
  } } if try(length(v.eval_keys) > 0, false) }
  eval_team_candidates = [for a, m in try(local.whole[local.eval_team].models, {}) : a if contains(local.candidates, m.model)]
  retiring_used        = [for k, m in local.models : "${k} (${m.model}${try(" -> ${local.catalogue.models[m.model].replaced_by}", "")})" if try(local.status[m.model], "") == "retiring"]

  eval_errors = concat(
    local.schema < 3 && local.evals != null ? ["catalogue: evals needs schema: 3"] : [],
    local.schema < 3 && can(local.catalogue.adapters) ? ["catalogue: adapters needs schema: 3"] : [],
    can(keys(local.adapters_given)) ? [] : ["catalogue: adapters is {kind: name}, or {kind: {name, ...}}"],
    [for k, n in local.adapter_names : "catalogue: adapters.${k} is not a kind of adapter (kinds: ${join(", ", keys(local.installed_adapters))})" if !contains(keys(local.installed_adapters), k)],
    [for k, n in local.adapter_names : "catalogue: adapters.${k} '${n}' is not installed in this release (installed: ${join(", ", local.installed_adapters[k])})" if contains(keys(local.installed_adapters), k) && !contains(try(local.installed_adapters[k], []), n)],
    flatten([for m, c in local.catalogue.models : "catalogue: model '${m}' sets ${join(", ", [for f in local.new_model_fields : f if can(c[f])])}, which need schema: 3" if local.schema < 3 && anytrue([for f in local.new_model_fields : can(c[f])])]),
    [for t, v in local.whole : "${t}: eval_keys need schema: 3" if local.schema < 3 && can(v.eval_keys)],
    [for k, m in local.models : "${k}: a model's own suite needs schema: 3" if local.schema < 3 && m.suite != null],
    # the catalogue's evals block
    local.evals != null && !contains(keys(local.whole), coalesce(local.eval_team, "-")) ? ["catalogue: evals.team '${coalesce(local.eval_team, "")}' is not a team (it needs a team file)"] : [],
    local.evals != null && local.judge_model == null ? ["catalogue: evals.judge '${coalesce(local.eval_judge, "")}' is not a model of the eval team"] : [],
    [for n, x in local.suites : "catalogue: suite '${n}' is a list of tasks, each {task, thresholds}" if !can(concat(x, [])) || try(length(x) == 0, true)],
    [for e in local.entries : "${e.where}: needs a task" if e.task == ""],
    [for e in local.entries : "${e.where}: needs thresholds, {scorer: number}" if try(length(e.thresholds) == 0, true)],
    [for e in local.entries : "${e.where}: limit is a whole number above 0" if e.limit != null && !try(e.limit >= 1 && floor(e.limit) == e.limit, false)],
    [for e in local.entries : "${e.where}: names only string-match scorers (${join(", ", local.string_match)}); pair them with a judge-graded scorer, or say why not with exact_only: \"<reason>\"" if try(length(e.thresholds) > 0 && alltrue([for k in keys(e.thresholds) : contains(local.string_match, k)]), false) && trimspace(e.exact_only) == ""],
    # a model's status, suites, replacement and price
    [for m, st in local.status : "catalogue: model '${m}' has status '${st}'; it is one of ${join(", ", local.statuses)}" if !contains(local.statuses, st)],
    [for m, c in local.catalogue.models : "catalogue: model '${m}' replaced_by '${c.replaced_by}' is not another model of the catalogue" if can(c.replaced_by) && (try(c.replaced_by, "") == m || !contains(keys(local.catalogue.models), try(c.replaced_by, "")))],
    [for m, c in local.catalogue.models : "catalogue: model '${m}' suites is a list of suite names" if !local.suites_ok[m]],
    flatten([for m, ns in local.model_suites : [for n in ns : "catalogue: model '${m}' names suite '${n}', which is not in evals.suites" if !contains(keys(local.suites), n)]]),
    [for m, ns in local.model_suites : "catalogue: model '${m}' names a suite twice" if length(distinct(ns)) != length(ns)],
    [for m, c in local.catalogue.models : "catalogue: model '${m}' price is {input, output}, USD per million tokens, 0 or more" if can(c.price) && !try(c.price.input >= 0 && c.price.output >= 0, false)],
    [for m in local.candidates : "catalogue: model '${m}' is a candidate: that needs the evals block (an eval team to test it)" if local.evals == null],
    # evidence before approval: a model that says status: approved, and a team model with its own suite
    [for m, c in local.catalogue.models : "catalogue: model '${m}' says status: approved, which needs the evals block" if try(c.status, "") == "approved" && local.evals == null],
    [for m, c in local.catalogue.models : "catalogue: model '${m}' says status: approved but names no suites it passed" if try(c.status, "") == "approved" && local.evals != null && length(local.model_suites[m]) == 0],
    [for m, c in local.catalogue.models : "catalogue: model '${m}' is approved without passing evidence for its suites: settings/evidence/${m}.json must say pass for suite digest ${coalesce(local.model_digest[m], "-")}" if try(c.status, "") == "approved" && local.evals != null && length(local.model_suites[m]) > 0 && !local.approved[m]],
    [for k, m in local.models : "${k}: a model's own suite needs the catalogue's evals block" if m.suite != null && local.evals == null],
    [for k, ok in local.team_approved : "${k}: its own suite has no passing evidence for model '${local.models[k].model}': settings/evidence/teams/${k}.json must say pass for suite digest ${local.alias_digest[k]}" if !ok && local.evals != null],
    # candidates: only the eval team, and only through its eval keys
    [for k, m in local.models : "${k}: model '${m.model}' is a candidate: only the eval team may use it, through its eval keys" if contains(local.candidates, m.model) && m.team != local.eval_team],
    # the judge is never graded
    local.judge_model != null && contains(local.candidates, coalesce(local.judge_model, "-")) ? ["catalogue: the judge is never graded: evals.judge '${local.eval_judge}' uses '${local.judge_model}', which is a candidate"] : [],
    [for a in local.eval_team_candidates : "${local.eval_team}/${a}: the judge is never graded: this candidate is the judge's own model '${local.judge_model}'" if local.judge_model != null && a != local.eval_judge && try(local.whole[local.eval_team].models[a].model, "") == local.judge_model],
    local.judge_model != null && length(try(local.model_suites[local.judge_model], [])) > 0 ? ["catalogue: the judge is never graded: model '${local.judge_model}' is the judge's, so it cannot name suites the judge would grade"] : [],
    # eval keys
    [for t, ks in local.eval_keys : "${t}: eval_keys are for the eval team named in the catalogue's evals.team" if t != local.eval_team],
    flatten([for t, ks in local.eval_keys : [for r, k in ks : "${t}: eval key '${r}' is one of ${join(", ", local.eval_roles)}" if !contains(local.eval_roles, r)]]),
    flatten([for t, ks in local.eval_keys : [for r, k in ks : "${t}: eval key '${k.name}' is not a valid eval key name (team_role)" if !can(regex(local.eval_key_name, k.name))]]),
    flatten([for t, ks in local.eval_keys : [for r, k in ks : "${t}: eval key '${r}' models is \"*candidates\" or a list of the team's models" if !k.models_ok]]),
    flatten([for t, ks in local.eval_keys : [for r, k in ks : [for a in k.models : "${t}: eval key '${r}' names '${a}', which is not one of the team's models" if !contains(keys(local.whole[t].models), a)]]]),
    flatten([for t, ks in local.eval_keys : [for r, k in ks : "${t}: eval key '${r}' budget_usd must be above 0 and at most the team's budget" if !try(k.budget > 0 && k.budget <= local.whole[t].budget_monthly_usd, false)]]),
    flatten([for t, ks in local.eval_keys : [for r, k in ks : "${t}: the judge is never graded: the judge key may not call candidates" if r == "judge" && (k.candidates || length(setintersection(toset(k.models), toset(local.eval_team_candidates))) > 0)]]),
    flatten([for t, ks in local.eval_keys : [for r, k in ks : "${t}: the judge is never graded: the ${r} key may not call the judge '${local.eval_judge}'" if r != "judge" && contains(k.models, coalesce(local.eval_judge, "-"))]]),
  )

  errors = concat(
    contains(["litellm", "terraform"], local.key_maker) ? [] : ["catalogue: key_maker is litellm or terraform, not '${local.key_maker}'"],
    local.schema > local.readable ? ["catalogue: settings schema ${local.schema} needs a newer gateway; this version reads up to ${local.readable}"] : [],
    [for t, v in local.whole : "${t}: cloud '${try(v.cloud, "gcp")}' is not available (available: ${join(", ", local.clouds)})" if !contains(local.clouds, try(v.cloud, "gcp"))],
    [for m, c in local.catalogue.models : "catalogue: model '${m}' has provider '${try(c.provider, "vertex")}', not available (available: ${join(", ", local.providers)})" if !contains(local.providers, try(c.provider, "vertex"))],
    [for t, v in local.teams : "${t}: missing ${join(", ", setsubtract(local.required, keys(v)))}" if !contains(keys(local.whole), t)],
    [for t in keys(local.teams) : "${t}: a team name is 2 to 20 lower-case letters, digits and hyphens" if !can(regex("^[a-z][a-z0-9-]{1,19}$", t))],
    [for t, v in local.whole : "${t}: residency '${v.residency}' is not in the catalogue" if !contains(keys(local.catalogue.residency), v.residency)],
    [for t, v in local.whole : "${t}: residency '${v.residency}' needs the team in approved_teams" if !contains(try(local.catalogue.residency[v.residency].approved_teams, [t]), t)],
    [for k, m in local.models : "${k}: model '${m.model}' is not in the catalogue" if !contains(keys(local.catalogue.models), m.model)],
    [for k, m in local.models : "${k}: model '${m.model}' is past its review date" if contains(keys(local.catalogue.models), m.model) && try(timecmp(plantimestamp(), "${local.catalogue.models[m.model].review_by}T00:00:00Z") > 0, true)],
    [for k, m in local.models : "${k}: no location" if length(m.locations) == 0],
    flatten([for k, m in local.models : [for l in m.locations : "${k}: model '${m.model}' is not offered in '${l}'" if !contains(try(local.catalogue.models[m.model].locations, [l]), l)]]),
    flatten([for k, m in local.models : [for l in m.locations : "${k}: location '${l}' is outside residency '${m.residency}'" if !contains(try(local.catalogue.residency[m.residency].locations, [l]), l)]]),
    [for k, m in local.models : "${k}: fallback '${m.fallback}' is not another model of the team" if m.fallback != null && (m.fallback == m.alias || !contains(keys(local.models), "${m.team}/${coalesce(m.fallback, "-")}"))],
    [for t, v in local.whole : "${t}: the budget must be above 0 and at most ${local.catalogue.limits.max_monthly_usd} USD a month" if !try(v.budget_monthly_usd > 0 && v.budget_monthly_usd <= local.catalogue.limits.max_monthly_usd, false)],
    [for t, v in local.whole : "${t}: limits need rpm and tpm above 0" if !try(v.limits.rpm > 0 && v.limits.tpm > 0, false)],
    [for t, v in local.whole : "${t}: key_days must be between 1 and ${local.catalogue.limits.max_key_days}" if !try(v.key_days >= 1 && v.key_days <= local.catalogue.limits.max_key_days, false)],
    [for t, v in local.whole : "${t}: keys must be one or more different whole numbers" if !try(length(v.keys) > 0 && length(distinct(v.keys)) == length(v.keys) && alltrue([for k in v.keys : k >= 1 && floor(k) == k]), false)],
    flatten([for t, ms in local.members : [for m in ms : "${t}: a member's id is an email address, not '${m.id}'" if !can(regex("^[^@\\s]+@[^@\\s]+$", m.id))]]),
    [for t, ms in local.members : "${t}: two members have the same name before the @" if length(distinct([for m in ms : m.handle])) != length(ms)],
    flatten([for t, ms in local.members : [for m in ms : "${t}: ${m.id}'s daily_usd must be above 0 and at most the team's budget" if m.daily_usd != null && !try(m.daily_usd > 0 && m.daily_usd <= local.whole[t].budget_monthly_usd, false)]]),
    [for t, v in local.whole : "${t}: member_monthly_usd must be above 0 and at most the team's budget" if try(v.member_monthly_usd, null) != null && !try(v.member_monthly_usd > 0 && v.member_monthly_usd <= v.budget_monthly_usd, false)],
    flatten([for t, v in local.whole : [for x in try(v.developer_tools, []) : "${t}: tool '${x}' is not in the catalogue" if !contains(keys(local.tools), x)]]),
    flatten([for t, v in local.whole : [for n, a in try(v.tool_models, {}) : "${t}: tool_models '${n}' points at '${a}', which is not one of the team's models" if !contains(keys(v.models), a)]]),
    flatten([for t, v in local.whole : [for n, a in try(v.tool_models, {}) : "${t}: tool_models '${n}' is also the name of a model here" if contains(local.all_model_keys, n)]]),
    flatten([for t, v in local.whole : [for x in try(v.developer_tools, []) : [for n in try(local.tools[x].asks_for, []) : "${t}: tool '${x}' asks for '${n}': add it to tool_models" if !contains(keys(try(v.tool_models, {})), n)]]]),
    [for n in keys(local.servers) : "catalogue: tool server '${n}': a name cannot contain '-' (LiteLLM joins a server's name and its tools' with it); use '_'" if strcontains(n, "-")],
    [for t, v in local.whole : "${t}: safety '${v.safety}' is not in the catalogue" if try(v.safety, null) != null && !contains(keys(local.safety), try(v.safety, ""))],
    flatten([for n, r in local.safety : [for k, l in r : "catalogue: safety '${n}': ${k} is one of ${join(", ", local.levels)}" if contains(["injection", "harmful"], k) && !contains(local.levels, l)]]),
    flatten([for n, r in local.safety : [for k in keys(r) : "catalogue: safety '${n}' sets '${k}'; it can set injection, harmful and sensitive_data" if !contains(["injection", "harmful", "sensitive_data"], k)]]),
    [for t, v in local.whole : "${t}: keeping words needs the team in the catalogue's capture.approved_teams" if try(v.capture, null) != null && !contains(local.capture_ok, t)],
    [for t, v in local.whole : "${t}: capture.days must be 1 to ${local.capture_days}" if try(v.capture, null) != null && !try(v.capture.days >= 1 && v.capture.days <= local.capture_days, false)],
    flatten([for t, v in local.whole : [for r in try(v.capture.readers, []) : "${t}: a capture reader is user:, group: or serviceAccount:, not '${r}'" if !can(regex("^(user|group|serviceAccount):", r))]]),
    flatten([for t, gs in local.agents : [for g in gs : "${t}: an agent's name is 2 to 30 lower-case letters, digits and hyphens, not '${g.name}'" if !can(regex("^[a-z][a-z0-9-]{1,29}$", g.name))]]),
    flatten([for t, gs in local.agents : [for g in gs : "${t}: agent '${g.name}' needs its own service account as identity, not '${g.identity}'" if !can(regex("^[a-z0-9-]+@[a-z0-9-]+\\.iam\\.gserviceaccount\\.com$", g.identity))]]),
    flatten([for t, gs in local.agents : [for g in gs : "${t}: agent '${g.name}' calls_per_task is a whole number above 0" if g.calls != null && !try(g.calls >= 1 && floor(g.calls) == g.calls, false)]]),
    [for i in distinct(local.agent_identities) : "identity '${i}' is used by more than one agent" if length([for x in local.agent_identities : x if x == i]) > 1],
    flatten([for t, gs in local.agents : [for g in gs : "${t}: agent '${g.name}' daily_usd must be above 0 and at most the team's budget" if g.daily_usd != null && !try(g.daily_usd > 0 && g.daily_usd <= local.whole[t].budget_monthly_usd, false)]]),
    flatten([for t, ss in local.team_servers : [for s, _ in ss : "${t}: tool server '${s}' is not in the catalogue" if !contains(keys(local.servers), s)]]),
    flatten([for n, s in local.servers : "catalogue: tool server '${n}' needs an https:// url inside the network" if !can(regex("^https?://", s.url))]),
    flatten([for t, gs in local.agents : [for g in gs : [for s, tools in g.tools : "${t}: agent '${g.name}' uses tool server '${s}', which the team may not use" if !contains(keys(local.team_servers[t]), s)]]]),
    flatten([for t, gs in local.agents : [for g in gs : [for s, tools in g.tools : [for x in tools : "${t}: agent '${g.name}' uses '${s}/${x}', which the team may not use" if contains(keys(local.team_servers[t]), s) && !contains(local.team_servers[t][s], "*") && !contains(local.team_servers[t][s], x)]]]]),
    flatten([for t, v in local.whole : [for x in try(v.provider_tools, []) : "${t}: provider tool '${x}' is not in the catalogue" if !contains(keys(local.provider_tools), x)]]),
    flatten([for n, d in local.provider_tools : "catalogue: provider tool '${n}' is google_search, url_context or code_execution" if !contains(["google_search", "url_context", "code_execution"], n)]),
    flatten([for n, d in local.provider_tools : "catalogue: provider tool '${n}' needs a reason, a residency note and a price" if !(can(d.reason) && can(d.residency) && can(d.price))]),
    [for p in distinct([for t, v in local.whole : v.project]) : "project '${p}' is used by more than one team" if length([for t, v in local.whole : t if v.project == p]) > 1],
    local.eval_errors,
  )
}

output "teams" {
  value = { for t, v in local.whole : t => merge(v, { cloud = try(v.cloud, "gcp"), members = local.members[t], agents = local.agents[t] }) }
  precondition {
    condition     = length(local.errors) == 0
    error_message = "The settings break these rules:\n- ${join("\n- ", local.errors)}"
  }
}

output "errors" { value = local.errors }

output "schema" { value = local.schema }

output "key_maker" { value = local.key_maker }

# the rule sets teams use: {name: {injection, harmful, sensitive_data}}, and which team uses which
output "safety" {
  value = { for n, r in local.safety : n => {
    injection      = try(r.injection, "MEDIUM_AND_ABOVE")
    harmful        = try(r.harmful, "MEDIUM_AND_ABOVE")
    sensitive_data = try(r.sensitive_data, true)
  } if contains([for t, v in local.whole : try(v.safety, "")], n) }
}

output "capture" {
  value = { for t, v in local.whole : t => { days = v.capture.days, readers = try(v.capture.readers, []) } if try(v.capture, null) != null && contains(local.capture_ok, t) }
}

# the tool servers some team uses, for the gateway's config
output "tool_servers" {
  value = { for n, s in local.servers : n => { url = s.url, transport = try(s.transport, "http") } if anytrue([for t, ss in local.team_servers : contains(keys(ss), n)]) }
}

output "team_provider_tools" { value = { for t, v in local.whole : t => v.provider_tools if length(try(v.provider_tools, [])) > 0 } }

output "agents_on" { value = length(local.agent_identities) > 0 }

output "team_safety" { value = { for t, v in local.whole : t => v.safety if try(v.safety, null) != null } }

# LiteLLM will stop accepting key values chosen by the caller; until a deployment switches, every plan says so.
check "key_maker" {
  assert {
    condition     = local.key_maker == "litellm"
    error_message = "Keys are still made the 1.0.0 way (we choose the value). LiteLLM will stop accepting that: set key_maker: litellm in the catalogue. Nothing is revoked when you switch."
  }
}

# one per team, model and location; order is the failover order
output "deployments" {
  value = merge([for k, m in local.models : { for i, l in m.locations : "${k}/${l}" => {
    name     = "${m.team}-${m.alias}"
    team     = m.team
    model    = m.model
    location = l
    order    = i + 1
    project  = local.whole[m.team].project
    timeout  = try(local.catalogue.models[m.model].timeout_seconds, 45)
  } }]...)
  precondition {
    condition     = length(local.errors) == 0
    error_message = "The settings break their rules; see the teams output."
  }
}

# governed evaluation (schema 3): null when the catalogue has no evals block
output "evals" {
  value = local.evals == null ? null : {
    team       = local.eval_team
    judge      = "${local.eval_team}-${local.eval_judge}"
    suites     = local.suites
    candidates = [for a in local.eval_team_candidates : "${local.eval_team}-${a}"]
    models = { for m, c in local.catalogue.models : m => {
      status      = local.status[m]
      suites      = local.model_suites[m]
      digest      = local.model_digest[m]
      replaced_by = try(c.replaced_by, null)
    } }
    team_models = { for k, m in local.models : "${m.team}-${m.alias}" => { model = m.model, suite = m.suite, digest = local.alias_digest[k] } if m.suite != null }
  }
}

# the adapter of each kind the settings choose (schema 3; the Google Cloud adapters when not named)
output "adapters" {
  value = merge(local.default_adapters, { for k, n in local.adapter_names : k => n if contains(keys(local.installed_adapters), k) })
}

# each team's eval keys for the key step: {team: {role: {name, models (gateway model names), budget_usd}}}
output "eval_keys" {
  value = { for t, ks in local.eval_keys : t => { for r, k in ks : r => {
    name       = k.name
    models     = [for a in k.models : "${t}-${a}"]
    budget_usd = k.budget
  } } }
}

# each team's model names that are candidates: callable only by its eval keys, never by team, person or agent keys
output "candidates" {
  value = { for t, v in local.whole : t => [for a, m in v.models : "${t}-${a}" if contains(local.candidates, m.model)] if anytrue([for a, m in v.models : contains(local.candidates, m.model)]) }
}

# a retiring model still serves; every plan names the teams still using it
check "retiring_models" {
  assert {
    condition     = length(local.retiring_used) == 0
    error_message = "These team models use a retiring model; move them to its replacement: ${join(", ", local.retiring_used)}"
  }
}

output "fallbacks" {
  value = { for k, m in local.models : "${m.team}-${m.alias}" => "${m.team}-${m.fallback}" if m.fallback != null }
}
