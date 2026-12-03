# One team's project.
terraform {
  required_providers {
    google = { source = "hashicorp/google", version = "~> 7.46" }
  }
}

variable "team" { type = string }
variable "project" { type = string }
variable "gateway_email" { type = string }
variable "runner_email" { type = string }
variable "app_service_account" { type = string }
variable "gateway_project" { type = string }
variable "gateway_network_id" { type = string }
variable "domain" { type = string }
variable "name" { type = string }
variable "location" { type = string } # where the team's kept words live: the gateway's primary region, as its own usage record
variable "members" {
  type        = list(object({ id = string, handle = string, daily_usd = optional(number), keydesk = optional(bool, false), google_account = optional(bool, true) }))
  default     = []
  description = "People with a personal key; each gets a secret only they can read"
}

variable "keydesk" {
  type        = object({ email = string })
  default     = null
  description = "The key desk's service account (1.1.6): it may read the secret of each member on the key desk, nothing else"
}

variable "eval_roles" {
  type        = list(string)
  default     = []
  description = "The eval team's eval keys (candidate, judge, redteam, retest; settings schema 3): each gets a secret only the runner reads"
}

variable "capture" {
  type        = object({ days = number, readers = list(string) })
  default     = null
  description = "Keep this team's questions and answers here, for days, readable by readers only"
}

variable "peer_after" {
  type        = list(string)
  default     = []
  description = "The network peering waits for these, and nothing else does: a teardown must not wait for a subnet"
}
variable "network" {
  type        = object({ region = string, cidr = string })
  default     = null
  description = "A network for the team's app, peered to the gateway. Null when the project already reaches it (Shared VPC)"
}

resource "google_project_service" "this" {
  for_each           = toset(concat(["aiplatform", "secretmanager", "iam", "run", "compute", "dns"], var.capture == null ? [] : ["bigquery"]))
  project            = var.project
  service            = "${each.key}.googleapis.com"
  disable_on_destroy = false
}

# ---- the gateway: predict, and nothing else --------------------------------------------------------------------------
resource "google_project_iam_custom_role" "predict" {
  project     = var.project
  role_id     = "llmGatewayPredict"
  title       = "LLM gateway: predict only"
  permissions = ["aiplatform.endpoints.predict"]
  depends_on  = [google_project_service.this]
}

resource "google_project_iam_member" "gateway" {
  project = var.project
  role    = google_project_iam_custom_role.predict.id
  member  = "serviceAccount:${var.gateway_email}"
}

# ---- the team's key: the runner writes it, the app reads it ------------------------------------------------------------
resource "google_service_account" "app" {
  project      = var.project
  account_id   = var.app_service_account
  display_name = "${var.team}: calls the LLM gateway (no model access of its own)"
  depends_on   = [google_project_service.this]
}

resource "google_secret_manager_secret" "key" {
  project   = var.project
  secret_id = "llm-gateway-key"
  replication {
    auto {}
  }
  depends_on = [google_project_service.this]
}

resource "google_secret_manager_secret_iam_member" "app" {
  project   = var.project
  secret_id = google_secret_manager_secret.key.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.app.email}"
}

resource "google_secret_manager_secret_iam_member" "runner" {
  for_each  = toset(["roles/secretmanager.secretVersionManager", "roles/secretmanager.secretAccessor"])
  project   = var.project
  secret_id = google_secret_manager_secret.key.id
  role      = each.key
  member    = "serviceAccount:${var.runner_email}"
}

# ---- the way to the gateway, when the project has none -----------------------------------------------------------------
resource "google_compute_network" "app" {
  count                   = var.network == null ? 0 : 1
  project                 = var.project
  name                    = "${var.name}-app"
  auto_create_subnetworks = false
  depends_on              = [google_project_service.this]
}

resource "google_compute_subnetwork" "app" {
  count                    = var.network == null ? 0 : 1
  project                  = var.project
  name                     = "${var.name}-app"
  region                   = var.network.region
  network                  = google_compute_network.app[0].id
  ip_cidr_range            = var.network.cidr
  private_ip_google_access = true
}

resource "terraform_data" "peer_after" {
  input = var.peer_after
}

resource "google_compute_network_peering" "to_gateway" {
  count        = var.network == null ? 0 : 1
  name         = "${var.name}-gateway"
  network      = google_compute_network.app[0].id
  peer_network = var.gateway_network_id
  depends_on   = [terraform_data.peer_after]
}

resource "google_compute_network_peering" "from_gateway" {
  count        = var.network == null ? 0 : 1
  name         = "${var.name}-${var.team}"
  network      = var.gateway_network_id
  peer_network = google_compute_network.app[0].id
  depends_on   = [google_compute_network_peering.to_gateway]
}

