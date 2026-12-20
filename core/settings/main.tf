# Reads the catalogue and the team files, checks them, and hands both Terraform steps the same answer. A broken rule
# stops the plan, with every broken rule listed.
terraform {
  required_version = ">= 1.11"
}

variable "dir" {
  type        = string
  description = "Folder with catalogue.yaml and teams/*.yaml"
}

variable "base_dir" {
  type        = string
  default     = null
  description = "The settings before this change (a pull request's base). With it, the plan also refuses a team adopting a stale or rejected model"
}

locals {
  catalogue = yamldecode(file("${var.dir}/catalogue.yaml"))
  teams     = { for f in fileset("${var.dir}/teams", "*.yaml") : trimsuffix(f, ".yaml") => yamldecode(file("${var.dir}/teams/${f}")) }
  required  = ["owner", "project", "residency", "models", "budget_monthly_usd", "limits", "keys", "key_days", "app_service_account"]

  # The settings name no cloud and no gateway unless they must. Every field below defaults to what 1.0.0 did, so its files
  # plan unchanged. A value this version cannot serve yet is refused here, with the reason, rather than half-applied.
  schema   = try(local.catalogue.schema, 1)
  readable = 3 # the newest settings schema this version reads
  clouds   = ["aws", "azure", "gcp", "vm"]
  # a team on the open edition's VM (cloud: vm, since 1.1.5) has no Google Cloud project or service account: its project,
  # when not given, is its own name (the folder of its keys in the files key store)
  vm_optional = ["project", "app_service_account"]
  # the AWS edition (cloud: aws): no Google Cloud project or service account either; its project, when not given, is its
  # own name (the place of its keys in the key store: <prefix>/<project>/<secret>). The Azure edition (cloud: azure,
  # 1.1.9) the same.
  projectless = ["aws", "azure", "vm"]
  providers   = local.installed_adapters.model_provider

  # adapters (schema 3): the ones installed in this release, by kind; the same names as the entry points in pyproject.toml
  # (tests/test_adapters.py keeps the two lists equal). A kind not named in the catalogue gets the Google Cloud adapter.
  installed_adapters = {
    model_provider = ["azure-openai", "bedrock", "gemini", "ollama", "vertex", "vllm"]
    guardrail      = ["azure-content-safety", "bedrock-guardrails", "classifier", "model-armor", "presidio", "rules"]
    identity       = ["google", "oidc"]
    cost_sink      = ["bigquery", "postgres"]
    evidence_store = ["azure-blob", "files", "gcs", "s3"]
    key_store      = ["aws-secrets-manager", "azure-key-vault", "files", "secret-manager"]
  }
  default_adapters = { model_provider = "vertex", guardrail = "model-armor", identity = "google", cost_sink = "bigquery", evidence_store = "gcs", key_store = "secret-manager" }
  adapters_given   = try(local.catalogue.adapters, {})
  adapter_names    = try({ for k, v in local.adapters_given : k => try(tostring(v), tostring(v.name), "") }, {})

  # people with a personal key (the developers' door): a handle from the address names their key and their secret.
  # Since 1.1.6 (D2) a member may also have `name` (the handle), `identity` {issuer: <a catalogue identity_issuers
  # name>, subject} and `email`, and be on the key desk (`keydesk: true` on the member or the team). New fields appear
  # only when set, so 1.1.5 members give exactly 1.1.5's output.
  members = { for t, v in local.whole : t => [for m in try(v.members, []) : merge({
    id        = try(tostring(m.id), try(tostring(m.email), ""))
    handle    = can(tostring(m.name)) ? tostring(m.name) : substr(trim(replace(lower(split("@", try(tostring(m.id), try(tostring(m.email), "")))[0]), "/[^a-z0-9]+/", "-"), "-"), 0, 30)
    daily_usd = try(m.daily_usd, null)
    },
    can(m.identity.issuer) ? { identity = { issuer = try(tostring(m.identity.issuer), ""), subject = try(tostring(m.identity.subject), "") } } : {},
    can(tostring(m.email)) ? { email = tostring(m.email) } : {},
    # a member without `id` has no Google account: its `id` above is its email, used to match it, never granted in IAM
    can(tostring(m.id)) ? {} : { google_account = false },
  try(tobool(m.keydesk), try(tobool(v.keydesk), false)) ? { keydesk = true } : {})] }
  key_desk_days     = try(tonumber(local.catalogue.key_desk.key_days), 7)
  member_identities = flatten([for t, ms in local.members : [for m in ms : "oidc|${m.identity.issuer}|${m.identity.subject}" if can(m.identity)]])
  keydesk_on        = anytrue(flatten([for t, ms in local.members : [for m in ms : can(m.keydesk)]]))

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

  # agents: a named entry with its own identity, budget and limits; stopped blocks its key at once. Since 1.1.6 the
  # identity is the Google service account (a string, as in 1.1.5) or an OIDC identity {issuer: <a catalogue
  # identity_issuers name>, subject: <the token's sub>}, whose map key is "oidc|<issuer>|<subject>" (no email holds
  # "|"). `models` (1.1.6): the agent's own model names; required for an OIDC agent; unset on a Google agent keeps the
  # team's models, as in 1.1.5. New fields appear only when set, so 1.1.5 settings give exactly 1.1.5's output.
  agents = { for t, v in local.whole : t => [for g in try(v.agents, []) : merge({
    name      = try(g.name, "")
    identity  = can(tostring(g.identity)) ? tostring(g.identity) : (can(g.identity.issuer) ? "oidc|${try(tostring(g.identity.issuer), "")}|${try(tostring(g.identity.subject), "")}" : "")
    owner     = try(g.owner, v.owner)
    daily_usd = try(g.daily_usd, null)
    rpm       = try(g.rpm, null)
    stopped   = try(g.stopped, false)
    calls     = try(g.calls_per_task, null) # calls per X-Task-Id, a day
    tools     = try(g.tools, {})            # {server: [tool]}: within the team's tool_servers
    },
    can(g.identity.issuer) ? { oidc = { issuer = try(tostring(g.identity.issuer), ""), subject = try(tostring(g.identity.subject), "") } } : {},
  can(g.models) ? { models = try([for m in g.models : tostring(m)], []) } : {})] }
  # OIDC issuers (1.1.6, D1): the catalogue's allow-list; the oidc adapter checks the same rules when it loads
  issuer_list    = try(local.catalogue.identity_issuers, [])
  issuers        = { for e in local.issuer_list : try(tostring(e.name), "") => e... }
  bad_algorithms = ["NONE", "HS256", "HS384", "HS512"]
  # tool servers (MCP): listed in the catalogue, allowed per team with the tools it may call ("*" for all)
  servers          = try(local.catalogue.tool_servers, {})
  team_servers     = { for t, v in local.whole : t => try(v.tool_servers, {}) }
  agent_identities = flatten([for t, gs in local.agents : [for g in gs : g.identity]])

  # provider tools (they act outside the network): named in the catalogue with a reason, a residency note and a price
  provider_tools = try(local.catalogue.provider_tools, {})

  # Who chooses a key's value: LiteLLM (schema 2 and later), or we do, as 1.0.0 did (schema 1, until switched).
  key_maker = try(local.catalogue.key_maker, local.schema >= 2 ? "litellm" : "terraform")
  # keys_follow_team (off by default, any schema): the key step keeps every existing team, person and agent key's model
  # list in step with the team file (models given are added, models taken away removed). Off: as in 1.1, a key keeps the
  # models it was made with (only withdrawn models leave it and come back).
  keys_follow_team = try(local.catalogue.keys_follow_team, false)

  # a file with a missing field is reported once, and left out of the other checks
  whole = { for t, v in local.teams : t => merge(v, contains(local.projectless, try(v.cloud, "gcp")) && !can(v.project) ? { project = t } : {})
  if alltrue([for f in local.required : contains(keys(v), f) || (contains(local.projectless, try(v.cloud, "gcp")) && contains(local.vm_optional, f))]) }

  models = merge([for t, v in local.whole : { for a, m in v.models : "${t}/${a}" => {
    team        = t
    alias       = a
    residency   = v.residency
    model       = m.model
    locations   = m.locations
    fallback    = try(m.fallback, null)
    suite       = try(m.suite, null)
    stale_until = try(m.stale_until, null)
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
  eval_roles       = ["candidate", "judge", "redteam", "retest"]
  eval_key_name    = "^[a-z][a-z0-9-]{1,19}_(candidate|judge|redteam|retest)$" # team_role: valid for LiteLLM and the filter
  judge_model      = try(local.whole[local.eval_team].models[local.eval_judge].model, null)
  eval_types       = ["qualification", "retest"]
  triggers         = ["new_model", "suite_changed", "judge_changed", "model_version_changed", "manual_revalidation", "scheduled"]
  # stale evidence (founder, 2026-11-30): a stale model keeps serving until its deadline: its own stale_until, else
  # evals.changed (the date of the change, written by the change's pull request) plus evals.stale_days (14). A rejected
  # model that passed before (a failed re-test) gets its own grace period: evals.stale_days from the failed summary's
  # timestamp, or its stale_until if that is later.
  stale_days       = try(tonumber(local.evals.stale_days), 14)
  evals_changed    = try(tostring(local.evals.changed), null)
  changed_deadline = try(timeadd("${local.evals_changed}T00:00:00Z", "${local.stale_days * 24}h"), null)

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

  # what approves a model: the newest verdict for its evaluation configuration as it is now (src/onedoorai/evidence.py).
  # The configuration digest covers the suites (thresholds, limits, arguments), the task and sample files in the settings
  # folder, the judge, the provider model and the guardrail: a pass for an older configuration never approves a changed one.
  model_suites = { for m, c in local.catalogue.models : m => try([for n in c.suites : tostring(n)], []) }
  suites_ok    = { for m, c in local.catalogue.models : m => !can(c.suites) || can([for n in c.suites : tostring(n)]) }
  judge_digest = local.evals == null ? null : { alias = "${coalesce(local.eval_team, "-")}-${coalesce(local.eval_judge, "-")}", model = local.judge_model }
  eval_safety  = try(tostring(local.teams[local.eval_team].safety), null)
  guardrail_digest = {
    adapter  = merge(local.default_adapters, local.adapter_names)["guardrail"]
    rule_set = local.eval_safety
    rules    = local.eval_safety == null ? null : try(local.safety[local.eval_safety], null)
  }
  provider_of   = { for m, c in local.catalogue.models : m => { provider = try(tostring(c.provider), "vertex"), model = m } }
  model_entries = { for m, c in local.catalogue.models : m => flatten([for n in local.model_suites[m] : try(concat(local.suites[n], []), [])]) }
  alias_entries = { for k, m in local.models : k => try(concat(m.suite, []), []) if m.suite != null }
  entry_paths = { for k, es in merge(local.model_entries, local.alias_entries) : k => distinct(compact(flatten([for e in es :
  concat([try(split("@", tostring(e.task))[0], "")], [for a, v in try(tomap(e.args), {}) : try(tostring(v), "")])]))) }
  files_of     = { for k, ps in local.entry_paths : k => { for p in ps : p => filesha256("${var.dir}/${p}") if try(fileexists("${var.dir}/${p}"), false) } }
  model_digest = { for m, c in local.catalogue.models : m => try("sha256:${sha256(jsonencode({ files = local.files_of[m], guardrail = local.guardrail_digest, judge = local.judge_digest, model = local.provider_of[m], suites = { for n in local.model_suites[m] : n => local.suites[n] } }))}", null) }
  alias_digest = { for k, m in local.models : k => "sha256:${sha256(jsonencode({ files = local.files_of[k], guardrail = local.guardrail_digest, judge = local.judge_digest, model = try(local.provider_of[m.model], { provider = "vertex", model = m.model }), suite = m.suite }))}" if m.suite != null }

  # the summaries, append-only: evidence/<model>/<UTC timestamp>.json and evidence/teams/<team>/<alias>/<UTC timestamp>.json
  stamp = "^[0-9]{8}T[0-9]{6}Z\\.json$"
  # each summary with its file's timestamp (at, RFC 3339): a failed re-test's grace period counts from it
  stamp_time      = "/^([0-9]{4})([0-9]{2})([0-9]{2})T([0-9]{2})([0-9]{2})([0-9]{2})Z\\.json$/"
  stamp_rfc       = "$1-$2-$${3}T$4:$5:$${6}Z" # braces: "$3T" would name a group "3T"
  model_summaries = { for m in keys(local.catalogue.models) : m => [for f in sort(fileset(var.dir, "evidence/${m}/*.json")) : { s = try(jsondecode(file("${var.dir}/${f}")), null), at = replace(basename(f), local.stamp_time, local.stamp_rfc) } if can(regex(local.stamp, basename(f)))] }
  team_summaries  = { for k, m in local.models : k => [for f in sort(fileset(var.dir, "evidence/teams/${k}/*.json")) : { s = try(jsondecode(file("${var.dir}/${f}")), null), at = replace(basename(f), local.stamp_time, local.stamp_rfc) } if can(regex(local.stamp, basename(f)))] if m.suite != null }
  # the verdicts (passed, failed) for the configuration as it is now, oldest first; errors and incomplete runs are no verdict
  model_verdicts = { for m, ss in local.model_summaries : m => [for x in ss : { status = x.s.status, at = x.at } if try(x.s.format == 1 && x.s.model == m && x.s.suite_digest == local.model_digest[m] && contains(["passed", "failed"], x.s.status) && contains(local.eval_types, x.s.evaluation_type) && contains(local.triggers, x.s.trigger), false)] }
  model_passed   = { for m, ss in local.model_summaries : m => anytrue([for x in ss : try(x.s.format == 1 && x.s.model == m && x.s.status == "passed" && contains(local.eval_types, x.s.evaluation_type) && contains(local.triggers, x.s.trigger), false)]) }
  team_verdicts  = { for k, ss in local.team_summaries : k => [for x in ss : { status = x.s.status, at = x.at } if try(x.s.format == 1 && x.s.model == local.models[k].model && x.s.suite_digest == local.alias_digest[k] && contains(["passed", "failed"], x.s.status) && contains(local.eval_types, x.s.evaluation_type) && contains(local.triggers, x.s.trigger), false)] }
  team_passed    = { for k, ss in local.team_summaries : k => anytrue([for x in ss : try(x.s.format == 1 && x.s.model == local.models[k].model && x.s.status == "passed" && contains(local.eval_types, x.s.evaluation_type) && contains(local.triggers, x.s.trigger), false)]) }

  # the state: approved | stale | rejected | pending (src/onedoorai/evidence.py says what each means)
  needs_evidence = { for m, c in local.catalogue.models : m => try(c.status, "") == "approved" && local.evals != null && length(local.model_suites[m]) > 0 }
  model_last     = { for m, v in local.model_verdicts : m => length(v) == 0 ? "" : v[length(v) - 1].status }
  model_last_at  = { for m, v in local.model_verdicts : m => length(v) == 0 ? null : v[length(v) - 1].at }
  model_state = { for m, c in local.catalogue.models : m => (
    local.status[m] == "candidate" ? (local.model_last[m] == "failed" ? "rejected" : "pending") :
    !local.needs_evidence[m] ? "approved" :
    local.model_last[m] == "failed" ? "rejected" :
    local.model_last[m] == "passed" ? "approved" :
    local.model_passed[m] ? "stale" : "pending"
  ) }
  team_last    = { for k, v in local.team_verdicts : k => length(v) == 0 ? "" : v[length(v) - 1].status }
  team_last_at = { for k, v in local.team_verdicts : k => length(v) == 0 ? null : v[length(v) - 1].at }
  team_state   = { for k, v in local.team_verdicts : k => local.evals == null ? "pending" : local.team_last[k] == "failed" ? "rejected" : local.team_last[k] == "passed" ? "approved" : local.team_passed[k] ? "stale" : "pending" }
  # the deadline of a stale or rejected model (it serves until then). Stale: its own stale_until, else evals.changed +
  # stale_days. Rejected (a failed re-test of a model that passed before): stale_days from the failed summary's timestamp,
  # or its own stale_until when that is later, so a re-test failing long after the last change still has a grace period.
  model_until    = { for m, c in local.catalogue.models : m => try("${tostring(c.stale_until)}T00:00:00Z", null) }
  team_until     = { for k, m in local.models : k => try("${tostring(m.stale_until)}T00:00:00Z", null) }
  model_grace    = { for m, at in local.model_last_at : m => try(timeadd(at, "${local.stale_days * 24}h"), null) if local.model_last[m] == "failed" }
  team_grace     = { for k, at in local.team_last_at : k => try(timeadd(at, "${local.stale_days * 24}h"), null) if local.team_last[k] == "failed" }
  model_deadline = { for m, st in local.model_state : m => st == "rejected" ? (try(timecmp(local.model_until[m], local.model_grace[m]) > 0, false) ? local.model_until[m] : local.model_grace[m]) : coalesce(local.model_until[m], local.changed_deadline, "none") if contains(["stale", "rejected"], st) && local.needs_evidence[m] && local.model_passed[m] }
  # a team model's own suite that failed gets the same grace period, also when it never passed: the alias was serving
  # before its suite was tested (founder, 1 December 2026)
  team_deadline = { for k, st in local.team_state : k => st == "rejected" ? (try(timecmp(local.team_until[k], local.team_grace[k]) > 0, false) ? local.team_until[k] : local.team_grace[k]) : coalesce(local.team_until[k], local.changed_deadline, "none") if(st == "stale" && local.team_passed[k]) || st == "rejected" }
  model_past    = { for m, d in local.model_deadline : m => d != "none" && try(timecmp(plantimestamp(), d) > 0, true) }
  team_past     = { for k, d in local.team_deadline : k => d != "none" && try(timecmp(plantimestamp(), d) > 0, true) }
  # past its deadline, a model is no longer served: its team models leave the deployments, and the key step takes them off
  # the keys' model lists (output withdrawn); every other model deploys
  refused_models  = [for m, p in local.model_past : m if p]
  refused_aliases = [for k, p in local.team_past : k if p]
  served          = { for k, m in local.models : k => m if !contains(local.refused_models, m.model) && !contains(local.refused_aliases, k) }
  stale_notes = concat(
    [for m, d in local.model_deadline : "${m} (stale): ${local.model_past[m] ? "its deadline ${substr(d, 0, 10)} has passed: no longer served" : "serving until ${substr(d, 0, 10)}"}" if d != "none" && local.model_state[m] == "stale"],
    [for k, d in local.team_deadline : "${k} (stale): ${local.team_past[k] ? "its deadline ${substr(d, 0, 10)} has passed: no longer served" : "serving until ${substr(d, 0, 10)}"}" if d != "none" && local.team_state[k] == "stale"],
  )
  # a failed re-test: loud, naming the model, the teams on it and the date
  model_users = { for m in keys(local.catalogue.models) : m => [for k, x in local.models : k if x.model == m] }
  rejected_notes = concat(
    [for m, d in local.model_deadline : "REJECTED ${m}: its re-test failed on ${try(substr(local.model_last_at[m], 0, 10), "?")}; teams on it: ${length(local.model_users[m]) == 0 ? "none" : join(", ", local.model_users[m])}; ${local.model_past[m] ? "its deadline ${try(substr(d, 0, 10), "?")} has passed: no longer served" : "serving until ${try(substr(d, 0, 10), "?")}, then no longer served"}" if local.model_state[m] == "rejected"],
    [for k, d in local.team_deadline : "REJECTED ${k} (its own suite on '${local.models[k].model}'): its re-test failed on ${try(substr(local.team_last_at[k], 0, 10), "?")}; ${local.team_past[k] ? "its deadline ${try(substr(d, 0, 10), "?")} has passed: no longer served" : "serving until ${try(substr(d, 0, 10), "?")}, then no longer served"}" if local.team_state[k] == "rejected"],
  )
  # adopting: a team model on a stale or rejected model that the base settings did not have (only with base_dir)
  base_files  = var.base_dir == null ? [] : sort(fileset("${var.base_dir}/teams", "*.yaml"))
  base_teams  = { for f in local.base_files : trimsuffix(f, ".yaml") => try(yamldecode(file("${var.base_dir}/teams/${f}")), {}) }
  base_models = merge({}, [for t, v in local.base_teams : { for a, m in try(v.models, {}) : "${t}/${a}" => try(tostring(m.model), "") }]...)
  approved_ok = [for m, st in local.status : m if st == "approved"]

  # a change to a model's suites, the judge or a model's provider model makes its evidence stale; the pull request making
  # it must set (or move) evals.changed to a date, so the deadline is written in the settings (only with base_dir)
  base_catalogue = var.base_dir == null ? null : try(yamldecode(file("${var.base_dir}/catalogue.yaml")), null)
  base_evals     = try(local.base_catalogue.evals, null)
  base_judge = local.base_evals == null ? null : {
    alias = "${try(tostring(local.base_evals.team), "-")}-${try(tostring(local.base_evals.judge), "-")}"
    model = try(tostring(local.base_teams[tostring(local.base_evals.team)].models[tostring(local.base_evals.judge)].model), null)
  }
  judge_moved = local.evals != null && local.base_evals != null && jsonencode(local.base_judge) != jsonencode(local.judge_digest)
  # the date moved in this change, or it is already today's (a second change on the same day; live test, 1 December 2026)
  date_moved     = local.evals_changed != null && (local.evals_changed != try(tostring(local.base_evals.changed), null) || local.evals_changed == formatdate("YYYY-MM-DD", plantimestamp()))
  base_approved  = [for m, c in try(local.base_catalogue.models, {}) : m if try(c.status, "") == "approved" && length(try(c.suites, [])) > 0]
  base_suites_of = { for m in local.base_approved : m => jsonencode({ for n in try([for n in local.base_catalogue.models[m].suites : tostring(n)], []) : n => try(local.base_evals.suites[n], null) }) }
  base_provider  = { for m, c in try(local.base_catalogue.models, {}) : m => try(tostring(c.provider), "vertex") }
  suites_of      = { for m in keys(local.catalogue.models) : m => jsonencode({ for n in local.model_suites[m] : n => try(local.suites[n], null) }) }
  # the task and sample files the base's suites name, read in the base (since 1.1.4: a change to a task or sample file
  # alone also makes evidence stale, as the suite digest says, so it needs evals.changed too)
  base_entry_paths = merge(
    { for m in local.base_approved : m => distinct(compact(flatten([for n in try([for n in local.base_catalogue.models[m].suites : tostring(n)], []) : [for e in try(concat(local.base_evals.suites[n], []), []) :
    concat([try(split("@", tostring(e.task))[0], "")], [for a, v in try(tomap(e.args), {}) : try(tostring(v), "")])]]))) },
    merge({}, [for t, v in local.base_teams : { for a, m in try(v.models, {}) : "${t}/${a}" => distinct(compact(flatten([for e in try(concat(m.suite, []), []) :
    concat([try(split("@", tostring(e.task))[0], "")], [for x, y in try(tomap(e.args), {}) : try(tostring(y), "")])]))) if try(m.suite, null) != null }]...),
  )
  base_files_of = { for k, ps in local.base_entry_paths : k => { for p in ps : p => filesha256("${var.base_dir}/${p}") if try(fileexists("${var.base_dir}/${p}"), false) } }
  config_moved = local.base_evals == null || local.evals == null ? {} : merge(
    { for m, c in local.catalogue.models : "catalogue: model '${m}'" => compact([
      local.judge_moved ? "the judge" : "",
      local.base_suites_of[m] != local.suites_of[m] ? "its suites" : "",
      jsonencode(try(local.base_files_of[m], {})) != jsonencode(try(local.files_of[m], {})) ? "its task or sample files" : "",
      local.base_provider[m] != local.provider_of[m].provider ? "its provider model" : "",
    ]) if local.needs_evidence[m] && contains(local.base_approved, m) },
    { for k, m in local.models : k => compact([
      local.judge_moved ? "the judge" : "",
      jsonencode(try(local.base_teams[m.team].models[m.alias].suite, null)) != jsonencode(m.suite) ? "its own suite" : "",
      jsonencode(try(local.base_files_of[k], {})) != jsonencode(try(local.files_of[k], {})) ? "its own suite's task or sample files" : "",
      try(local.base_provider[m.model], "") != local.provider_of[m.model].provider ? "its model's provider model" : "",
    ]) if m.suite != null && try(local.base_teams[m.team].models[m.alias].suite, null) != null && try(local.base_models[k], "") == m.model && contains(keys(local.provider_of), m.model) },
  )

  # eval keys: {team: {role: {name, models (the team's model names), budget}}}; only the eval team may have them
  # "*candidates": the team's models on candidates; "*approved": on approved models, the judge's own alias left out
  eval_keys = { for t, v in local.whole : t => { for r, x in v.eval_keys : r => {
    name       = "${t}_${r}"
    candidates = try(x.models == "*candidates", false)
    approved   = try(x.models == "*approved", false)
    models = (try(x.models == "*candidates", false) ? [for a, m in v.models : a if contains(local.candidates, m.model)] :
      try(x.models == "*approved", false) ? [for a, m in v.models : a if contains(local.approved_ok, m.model) && a != local.eval_judge] :
    try([for a in x.models : tostring(a)], []))
    models_ok = try(x.models == "*candidates", false) || try(x.models == "*approved", false) || can([for a in x.models : tostring(a)])
    budget    = try(tonumber(x.budget_usd), null)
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
    [for m, c in local.catalogue.models : "catalogue: model '${m}' price is {input, output}, USD per million tokens, 0 or more" if can(c.price) && !can(c.price.gpu_hour_usd) && !try(c.price.input >= 0 && c.price.output >= 0, false)],
    # 1.1.6 (D7, D8): vLLM models, and a price derived from GPU hours (an estimate, never a bill; vllm only)
    [for m, c in local.catalogue.models : "catalogue: model '${m}': a price from gpu_hour_usd is for provider vllm only" if can(c.price.gpu_hour_usd) && try(c.provider, "vertex") != "vllm"],
    [for m, c in local.catalogue.models : "catalogue: model '${m}': a derived price needs estimated_on (YYYY-MM-DD): it is an estimate, never a bill" if can(c.price.gpu_hour_usd) && !can(regex("^[0-9]{4}-[0-9]{2}-[0-9]{2}$", tostring(c.price.estimated_on)))],
    [for m, c in local.catalogue.models : "catalogue: model '${m}': a derived price needs basis (how tokens_per_hour was estimated)" if can(c.price.gpu_hour_usd) && trimspace(try(tostring(c.price.basis), "")) == ""],
    [for m, c in local.catalogue.models : "catalogue: model '${m}': gpu_hour_usd is 0 or more and tokens_per_hour above 0" if can(c.price.gpu_hour_usd) && !try(c.price.gpu_hour_usd >= 0 && c.price.tokens_per_hour > 0, false)],
    [for m, c in local.catalogue.models : "catalogue: model '${m}': endpoint is vLLM's address, https://host[:port]" if try(c.provider, "") == "vllm" && !can(regex("^https?://[^/[:space:]]+", tostring(c.endpoint)))],
    [for m, c in local.catalogue.models : "catalogue: model '${m}': licence is required (an SPDX id such as Apache-2.0, or other:<name>)" if try(c.provider, "") == "vllm" && !can(regex("^([A-Za-z0-9][A-Za-z0-9.+-]*|other:[^[:space:]].*)$", tostring(c.licence)))],
    [for m, c in local.catalogue.models : "catalogue: model '${m}': key_env is VLLM_API_KEY or VLLM_API_KEY_<NAME>" if can(c.key_env) && !can(regex("^VLLM_API_KEY(_[A-Z0-9]+)?$", tostring(c.key_env)))],
    [for m, c in local.catalogue.models : "catalogue: model '${m}' sets ${join(", ", [for f in ["endpoint", "served_name", "licence", "key_env"] : f if can(c[f])])}, which are for provider vllm only" if try(c.provider, "vertex") != "vllm" && anytrue([for f in ["endpoint", "served_name", "licence", "key_env"] : can(c[f])])],
    [for m in local.candidates : "catalogue: model '${m}' is a candidate: that needs the evals block (an eval team to test it)" if local.evals == null],
    # evidence before approval: a model that says status: approved, and a team model with its own suite
    [for m, c in local.catalogue.models : "catalogue: model '${m}' says status: approved, which needs the evals block" if try(c.status, "") == "approved" && local.evals == null],
    [for m, c in local.catalogue.models : "catalogue: model '${m}' says status: approved but names no suites it passed" if try(c.status, "") == "approved" && local.evals != null && length(local.model_suites[m]) == 0],
    [for m, c in local.catalogue.models : "catalogue: model '${m}' is approved without passing evidence for its evaluation configuration: settings/evidence/${m}/ needs a passed summary for suite digest ${coalesce(local.model_digest[m], "-")}" if local.needs_evidence[m] && (local.model_state[m] == "pending" || (local.model_state[m] == "rejected" && !local.model_passed[m]))],
    [for k, m in local.models : "${k}: a model's own suite needs the catalogue's evals block" if m.suite != null && local.evals == null],
    # a team model's own suite: an alias that moves to another model needs a pass for its configuration after the move
    # (only with base_dir, the pull request's base); an untested suite on an alias that keeps its model only warns
    # (check untested_team_suites): it serves, the gate tests it after the merge (founder, 1 December 2026)
    [for k, st in local.team_state : "${k}: moves from model '${try(local.base_models[k], "?")}' to '${local.models[k].model}': its own suite needs a passed summary for the configuration after the move (settings/evidence/teams/${k}/, suite digest ${local.alias_digest[k]}); test it with the gate on the new model first (<team>/<alias>:<model>)" if local.evals != null && st != "approved" && try(local.base_models[k], "") != "" && try(local.base_models[k], "") != local.models[k].model],
    # stale evidence: a deadline is needed (a date in the settings, so the plan is the same wherever it runs)
    local.evals != null && local.evals_changed != null && local.changed_deadline == null ? ["catalogue: evals.changed is a date, YYYY-MM-DD"] : [],
    local.evals != null && !try(local.stale_days >= 1 && floor(local.stale_days) == local.stale_days, false) ? ["catalogue: evals.stale_days is a whole number of days, 1 or more"] : [],
    [for m, c in local.catalogue.models : "catalogue: model '${m}' stale_until is a date, YYYY-MM-DD" if can(c.stale_until) && !can(timeadd("${try(tostring(c.stale_until), "x")}T00:00:00Z", "0h"))],
    [for m, d in local.model_deadline : "catalogue: model '${m}' is ${local.model_state[m]} (its evidence is not for its evaluation configuration as it is now) and has no deadline: set evals.changed to the date of this change, or stale_until on the model" if d == "none"],
    [for k, d in local.team_deadline : "${k}: its own suite is ${local.team_state[k]} and has no deadline: set evals.changed to the date of this change, or stale_until on the team model" if d == "none"],
    # with base_dir (a pull request): a change that makes evidence stale sets (or moves) evals.changed in the same change
    [for k, what in local.config_moved : "${k}: this change alters ${join(", ", what)}, so its evidence is stale: set evals.changed to today's date (YYYY-MM-DD) in this pull request; it keeps serving until evals.changed + evals.stale_days (${local.stale_days}), then stops unless re-tested" if length(what) > 0 && !local.date_moved],
    # no team adopts a stale or rejected model (with base_dir: the settings before this change)
    [for k, m in local.models : "${k}: model '${m.model}' is ${local.model_state[m.model]}: no team may start using it until it is approved again" if var.base_dir != null && m.team != local.eval_team && contains(["stale", "rejected"], try(local.model_state[m.model], "")) && try(local.base_models[k], "") != m.model],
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
    flatten([for t, ks in local.eval_keys : [for r, k in ks : "${t}: eval key '${r}' models is \"*candidates\", \"*approved\" or a list of the team's models" if !k.models_ok]]),
    # the candidate key calls candidates only; the retest key approved models only (enforced by the keys' model lists)
    flatten([for t, ks in local.eval_keys : [for r, k in ks : "${t}: the candidate key calls candidates only, not \"*approved\"" if r == "candidate" && k.approved]]),
    flatten([for t, ks in local.eval_keys : [for r, k in ks : [for a in k.models : "${t}: the candidate key calls candidates only: '${a}' is on '${local.whole[t].models[a].model}', which is not a candidate" if r == "candidate" && contains(keys(local.whole[t].models), a) && !contains(local.candidates, try(local.whole[t].models[a].model, ""))]]]),
    flatten([for t, ks in local.eval_keys : [for r, k in ks : "${t}: the retest key calls approved models only, not \"*candidates\"" if r == "retest" && k.candidates]]),
    flatten([for t, ks in local.eval_keys : [for r, k in ks : [for a in k.models : "${t}: the retest key calls approved models only: '${a}' is on '${local.whole[t].models[a].model}', which is ${try(local.status[local.whole[t].models[a].model], "not in the catalogue")}" if r == "retest" && contains(keys(local.whole[t].models), a) && try(local.status[local.whole[t].models[a].model], "") != "approved"]]]),
    flatten([for t, ks in local.eval_keys : [for r, k in ks : [for a in k.models : "${t}: eval key '${r}' names '${a}', which is not one of the team's models" if !contains(keys(local.whole[t].models), a)]]]),
    flatten([for t, ks in local.eval_keys : [for r, k in ks : "${t}: eval key '${r}' budget_usd must be above 0 and at most the team's budget" if !try(k.budget > 0 && k.budget <= local.whole[t].budget_monthly_usd, false)]]),
    flatten([for t, ks in local.eval_keys : [for r, k in ks : "${t}: the judge is never graded: the judge key may not call candidates" if r == "judge" && (k.candidates || length(setintersection(toset(k.models), toset(local.eval_team_candidates))) > 0)]]),
    flatten([for t, ks in local.eval_keys : [for r, k in ks : "${t}: the judge is never graded: the ${r} key may not call the judge '${local.eval_judge}'" if r != "judge" && contains(k.models, coalesce(local.eval_judge, "-"))]]),
  )

  errors = concat(
    contains(["litellm", "terraform"], local.key_maker) ? [] : ["catalogue: key_maker is litellm or terraform, not '${local.key_maker}'"],
    can(tobool(local.keys_follow_team)) ? [] : ["catalogue: keys_follow_team is true or false"],
    local.schema > local.readable ? ["catalogue: settings schema ${local.schema} needs a newer gateway; this version reads up to ${local.readable}"] : [],
    [for t, v in local.whole : "${t}: cloud '${try(v.cloud, "gcp")}' is not available (available: ${join(", ", local.clouds)})" if !contains(local.clouds, try(v.cloud, "gcp"))],
    [for m, c in local.catalogue.models : "catalogue: model '${m}' has provider '${try(c.provider, "vertex")}', not available (available: ${join(", ", local.providers)})" if !contains(local.providers, try(c.provider, "vertex"))],
    [for t, v in local.teams : "${t}: missing ${join(", ", setsubtract(setsubtract(local.required, keys(v)), contains(local.projectless, try(v.cloud, "gcp")) ? local.vm_optional : []))}${!can(v.cloud) && length(setsubtract(setsubtract(local.required, keys(v)), local.vm_optional)) == 0 ? " (a team on the open edition's machine says cloud: vm and needs neither)" : ""}" if !contains(keys(local.whole), t)],
    [for t in keys(local.teams) : "${t}: a team name is 2 to 20 lower-case letters, digits and hyphens" if !can(regex("^[a-z][a-z0-9-]{1,19}$", t))],
    [for t, v in local.whole : "${t}: residency '${v.residency}' is not in the catalogue" if !contains(keys(local.catalogue.residency), v.residency)],
    [for t, v in local.whole : "${t}: residency '${v.residency}' needs the team in approved_teams" if !contains(try(local.catalogue.residency[v.residency].approved_teams, [t]), t)],
    [for k, m in local.models : "${k}: model '${m.model}' is not in the catalogue" if !contains(keys(local.catalogue.models), m.model)],
    [for k, m in local.models : "${k}: model '${m.model}' is past its review date" if contains(keys(local.catalogue.models), m.model) && try(timecmp(plantimestamp(), "${local.catalogue.models[m.model].review_by}T00:00:00Z") > 0, true)],
    [for k, m in local.models : "${k}: no location" if length(m.locations) == 0],
    # the AWS edition: a Bedrock model runs only for a team on AWS (cloud: aws), where the door's task role may call it
    [for k, m in local.models : "${k}: model '${m.model}' is a Bedrock model, served only to a team with cloud: aws" if try(local.provider_of[m.model].provider, "") == "bedrock" && try(local.whole[m.team].cloud, "gcp") != "aws"],
    # the Azure edition: an Azure OpenAI model runs only for a team on Azure (cloud: azure), where the door's identity may call it
    [for k, m in local.models : "${k}: model '${m.model}' is an Azure OpenAI model, served only to a team with cloud: azure" if try(local.provider_of[m.model].provider, "") == "azure-openai" && try(local.whole[m.team].cloud, "gcp") != "azure"],
    flatten([for k, m in local.models : [for l in m.locations : "${k}: model '${m.model}' is not offered in '${l}'" if !contains(try(local.catalogue.models[m.model].locations, [l]), l)]]),
    flatten([for k, m in local.models : [for l in m.locations : "${k}: location '${l}' is outside residency '${m.residency}'" if !contains(try(local.catalogue.residency[m.residency].locations, [l]), l)]]),
    [for k, m in local.models : "${k}: fallback '${m.fallback}' is not another model of the team" if m.fallback != null && (m.fallback == m.alias || !contains(keys(local.models), "${m.team}/${coalesce(m.fallback, "-")}"))],
    [for t, v in local.whole : "${t}: the budget must be above 0 and at most ${local.catalogue.limits.max_monthly_usd} USD a month" if !try(v.budget_monthly_usd > 0 && v.budget_monthly_usd <= local.catalogue.limits.max_monthly_usd, false)],
    [for t, v in local.whole : "${t}: limits need rpm and tpm above 0" if !try(v.limits.rpm > 0 && v.limits.tpm > 0, false)],
    [for t, v in local.whole : "${t}: key_days must be between 1 and ${local.catalogue.limits.max_key_days}" if !try(v.key_days >= 1 && v.key_days <= local.catalogue.limits.max_key_days, false)],
    [for t, v in local.whole : "${t}: keys must be one or more different whole numbers" if !try(length(v.keys) > 0 && length(distinct(v.keys)) == length(v.keys) && alltrue([for k in v.keys : k >= 1 && floor(k) == k]), false)],
    flatten([for t, ms in local.members : [for m in ms : "${t}: a member's id is an email address, not '${m.id}'" if !can(regex("^[^@\\s]+@[^@\\s]+$", m.id)) && !(can(m.identity) && m.id == "")]]),
    flatten([for t, ms in local.members : [for m in ms : "${t}: member name '${m.handle}' is 2 to 30 lower-case letters, digits and hyphens" if !can(regex("^[a-z][a-z0-9-]{1,29}$", m.handle))]]),
    flatten([for t, ms in local.members : [for m in ms : "${t}: member '${m.handle}' names issuer '${m.identity.issuer}', which is not in the catalogue's identity_issuers" if can(m.identity) && !contains(keys(local.issuers), try(m.identity.issuer, ""))]]),
    flatten([for t, ms in local.members : [for m in ms : "${t}: member '${m.handle}' needs a subject in its identity" if can(m.identity) && try(length(m.identity.subject) == 0, true)]]),
    flatten([for t, ms in local.members : [for m in ms : "${t}: member '${m.handle}' signs in with issuer '${m.identity.issuer}', which has no keydesk_audience" if can(m.identity) && contains(keys(local.issuers), try(m.identity.issuer, "")) && try(local.issuers[m.identity.issuer][0].keydesk_audience, null) == null]]),
    flatten([for t, ms in local.members : [for i in distinct([for m in ms : "oidc|${m.identity.issuer}|${m.identity.subject}" if can(m.identity)]) : "${t}: identity '${i}' is on two members" if length([for m in ms : 1 if can(m.identity) && "oidc|${try(m.identity.issuer, "")}|${try(m.identity.subject, "")}" == i]) > 1]]),
    [for i in distinct(local.member_identities) : "identity '${i}' is both a member and an agent: people and agents sign in separately" if contains(local.agent_identities, i)],
    flatten([for t, ms in local.members : [for m in ms : "${t}: member '${m.handle}' is on the key desk and needs an identity or an email to be matched" if can(m.keydesk) && !can(m.identity) && !can(m.email) && m.id == ""]]),
    local.key_desk_days >= 1 && local.key_desk_days <= 30 && floor(local.key_desk_days) == local.key_desk_days ? [] : ["catalogue: key_desk.key_days is a whole number of days, 1 to 30"],
    [for n, es in local.issuers : "catalogue: identity issuer '${n}': single_tenant is refused on a multi-tenant issuer (common, organizations, consumers)" if try(tobool(es[0].single_tenant), false) && can(regex("/(common|organizations|consumers)(/|$)", es[0].issuer))],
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
    flatten([for t, v in local.whole : [for r in try(v.capture.readers, []) : "${t}: a capture reader is user:, group: or serviceAccount:, not '${r}'" if !contains(["aws", "azure"], try(v.cloud, "gcp")) && !can(regex("^(user|group|serviceAccount):", r))]]),
    # on Azure the words are in a Blob container: a reader is an Entra ID user, group or managed identity, by object ID
    flatten([for t, v in local.whole : [for r in try(v.capture.readers, []) : "${t}: on Azure a capture reader is an Entra ID object ID (00000000-0000-0000-0000-000000000000), not '${r}'" if try(v.cloud, "gcp") == "azure" && !can(regex("^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", r))]]),
    # on AWS the words are in an S3 bucket: a reader is an IAM role or user
    flatten([for t, v in local.whole : [for r in try(v.capture.readers, []) : "${t}: on AWS a capture reader is an IAM role or user ARN (arn:aws:iam::<account>:role/<name>), not '${r}'" if try(v.cloud, "gcp") == "aws" && !can(regex("^arn:aws[a-z-]*:iam::[0-9]{12}:(role|user)/.+$", r))]]),
    flatten([for t, gs in local.agents : [for g in gs : "${t}: an agent's name is 2 to 30 lower-case letters, digits and hyphens, not '${g.name}'" if !can(regex("^[a-z][a-z0-9-]{1,29}$", g.name))]]),
    flatten([for t, gs in local.agents : [for g in gs : "${t}: agent '${g.name}' needs its own service account as identity, not '${g.identity}'" if !can(g.oidc) && !can(regex("^[a-z0-9-]+@[a-z0-9-]+\\.iam\\.gserviceaccount\\.com$", g.identity))]]),
    flatten([for t, gs in local.agents : [for g in gs : "${t}: agent '${g.name}' names issuer '${g.oidc.issuer}', which is not in the catalogue's identity_issuers" if can(g.oidc) && !contains(keys(local.issuers), try(g.oidc.issuer, ""))]]),
    flatten([for t, gs in local.agents : [for g in gs : "${t}: agent '${g.name}' needs a subject (what the provider puts in the token's sub)" if can(g.oidc) && try(length(g.oidc.subject) == 0, true)]]),
    flatten([for t, gs in local.agents : [for g in gs : "${t}: agent '${g.name}' signs in with issuer '${g.oidc.issuer}', which has no door_audience" if can(g.oidc) && contains(keys(local.issuers), try(g.oidc.issuer, "")) && try(local.issuers[g.oidc.issuer][0].door_audience, null) == null]]),
    flatten([for t, gs in local.agents : [for g in gs : "${t}: OIDC agent '${g.name}' needs models (its own list of the team's model names)" if can(g.oidc) && try(length(g.models) == 0, true)]]),
    flatten([for t, gs in local.agents : [for g in gs : [for m in try(g.models, []) : "${t}: agent '${g.name}' lists model '${m}', which is not one of the team's models" if !contains(keys(local.whole[t].models), m)]]]),
    flatten([for t, gs in local.agents : [for g in gs : [for m in try(g.models, []) : "${t}: agent '${g.name}' lists model '${m}', which is on a candidate model" if contains(keys(local.whole[t].models), m) && contains(local.candidates, try(local.whole[t].models[m].model, ""))]]]),
    [for i, e in local.issuer_list : "catalogue: identity_issuers entry ${i + 1} needs a name without '|'" if try(length(tostring(e.name)) == 0 || strcontains(tostring(e.name), "|"), true)],
    [for n, es in local.issuers : "catalogue: identity issuer '${n}' is named twice" if length(es) > 1],
    [for n, es in local.issuers : "catalogue: identity issuer '${n}': issuer is the provider's exact https:// issuer" if !can(regex("^https://", es[0].issuer))],
    [for n, es in local.issuers : "catalogue: identity issuer '${n}': door_audience and keydesk_audience must differ" if try(es[0].door_audience == es[0].keydesk_audience, false)],
    [for n, es in local.issuers : "catalogue: identity issuer '${n}' needs door_audience, keydesk_audience or both" if try(es[0].door_audience, null) == null && try(es[0].keydesk_audience, null) == null],
    [for n, es in local.issuers : "catalogue: identity issuer '${n}': kind is generic or entra" if !contains(["generic", "entra"], try(es[0].kind, "generic"))],
    [for n, es in local.issuers : "catalogue: identity issuer '${n}': jwks_uri must be https://" if try(es[0].jwks_uri, null) != null && !can(regex("^https://", try(es[0].jwks_uri, "")))],
    flatten([for n, es in local.issuers : [for a in try(es[0].algorithms, []) : "catalogue: identity issuer '${n}': algorithm '${a}' is refused (none and HS* never)" if contains(local.bad_algorithms, upper(a))]]),
    [for t, v in local.teams : "${t}: groups are not team settings: team files are the only source of membership (identity groups only gate sign-in, in the catalogue's identity_issuers)" if can(v.groups)],
    flatten([for t, v in local.teams : [for m in try(v.members, []) : "${t}: a member has groups: team files are the only source of membership" if can(m.groups)]]),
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

# the key step keeps existing keys' model lists in step with the team file (catalogue keys_follow_team; off by default)
output "keys_follow_team" { value = try(tobool(local.keys_follow_team), false) }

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

# 1.1.6 (D2): the key desk; members on it get keys of key_desk_days (default 7, at most 30)
output "key_desk" { value = local.keydesk_on ? { key_days = local.key_desk_days } : null }

# 1.1.6 (D1, D2): the catalogue's identity_issuers as written (null when there are none, as in 1.1.5)
output "identity_issuers" { value = length(local.issuer_list) > 0 ? local.issuer_list : null }

# 1.1.6 (D6, D7): each vLLM model's row facts, for the Google config (gateways/litellm/config); {} when there is none.
# price: per token; basis is JSON text ("null" for a configured price) so every entry has one type
output "vllm_models" {
  value = { for m, c in local.catalogue.models : m => {
    endpoint = trimsuffix(tostring(c.endpoint), "/")
    served   = tostring(try(c.served_name, m))
    key_env  = try(tostring(c.key_env), null)
    licence  = tostring(c.licence)
    timeout  = tostring(try(c.timeout_seconds, 120))
    input    = can(c.price.gpu_hour_usd) ? tonumber(format("%.12g", c.price.gpu_hour_usd / c.price.tokens_per_hour)) : can(c.price.input) ? tonumber(format("%.12g", c.price.input / 1000000)) : 0
    output   = can(c.price.gpu_hour_usd) ? tonumber(format("%.12g", c.price.gpu_hour_usd / c.price.tokens_per_hour)) : can(c.price.output) ? tonumber(format("%.12g", c.price.output / 1000000)) : 0
    basis    = can(c.price.gpu_hour_usd) ? jsonencode({ gpu_hour_usd = c.price.gpu_hour_usd, tokens_per_hour = c.price.tokens_per_hour, estimated_on = tostring(c.price.estimated_on) }) : can(c.price.input) ? "null" : jsonencode("no price set")
  } if try(c.provider, "") == "vllm" && length(local.errors) == 0 }
}

# the AWS edition: each Bedrock model's price per token from the catalogue (null: LiteLLM's own price list)
output "bedrock_models" {
  value = { for m, c in local.catalogue.models : m => {
    input  = can(c.price.input) ? tonumber(format("%.12g", c.price.input / 1000000)) : null
    output = can(c.price.output) ? tonumber(format("%.12g", c.price.output / 1000000)) : null
  } if try(c.provider, "") == "bedrock" && length(local.errors) == 0 }
}

# the Azure edition: each Azure OpenAI model's deployment name, API version and price per token from the catalogue
# (price null: LiteLLM's own price list)
output "azure_openai_models" {
  value = { for m, c in local.catalogue.models : m => {
    deployment  = try(tostring(c.deployment), m)
    api_version = try(tostring(c.api_version), "2024-10-21")
    input       = can(c.price.input) ? tonumber(format("%.12g", c.price.input / 1000000)) : null
    output      = can(c.price.output) ? tonumber(format("%.12g", c.price.output / 1000000)) : null
  } if try(c.provider, "") == "azure-openai" && length(local.errors) == 0 }
}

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
  value = merge([for k, m in local.served : { for i, l in m.locations : "${k}/${l}" => {
    name     = "${m.team}-${m.alias}"
    team     = m.team
    model    = m.model
    location = l
    order    = i + 1
    project  = local.whole[m.team].project
    timeout  = try(local.catalogue.models[m.model].timeout_seconds, 45)
    provider = try(tostring(local.catalogue.models[m.model].provider), "vertex") # since 1.1.5: which adapter makes its row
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
    stale_days = local.stale_days
    changed    = local.evals_changed
    models = { for m, c in local.catalogue.models : m => {
      status         = local.status[m]
      state          = local.model_state[m]
      deadline       = try(local.model_deadline[m] == "none" ? null : substr(local.model_deadline[m], 0, 10), null)
      served         = !contains(local.refused_models, m)
      suites         = local.model_suites[m]
      digest         = local.model_digest[m]
      provider_model = "${local.provider_of[m].provider}/${m}"
      replaced_by    = try(c.replaced_by, null)
    } }
    team_models = { for k, m in local.models : "${m.team}-${m.alias}" => {
      model    = m.model
      suite    = m.suite
      digest   = local.alias_digest[k]
      state    = local.team_state[k]
      deadline = try(local.team_deadline[k] == "none" ? null : substr(local.team_deadline[k], 0, 10), null)
      served   = contains(keys(local.served), k)
    } if m.suite != null }
  }
}

# the adapter of each kind the settings choose (schema 3; the Google Cloud adapters when not named)
output "adapters" {
  value = merge(local.default_adapters, { for k, n in local.adapter_names : k => n if contains(keys(local.installed_adapters), k) })
}

# each team's eval keys for the key step: {team: {role: {name, models (gateway model names), budget_usd}}}. A model past
# its deadline is not served, so it leaves the eval keys too; a key left with no model is deleted by the key step.
output "eval_keys" {
  value = { for t, ks in local.eval_keys : t => { for r, k in ks : r => {
    name       = k.name
    models     = [for a in k.models : "${t}-${a}" if contains(keys(local.served), "${t}/${a}") || !contains(keys(local.models), "${t}/${a}")]
    budget_usd = k.budget
  } } }
}

# each team's model names that are candidates: callable only by its eval keys, never by team, person or agent keys
output "candidates" {
  value = { for t, v in local.whole : t => [for a, m in v.models : "${t}-${a}" if contains(local.candidates, m.model)] if anytrue([for a, m in v.models : contains(local.candidates, m.model)]) }
}

# each team's model names that are no longer served (past their deadline): the key step takes them off the team, person
# and agent keys' model lists (and gives them back when they are served again), so a caller is refused by its key. Only
# teams that have some.
output "withdrawn" {
  value = { for t in keys(local.whole) : t => [for k, m in local.models : "${m.team}-${m.alias}" if m.team == t && !contains(keys(local.served), k)] if anytrue([for k, m in local.models : m.team == t && !contains(keys(local.served), k)]) }
}

# a stale model keeps serving until its deadline, then is no longer served; every plan names each one
check "stale_models" {
  assert {
    condition     = length(local.stale_notes) == 0
    error_message = "Models whose evidence is not for their evaluation configuration as it is now (re-test them with the eval gate; a passed summary makes them approved again): ${join("; ", local.stale_notes)}"
  }
}

# a failed re-test of a model that passed before: it keeps serving for its own grace period, and every plan says so loudly
check "rejected_models" {
  assert {
    condition     = length(local.rejected_notes) == 0
    error_message = "MODELS THAT FAILED THEIR RE-TEST (move the teams on them to another model, or fix and re-test before the date): ${join("; ", local.rejected_notes)}"
  }
}

# a team model's own suite with no verdict yet: it keeps serving, and the gate tests it after the merge
check "untested_team_suites" {
  assert {
    condition     = length([for k, st in local.team_state : k if st == "pending" && local.evals != null]) == 0
    error_message = "Team models whose own suite has no verdict yet (they serve as before; the eval gate tests them after this change is deployed, and its pull request adds the summary): ${join("; ", [for k, st in local.team_state : "${k} on '${local.models[k].model}'" if st == "pending" && local.evals != null])}"
  }
}

# a retiring model still serves; every plan names the teams still using it
check "retiring_models" {
  assert {
    condition     = length(local.retiring_used) == 0
    error_message = "These team models use a retiring model; move them to its replacement: ${join(", ", local.retiring_used)}"
  }
}

output "fallbacks" {
  value = { for k, m in local.served : "${m.team}-${m.alias}" => "${m.team}-${m.fallback}" if m.fallback != null && contains(keys(local.served), "${m.team}/${coalesce(m.fallback, "-")}") }
}
