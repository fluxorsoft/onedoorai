# The AWS edition, step 1: the platform. Everything here is AWS; LiteLLM's own settings are in gateways/litellm/config
# (cloud = "aws"), applied by the runner task. One region, two availability zones, private subnets only (no internet
# gateway, no NAT): AWS services are reached through VPC endpoints. Every name starts with var.name ("onedoorai"), so a
# deploy role fenced to onedoorai-* can make it.
terraform {
  required_version = ">= 1.11"
  required_providers {
    aws    = { source = "hashicorp/aws", version = "~> 6.0" }
    random = { source = "hashicorp/random", version = "~> 3.7" }
    tls    = { source = "hashicorp/tls", version = "~> 4.1" }
    time   = { source = "hashicorp/time", version = "~> 0.13" }
  }
  backend "s3" {}
}

provider "aws" {
  region = var.region
  default_tags {
    tags = { project = var.name, "onedoorai:edition" = "aws" }
  }
}

# the second region (second_region): the same account, another region; the default region when it is off
provider "aws" {
  alias  = "second"
  region = try(var.second_region.region, var.region)
  default_tags {
    tags = { project = var.name, "onedoorai:edition" = "aws" }
  }
}

variable "name" {
  type        = string
  default     = "onedoorai"
  description = "The prefix of every name (roles, buckets, services). Lower case, letters, digits and hyphens."
  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{2,20}$", var.name))
    error_message = "name is 3 to 21 lower-case letters, digits and hyphens, starting with a letter"
  }
}

variable "region" {
  type        = string
  default     = "eu-north-1"
  description = "The region of the platform (the door, its database, Redis and the buckets)"
}

variable "availability_zones" {
  type        = list(string)
  default     = ["eu-north-1a", "eu-north-1b"]
  description = "Two zones: the door runs in both, the database and Redis in the first (a standby with db_multi_az)"
  validation {
    condition     = length(var.availability_zones) == 2
    error_message = "two availability zones"
  }
}

variable "vpc_cidr" {
  type    = string
  default = "10.80.0.0/16"
}

variable "app_cidrs" {
  type        = list(string)
  default     = []
  description = "The address ranges allowed to call the door (port 443), besides the platform's own VPC. Teams' apps reach the door through the customer's own networking (peering, Transit Gateway, PrivateLink): OneDoorAI owns the door, not the roads to it."
}

variable "domain" {
  type        = string
  default     = "onedoorai.internal"
  description = "The private DNS zone: door.<domain> is the door's address"
}

variable "settings_dir" {
  type    = string
  default = "../../../settings/example"
}

variable "images" {
  type = object({
    door      = string           # the door image (gateways/litellm/open/Dockerfile, target door), pinned by digest
    runner    = string           # the runner image built with AWS=on (and GATE=on for the eval gate), pinned by digest
    dashboard = optional(string) # the dashboard, built with the settings and their history (DASHBOARD=on)
    signin    = optional(string) # oauth2-proxy, copied into this account's ECR (DASHBOARD=on)
    words     = optional(string) # the door's log router when a team keeps its words (gateways/litellm/aws/words, CAPTURE=on)
  })
  description = "Images in this account's ECR, each pinned by @sha256 digest"
  validation {
    condition     = alltrue([for k, v in var.images : v == null || can(regex("@sha256:[0-9a-f]{64}$", v))])
    error_message = "images are pinned by digest (...@sha256:<64 hex>)"
  }
}

variable "door_count" {
  type        = number
  default     = 2
  description = "Door tasks, spread over the two zones"
}

variable "door_cpu" {
  type    = number
  default = 1024
}

variable "door_memory" {
  type    = number
  default = 3072
}

variable "db_instance_class" {
  type    = string
  default = "db.t4g.micro"
}

variable "db_multi_az" {
  type    = bool
  default = false
}

variable "db_password_round" {
  type        = number
  default     = 1
  description = "Raise by one to set a new database password (written only to the database and its secret, never to state)"
}

variable "redis_node_type" {
  type    = string
  default = "cache.t4g.micro"
}

variable "guardrails" {
  type        = string
  default     = "rules,presidio"
  description = "DOOR_GUARDRAILS: the door's guardrail layers. bedrock-guardrails (Amazon Bedrock Guardrails) is off unless named here, with bedrock_guardrail set."
}

variable "bedrock_guardrail" {
  type = object({
    id      = string
    version = string
  })
  default     = null
  description = "Your own Bedrock guardrail for the door, when guardrails names bedrock-guardrails (a published version, never DRAFT). Null: the platform makes one (MEDIUM filters, prompt attacks, sensitive numbers blocked), as Google Cloud makes its Model Armor template"
  validation {
    condition     = var.bedrock_guardrail == null || upper(try(var.bedrock_guardrail.version, "")) != "DRAFT"
    error_message = "a published guardrail version, not DRAFT"
  }
}

variable "bedrock_regions" {
  type        = list(string)
  default     = ["eu-north-1", "eu-west-1", "eu-west-3", "eu-central-1", "eu-south-1", "eu-south-2"]
  description = "The regions Bedrock may run a model in for this platform (an EU inference profile routes within the EU). The door's role may invoke models in these only."
}

variable "eval_gate" {
  type        = bool
  default     = false
  description = "The eval gate: an evidence bucket (S3 Object Lock) and the gate's settings on the runner"
}

variable "evidence_retention_days" {
  type        = number
  default     = 365
  description = "Object Lock retention of the evidence and the admin record (governance mode). Use 1 for a test platform."
}