resource "google_dns_managed_zone" "gateway" {
  count      = var.network == null ? 0 : 1
  project    = var.project
  name       = "${var.name}-gateway"
  dns_name   = "${var.domain}."
  visibility = "private"
  private_visibility_config {
    networks {
      network_url = google_compute_network.app[0].id
    }
  }
  peering_config {
    target_network {
      network_url = var.gateway_network_id
    }
  }
}

# ---- personal keys: the runner writes them, only the person reads theirs -------------------------------------------------
resource "google_secret_manager_secret" "person" {
  for_each  = { for m in var.members : m.handle => m }
  project   = var.project
  secret_id = "llm-key-${each.key}"
  replication {
    auto {}
  }
  depends_on = [google_project_service.this]
}

locals {
  member_id = { for m in var.members : m.handle => m.id }
  # only a member with a Google account (`id`) is granted its own secret; one known by an OIDC identity or an email only
  # gets its key from the key desk (an email that is not a Google account would also fail the IAM call)
  google_member = { for m in var.members : m.handle => m.google_account }
}

resource "google_secret_manager_secret_iam_member" "person" {
  # a member known only by an OIDC identity (1.1.6, the key desk) has no Google account to grant
  for_each  = { for h, s in google_secret_manager_secret.person : h => s if local.member_id[h] != "" && local.google_member[h] }
  project   = var.project
  secret_id = each.value.id
  role      = "roles/secretmanager.secretAccessor"
  # a person, or a machine of theirs (a service account: a shared development machine, or a test)
  member = format("%s:%s", endswith(local.member_id[each.key], ".gserviceaccount.com") ? "serviceAccount" : "user", local.member_id[each.key])
}

# 1.1.6 (D2): the key desk may read the secret of each member on the key desk, and no other secret of this project
resource "google_secret_manager_secret_iam_member" "keydesk" {
  for_each  = var.keydesk == null ? {} : { for m in var.members : m.handle => m if m.keydesk }
  project   = var.project
  secret_id = google_secret_manager_secret.person[each.key].id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${var.keydesk.email}"
}

resource "google_secret_manager_secret_iam_member" "person_runner" {
  for_each  = { for p in setproduct(keys(google_secret_manager_secret.person), ["roles/secretmanager.secretVersionManager", "roles/secretmanager.secretAccessor"]) : "${p[0]}/${p[1]}" => p }
  project   = var.project
  secret_id = google_secret_manager_secret.person[each.value[0]].id
  role      = each.value[1]
  member    = "serviceAccount:${var.runner_email}"
}

# ---- eval keys: the key step writes them, the runner reads them for the eval gate; no app, no person ---------------------
resource "google_secret_manager_secret" "eval" {
  for_each  = toset(var.eval_roles)
  project   = var.project
  secret_id = "llm-eval-key-${each.key}"
  replication {
    auto {}
  }
  depends_on = [google_project_service.this]
}

resource "google_secret_manager_secret_iam_member" "eval_runner" {
  for_each  = { for p in setproduct(var.eval_roles, ["roles/secretmanager.secretVersionManager", "roles/secretmanager.secretAccessor"]) : "${p[0]}/${p[1]}" => p }
  project   = var.project
  secret_id = google_secret_manager_secret.eval[each.value[0]].id
  role      = each.value[1]
  member    = "serviceAccount:${var.runner_email}"
}

# ---- keeping the words: in this project, deleted after capture.days ---------------------------------------------------------
resource "google_bigquery_dataset" "words" {
  count                           = var.capture == null ? 0 : 1
  project                         = var.project
  dataset_id                      = "llm_words"
  location                        = var.location
  description                     = "Questions and answers this team chose to keep (llm-gateway capture); deleted after ${try(var.capture.days, 0)} days"
  default_partition_expiration_ms = try(var.capture.days, 1) * 86400000
  delete_contents_on_destroy      = true
  depends_on                      = [google_project_service.this]
}

resource "google_bigquery_dataset_iam_member" "words_reader" {
  for_each   = toset(try(var.capture.readers, []))
  project    = var.project
  dataset_id = google_bigquery_dataset.words[0].dataset_id
  role       = "roles/bigquery.dataViewer"
  member     = each.key
}

output "words_dataset" { value = one(google_bigquery_dataset.words[*].dataset_id) }

output "app_email" { value = google_service_account.app.email }
output "secret" { value = google_secret_manager_secret.key.secret_id }
output "subnet" { value = one(google_compute_subnetwork.app[*].id) }
output "network" { value = one(google_compute_network.app[*].id) }

# the secrets the key desk may read (1.1.6, D2): for the platform's tests
output "person_grants" { value = sort([for h, b in google_secret_manager_secret_iam_member.person : b.member]) }
output "keydesk_secrets" { value = sort([for h, b in google_secret_manager_secret_iam_member.keydesk : "llm-key-${h}"]) }
