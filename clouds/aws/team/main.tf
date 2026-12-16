# One team on the AWS edition (cloud: aws): the team's key secrets in Secrets Manager (<name>/<place>/llm-gateway-key,
# each member's llm-key-<handle>, the eval team's llm-eval-key-<role>), and the one role allowed to read the team's
# key: the team's app. The runner writes the values (the key step); the app reads only the current one. A team is an
# IAM role and its secrets in this account (A2); OneDoorAI makes identity and key access only, never the app's network.
terraform {
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }
}

variable "team" { type = string }
variable "place" {
  type        = string
  description = "Where the team's keys are kept: the team file's project, or its name (core/settings)"
}
variable "name" { type = string }
variable "region" { type = string }
variable "account" { type = string }
variable "partition" { type = string }
variable "members" {
  type = list(object({ id = string, handle = string, daily_usd = optional(number), keydesk = optional(bool, false),
  google_account = optional(bool, true) }))
  default = []
}
variable "eval_roles" {
  type    = list(string)
  default = []
}
variable "app_role" {
  type        = string
  default     = null
  description = "The ARN of the role the team's app already runs as; none: a role is made for it (for ECS tasks)"
}
variable "kms_key" {
  type        = string
  default     = null
  description = "The platform's own KMS key for the team's secrets; null: AWS's own"
}
variable "replica_region" {
  type        = string
  default     = null
  description = "With second_region in another region: the app's key is copied there (a Secrets Manager replica), so an app there reads it in its own region"
}
variable "replica_kms_key" {
  type    = string
  default = null
}
variable "deletion_protection" {
  type    = bool
  default = true
}

locals {
  prefix  = "${var.name}/${var.place}"
  secrets = concat(["llm-gateway-key"], [for m in var.members : "llm-key-${m.handle}"], [for r in var.eval_roles : "llm-eval-key-${r}"])
}

resource "aws_secretsmanager_secret" "key" {
  for_each                = toset(local.secrets)
  name                    = "${local.prefix}/${each.key}"
  description             = "OneDoorAI ${var.team}: ${each.key} (values written by the runner's key step)"
  recovery_window_in_days = var.deletion_protection ? 7 : 0
  kms_key_id              = var.kms_key
  tags                    = { onedoorai = "key", "onedoorai:team" = var.team }
  dynamic "replica" {
    for_each = var.replica_region != null && each.key == "llm-gateway-key" ? [1] : []
    content {
      region     = var.replica_region
      kms_key_id = var.replica_kms_key
    }
  }
}

locals {
  app_key     = aws_secretsmanager_secret.key["llm-gateway-key"].arn
  app_key_arn = var.replica_region == null ? [local.app_key] : [local.app_key, replace(local.app_key, ":${var.region}:", ":${var.replica_region}:")]
}

# the team's app: its own role (or the one it already has), reading the team's key, the current value only
data "aws_iam_policy_document" "app_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [var.account]
    }
  }
}

resource "aws_iam_role" "app" {
  count              = var.app_role == null ? 1 : 0
  name               = "${var.name}-${var.team}-app"
  assume_role_policy = data.aws_iam_policy_document.app_trust.json
}

data "aws_iam_policy_document" "read_key" {
  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = local.app_key_arn
    condition {
      test     = "StringEquals"
      variable = "secretsmanager:VersionStage"
      values   = ["AWSCURRENT"]
    }
  }
  # with the platform's own key: decrypt through Secrets Manager only
  dynamic "statement" {
    for_each = var.kms_key == null ? [] : [1]
    content {
      actions   = ["kms:Decrypt"]
      resources = compact([var.kms_key, var.replica_kms_key])
      condition {
        test     = "StringEquals"
        variable = "kms:ViaService"
        values   = compact(["secretsmanager.${var.region}.amazonaws.com", var.replica_region == null ? "" : "secretsmanager.${var.replica_region}.amazonaws.com"])
      }
    }
  }
}

resource "aws_iam_policy" "read_key" {
  name   = "${var.name}-${var.team}-read-key"
  policy = data.aws_iam_policy_document.read_key.json
}

resource "aws_iam_role_policy_attachment" "app" {
  role       = var.app_role == null ? aws_iam_role.app[0].name : element(split("/", var.app_role), length(split("/", var.app_role)) - 1)
  policy_arn = aws_iam_policy.read_key.arn
}

output "app_role" {
  value = var.app_role == null ? aws_iam_role.app[0].arn : var.app_role
}

output "key_secret" {
  value = aws_secretsmanager_secret.key["llm-gateway-key"].arn
}

output "secrets" {
  value = sort(local.secrets)
}

output "kms_key" {
  value       = one(distinct([for s in aws_secretsmanager_secret.key : s.kms_key_id]))
  description = "The key the team's secrets use (null: AWS's own)"
}
