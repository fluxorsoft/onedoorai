# Step 1: the platform. Everything here is Google Cloud; LiteLLM's own settings are in gateways/litellm/config.
terraform {
  required_version = ">= 1.11"
  required_providers {
    google = { source = "hashicorp/google", version = "~> 7.46" }
    random = { source = "hashicorp/random", version = "~> 3.7" }
    tls    = { source = "hashicorp/tls", version = "~> 4.1" }
  }
  backend "gcs" {}
}

provider "google" {
  project = var.project
}

variable "project" {
  type        = string
  description = "The gateway project"
}

variable "name" {
  type    = string
  default = "llmgw"
}

variable "settings_dir" {
  type    = string
  default = "../../../settings/example"
}

variable "primary_region" {
  type        = string
  default     = "europe-west2"
  description = "Holds the database and the admin service"
}

variable "regions" {
  type        = map(object({ subnet = string, proxy = string }))
  description = "Gateway regions: one, or two for failover"
  default = {
    europe-west2 = { subnet = "10.60.0.0/24", proxy = "10.60.8.0/23" }
    europe-west1 = { subnet = "10.60.1.0/24", proxy = "10.60.10.0/23" }
  }
  validation {
    condition     = contains(keys(var.regions), var.primary_region)
    error_message = "primary_region must be one of the regions."
  }
}

variable "domain" {
  type        = string
  default     = "llm.internal.example.com"
  description = "The one private name every app uses"
}

variable "certificate_ids" {
  type        = list(string)
  default     = []
  description = "Certificate Manager certificates (scope ALL_REGIONS) for the domain. Empty makes a private CA: for trials"
}

variable "developer_door" {
  type = object({
    domain    = optional(string)            # default: dev.<domain>
    always_on = optional(string, "primary") # primary: one copy always running in the primary region; all; none (starts on demand)
    maximum   = optional(number, 1)         # instances per region; each opens up to 5 database connections
  })
  default     = null
  description = "A second door for developers' coding tools: streams answers as they come, speaks the Responses and Gemini APIs"
  validation {
    condition     = var.developer_door == null || contains(["primary", "all", "none"], try(var.developer_door.always_on, "primary"))
    error_message = "developer_door.always_on is primary, all or none."
  }
}

variable "audit_record" {
  type = object({
    days = optional(number, 365) # every record is kept unchanged this long
    lock = optional(bool, false) # lock the retention policy: it can then never be shortened or removed (not even by you)
  })
  default     = null
  description = "Once a day, what LiteLLM is set to, in a bucket that keeps every record unchanged; each record carries the previous one's fingerprint"
}

variable "cmek_keys" {
  type        = map(string) # region => projects/.../locations/<region>/keyRings/.../cryptoKeys/...
  default     = {}
  description = "Your own Cloud KMS keys, one per gateway region, for the database, Redis, secrets and the usage dataset. For new installs: changing a database's key replaces it"
  validation {
    condition     = length(var.cmek_keys) == 0 || alltrue([for k in values(var.cmek_keys) : can(regex("^projects/[^/]+/locations/[^/]+/keyRings/[^/]+/cryptoKeys/[^/]+$", k))])
    error_message = "Each cmek_keys value is a Cloud KMS key's full name."
  }
}

variable "db_password_round" {
  type        = number
  default     = 1
  description = "Raise it by one to give the database a new password (written to the database and its secret in the same run): after a first install that failed between the two, or to rotate it. Then restart the gateways"
}

variable "vpc_sc" {
  type = object({
    policy     = string                # accessPolicies/<number>: the organisation's access policy
    enforce    = optional(bool, false) # false: dry run; violations are logged, nothing is blocked
    services   = optional(list(string), ["aiplatform.googleapis.com", "modelarmor.googleapis.com", "secretmanager.googleapis.com", "bigquery.googleapis.com", "storage.googleapis.com"])
    identities = optional(list(string), []) # who may still come in from outside, e.g. the GitHub deployer: serviceAccount:...
  })
  default     = null
  description = "A VPC Service Controls perimeter around the gateway and every team project. Start in dry run, read the violations, then enforce"
}

variable "check_tool_traffic" {
  type        = bool
  default     = false
  description = "Model Armor reads every tool call's arguments and every tool's answer as they pass (about 0.15 s each). Off: tool answers are read when they come back in the next model call"
}

variable "budget_alerts" {
  type        = bool
  default     = false
  description = "Every hour, tell each team's owner (and alert_email) when the team has spent 80 and 100 per cent of its monthly budget"
}