variable "audit_record" {
  type        = bool
  default     = true
  description = "The daily admin record (onedoorai audit) in a write-once bucket"
}

variable "drift_check" {
  type    = bool
  default = true
}

variable "budget_alerts" {
  type    = bool
  default = true
}

variable "log_days" {
  type    = number
  default = 30
}

variable "alarm_email" {
  type        = string
  default     = null
  description = "Where CloudWatch alarms are sent (an SNS subscription); none: the alarms exist without a subscriber"
}

variable "github_repository" {
  type        = string
  default     = null
  description = "owner/repo of the settings repository: a deploy role it may assume by GitHub's OIDC, from its 'gateway' environment only (no stored keys)"
}

variable "github_environment" {
  type        = string
  default     = "gateway"
  description = "The settings repository's environment the deploy role accepts. Empty where the GitHub plan has none (private repositories on GitHub Free): then the main branch only, as on Google Cloud"
}

variable "github_subject_prefix" {
  type        = string
  default     = null
  description = "The repository's OIDC subject prefix when it uses GitHub's immutable subjects, as `gh api repos/<owner>/<repo>/actions/oidc/customization/sub` shows it (sub_claim_prefix, e.g. repo:owner@123/repo@456). Null: repo:<github_repository>."
  validation {
    condition     = var.github_subject_prefix == null || can(regex("^repo:[^:]+$", var.github_subject_prefix))
    error_message = "github_subject_prefix starts with repo: and holds no colon after it, e.g. repo:owner@123/repo@456"
  }
}

variable "spend_log_days" {
  type        = number
  default     = null
  description = "Delete LiteLLM's spend rows older than this many days (the usage records keep everything). Null keeps them all"
  validation {
    condition     = var.spend_log_days == null || try(var.spend_log_days >= 1, false)
    error_message = "spend_log_days is 1 or more, or null."
  }
}

variable "db_pool_per_task" {
  type        = number
  default     = null
  description = "LiteLLM's database connections per door task (database_connection_pool_limit); null: LiteLLM's default"
  validation {
    condition     = var.db_pool_per_task == null || try(var.db_pool_per_task >= 1, false)
    error_message = "db_pool_per_task is 1 or more, or null."
  }
}

variable "check_tool_traffic" {
  type        = bool
  default     = false
  description = "Run the door's guardrails on tool-server (MCP) traffic too, as on Google Cloud"
}

variable "kms_keys" {
  type        = map(string) # region => arn:aws:kms:<region>:<account>:key/<id>
  default     = {}
  description = "Your own KMS keys, one per platform region, for the database, Redis, every secret, the records' buckets and the logs (as cmek_keys on Google Cloud). The key's policy must let this account's IAM use it and CloudWatch Logs (logs.<region>.amazonaws.com) encrypt with it. For new installs: changing the database's or Redis's key replaces them"
  validation {
    condition     = alltrue([for r, k in var.kms_keys : can(regex("^arn:aws[a-z-]*:kms:${r}:[0-9]{12}:key/[0-9a-f-]+$", k))])
    error_message = "Each kms_keys value is a KMS key's ARN in that region: arn:aws:kms:<region>:<account>:key/<id>."
  }
}

variable "data_perimeter" {
  type        = bool
  default     = false
  description = "A data perimeter (as vpc_sc on Google Cloud): every VPC endpoint lets only this account's identities through, and S3, Secrets Manager, ECR, Logs and STS only to this account's resources (Bedrock's models belong to AWS). AWS has no dry run: plan it on a test platform first"
}

variable "price_check" {
  type        = bool
  default     = false
  description = "Mondays: the door's own cost against Amazon Bedrock's bill in Cost Explorer for the last full week; an alarm when they differ by more than 10%. Runs in the egress subnets (one NAT gateway)."
}

variable "price_check_above" {
  type        = number
  default     = 10
  description = "The price check's alarm: the door's cost and Bedrock's bill differ by more than this many per cent (above on Google Cloud)"
  validation {
    condition     = var.price_check_above > 0
    error_message = "price_check_above is a percentage above 0"
  }
}

variable "deletion_protection" {
  type    = bool
  default = true
}

variable "second_region" {
  type = object({
    region             = string                           # another region; the same one runs the second stack beside the first (a test of the failover in one region)
    availability_zones = list(string)                     # two zones there
    vpc_cidr           = optional(string, "10.81.0.0/16") # must not overlap vpc_cidr: the two networks are peered
    door_count         = optional(number, 2)
    db_replica         = optional(bool, true)   # a copy of the database there, promoted by scripts/db_failover.sh
    certificate_arn    = optional(string, null) # your own certificate there, when certificate_arn is set
  })
  default     = null
  description = "Failover to a second region, as regions on Google Cloud: a second VPC peered to the first, its own load balancer, Redis and door; door.<domain> fails over to it (Route 53 failover records on the load balancers' health); the database's copy there (db_replica) is made the database by db_failover.sh and copied back by db_failback.sh. Null: one region"
  validation {
    condition     = var.second_region == null || try(length(var.second_region.availability_zones) == 2, false)
    error_message = "second_region needs two availability_zones"
  }
}

variable "canary_door" {
  type        = string
  default     = null
  description = "The upgrade lane (deploy.sh upgrade): a new door image, by digest, that the migration, the admin service and the second region's door take first; the first region keeps images.door until the checks pass. Needs second_region"
  validation {
    condition     = var.canary_door == null || can(regex("@sha256:[0-9a-f]{64}$", var.canary_door))
    error_message = "canary_door is pinned by digest (...@sha256:<64 hex>)"
  }
}
