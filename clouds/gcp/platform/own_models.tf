# ---- the customer's own vLLM servers (1.1.6, D6) ------------------------------------------------------------------------
# Off unless own_model_endpoints lists one: the runner then gets the list (and the network's ranges), and the config step
# accepts a vllm row only at a listed endpoint whose address is private (RFC 1918, the network's subnets, .internal, or a
# private_dns_suffixes name). Public endpoints are refused at plan. The gateways reach them through the VPC (egress
# ALL_TRAFFIC); Model Armor applies to vllm rows as to vertex rows. OneDoorAI never hosts vLLM (docs/OWN-MODELS.md).
#
# key_secret: a Secret Manager secret in this project holding vLLM's --api-key; the gateways (never the admin service) get
# it as key_env, and the row names it by reference (os.environ/<key_env>), so the value is in no state and no row.
locals {
  own_models_on  = length(var.own_model_endpoints) > 0
  own_model_keys = { for e in var.own_model_endpoints : e.key_env => "projects/${var.project}/secrets/${e.key_secret}/versions/latest" if e.key_secret != null && e.key_env != null }
  own_models_runner_env = local.own_models_on ? {
    TF_VAR_own_model_endpoints  = jsonencode([for e in var.own_model_endpoints : { name = e.name, url = e.url, insecure_private = e.insecure_private, key_env = e.key_env }])
    TF_VAR_vpc_ranges           = jsonencode([for r in var.regions : r.subnet])
    TF_VAR_private_dns_suffixes = jsonencode(var.private_dns_suffixes)
  } : {}
}

check "own_model_endpoints" {
  assert {
    condition     = alltrue([for e in var.own_model_endpoints : (e.key_secret == null) == (e.key_env == null)])
    error_message = "own_model_endpoints: key_secret and key_env go together (the gateway's variable holding the secret's value)."
  }
}

resource "google_secret_manager_secret_iam_member" "own_model_key" {
  for_each  = { for e in var.own_model_endpoints : e.name => e.key_secret if e.key_secret != null }
  secret_id = "projects/${var.project}/secrets/${each.value}"
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.gateway.email}"
}