variable "price_check" {
  type = object({
    billing_export = string               # the Cloud Billing export table, project.dataset.table (a billing admin turns the export on)
    above          = optional(number, 10) # alert when the two differ by more than this many per cent
  })
  default     = null
  description = "Every Monday, compare last week's gateway cost per team project with Google's bill for Vertex AI"
}

variable "db_replica" {
  type        = bool
  default     = false
  description = "A copy of the database in the second gateway region, kept up to date, for clouds/gcp/scripts/db_failover.sh"
}

variable "spend_log_days" {
  type        = number
  default     = null
  description = "Delete LiteLLM's spend rows older than this many days (BigQuery keeps the usage record). Null keeps them all"
  validation {
    condition     = var.spend_log_days == null || try(var.spend_log_days >= 1, false)
    error_message = "spend_log_days is 1 or more, or null."
  }
}

variable "canary" {
  type = object({
    region  = string # a gateway region other than the primary one
    gateway = string # the new gateway image, by digest
  })
  default     = null
  description = "The upgrade lane: the migration, the admin service and one region's gateway take the new image first; the other regions keep images.gateway until the checks pass"
  validation {
    condition     = var.canary == null || can(regex("@sha256:[0-9a-f]{64}$", var.canary.gateway))
    error_message = "canary.gateway must be given by digest (...@sha256:...)."
  }
}

variable "images" {
  type        = object({ gateway = string, runner = string, app = string, dashboard = optional(string) })
  description = "Images by digest, as scripts/images.sh prints them (dashboard: only with the dashboard switch)"
  validation {
    condition     = alltrue([for i in values(var.images) : i == null || can(regex("@sha256:[0-9a-f]{64}$", coalesce(i, "-")))])
    error_message = "Every image must be given by digest (...@sha256:...)."
  }
}

# ---- choices --------------------------------------------------------------------------------------------------------
variable "size" {
  type = object({
    db_tier         = optional(string, "db-g1-small")
    db_connections  = optional(number, 50)  # what the tier allows
    db_regional     = optional(bool, false) # zonal failover
    db_disk_gb      = optional(number, 10)
    redis_gb        = optional(number, 1)
    redis_ha        = optional(bool, false)
    gateway_memory  = optional(string, "4Gi")
    gateway_minimum = optional(number, 1)
    gateway_maximum = optional(number, 3)
    # 1.1.6 (D10), both unset by default and separate: the server's max_connections flag (a change RESTARTS Cloud SQL
    # and its copy), and each instance's pool (GATEWAY_SETTINGS database_connection_pool_limit; unset, the image's 5)
    db_max_connections   = optional(number)
    db_pool_per_instance = optional(number)
  })
  default     = {}
  description = "The trial size; the README lists the production one"
  validation {
    condition     = var.size.gateway_minimum >= 1
    error_message = "gateway_minimum must be 1 or more: service health needs a running instance in each region."
  }
  validation {
    # Google's Cloud SQL flags page (read 2026-12-03): max_connections from 14; max_connections + autovacuum_max_workers
    # (3) + max_worker_processes (8) cannot exceed 262142. The page gives defaults by memory, not a lower ceiling.
    condition     = var.size.db_max_connections == null || (try(var.size.db_max_connections >= 14 && var.size.db_max_connections <= 262131 && floor(var.size.db_max_connections) == var.size.db_max_connections, false))
    error_message = "db_max_connections is a whole number from 14 to 262131 (Cloud SQL's limit, with its 11 worker processes)."
  }
  validation {
    condition     = var.size.db_pool_per_instance == null || (try(var.size.db_pool_per_instance >= 1 && var.size.db_pool_per_instance <= 100 && floor(var.size.db_pool_per_instance) == var.size.db_pool_per_instance, false))
    error_message = "db_pool_per_instance is a whole number from 1 to 100."
  }
}

variable "no_uri_filter" {
  type        = list(string)
  default     = ["europe-west2"]
  description = "Regions where Model Armor does not offer the malicious URL filter"
}

variable "usage_bigquery" {
  type        = bool
  default     = true
  description = "Copy the usage records to BigQuery"
}

variable "drift_check" {
  type        = bool
  default     = false
  description = "A daily plan of step 2; it fails (and alerts) when LiteLLM was changed by hand"
}

variable "alert_email" {
  type        = string
  default     = ""
  description = "Empty: the alerts exist, and notify nobody"
}

variable "admin_members" {
  type        = list(string)
  default     = []
  description = "Who may reach the admin service (user:, group:); Cloud Run IAM checks it"
}

variable "admin_public_ingress" {
  type        = bool
  default     = false
  description = "Let admin_members reach the admin service from outside the VPC (IAM still applies)"
}

variable "deletion_protection" {
  type    = bool
  default = true
}

variable "eval_gate" {
  type = object({
    days = optional(number, 365) # every evidence object is kept unchanged this long (the bucket's retention policy)
    lock = optional(bool, false) # never set here: locking is its own step (clouds/gcp/scripts/lock_evidence.sh)
  })
  default     = null
  description = "The eval gate as a mode of the runner job (MODE=gate, settings schema 3): eval suites through the door, evidence in a write-once bucket. The runner image must be built with GATE=on"
  validation {
    condition     = var.eval_gate == null || try(var.eval_gate.days >= 1, false)
    error_message = "eval_gate.days is 1 or more."
  }
  validation {
    condition     = var.eval_gate == null || !try(var.eval_gate.lock, false)
    error_message = "eval_gate.lock is not set by a deploy: locking the evidence bucket is its own step, after choosing the retention period (clouds/gcp/scripts/lock_evidence.sh, docs/OPERATIONS.md)."
  }
}

variable "agent_issuers" {
  type        = list(string)
  default     = []
  description = "Agents by OIDC (1.1.6): names of the catalogue's identity_issuers (with a door_audience) whose agents the gateway accepts. Their keys are published hourly by the <name>-jwks job"
}

variable "own_model_endpoints" {
  type = list(object({
    name             = string
    url              = string                # https://host[:port] of the customer's vLLM, at a private address
    insecure_private = optional(bool, false) # http:// allowed, for a private address only
    key_env          = optional(string)      # VLLM_API_KEY or VLLM_API_KEY_<NAME>, as the catalogue's key_env
    key_secret       = optional(string)      # a secret in this project holding vLLM's --api-key
  }))
  default     = []
  description = "Own models (1.1.6): the customer's vLLM servers the gateways may call, at private addresses only (docs/OWN-MODELS.md). Empty: vllm rows are refused, as in 1.1.5"
  validation {
    condition     = alltrue([for e in var.own_model_endpoints : can(regex("^VLLM_API_KEY(_[A-Z0-9]+)?$", e.key_env)) if e.key_env != null])
    error_message = "own_model_endpoints: key_env is VLLM_API_KEY or VLLM_API_KEY_<NAME>."
  }
}

variable "private_dns_suffixes" {
  type        = list(string)
  default     = []
  description = "Own models (1.1.6): DNS names served only by a private Cloud DNS zone on the platform's network; an endpoint under one counts as private"
}

variable "key_desk" {
  type = object({
    domain        = optional(string)    # default: keydesk.<domain>
    min_instances = optional(number, 0) # 0: starts on the first request
    maximum       = optional(number, 1)
  })
  default     = null
  description = "Where the key desk runs (1.1.6). It is on only when the settings put a member on the key desk; this only tunes it"
}

variable "dashboard" {
  type = object({
    domain  = optional(string)           # default: dashboard.<domain>
    members = optional(list(string), []) # who may sign in through IAP (user:, group:, domain:); all see every page
    memory  = optional(string, "2Gi")
    maximum = optional(number, 2) # instances; none run when nobody is looking (minimum 0)
    # since 1.1.5: instances kept running, so nobody waits for one to start (default 0; 1 costs about $50 a month)
    min_instances = optional(number, 0)
    max_bytes     = optional(number, 10737418240) # the most one usage query may bill (BigQuery refuses a bigger one)
    days          = optional(number, 90)          # how far back usage records are read
  })
  default     = null
  description = "The read-only dashboard on Cloud Run in the primary region, behind the internal load balancer and Identity-Aware Proxy. Needs images.dashboard"
  validation {
    condition     = var.dashboard == null || try(var.dashboard.max_bytes >= 10485760 && var.dashboard.days >= 1 && var.dashboard.min_instances >= 0 && floor(var.dashboard.min_instances) == var.dashboard.min_instances && var.dashboard.min_instances <= var.dashboard.maximum, false)
    error_message = "dashboard.max_bytes is at least 10485760 (BigQuery bills 10 MB a table at least), dashboard.days at least 1, and dashboard.min_instances a whole number from 0 to dashboard.maximum."
  }
}
