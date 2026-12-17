# Agents sign in with their own identity (OIDC), as on Google Cloud (1.1.6, D4 and D12). Off unless a team lists agents
# and agent_issuers names their issuers: nothing here exists then, and the door gets no new setting.
#
# The key step (the runner's apply) gives each agent its own key and writes the agents' map to the key store
# (<name>/agents/map in Secrets Manager). The door has no internet route, so it cannot fetch an issuer's keys: an hourly
# job (the runner, MODE=jwks, in the egress subnets) fetches the keys of the issuers named here only, checks them and
# writes <name>/jwks/<issuer> when the set changes (old keys kept 7 days). The door reads both through its VPC endpoint
# and verifies tokens against the published keys only; it never fetches. With nothing published an agent's call is
# 503 identity_unavailable; a failed refresh changes nothing at the door and raises an alarm. On AWS an agent's issuer
# can be Amazon Cognito, IAM Identity Center's OIDC apps, or any OIDC provider (Entra ID, Okta, Keycloak...).
variable "agent_issuers" {
  type        = list(string)
  default     = []
  description = "Agents by OIDC: names of the catalogue's identity_issuers (with a door_audience) whose agents the door accepts. Their keys are published hourly by the jwks job."
}

locals {
  agents_on    = module.settings.agents_on
  jwks_on      = length(var.agent_issuers) > 0
  jwks_issuers = [for e in coalesce(module.settings.identity_issuers, []) : e if contains(var.agent_issuers, e.name)]
  # where the map and the keys are, through the key store (KEY_STORE_PREFIX is var.name): <name>/agents/map, <name>/jwks/<issuer>
  agents_secret = "agents/map"
  door_agents = local.agents_on ? concat([{ name = "AGENTS_SECRET", value = local.agents_secret }], local.jwks_on ? [
    { name = "AGENT_ISSUERS", value = jsonencode(local.jwks_issuers) },
    { name = "AGENT_JWKS_PREFIX", value = "jwks/" },
  ] : []) : []
  jwks_job_env = { JWKS_ISSUERS = jsonencode(local.jwks_issuers), JWKS_PREFIX = "jwks/" }
}

check "agent_issuers" {
  assert {
    condition     = alltrue([for n in var.agent_issuers : contains([for e in local.jwks_issuers : e.name if try(e.door_audience, null) != null], n)])
    error_message = "agent_issuers: each name must be an issuer in the catalogue's identity_issuers with a door_audience."
  }
}

resource "terraform_data" "agents_need_an_issuer" {
  count = local.agents_on ? 1 : 0
  lifecycle {
    precondition {
      condition     = local.jwks_on
      error_message = "Teams list agents: on AWS an agent signs in by OIDC, so agent_issuers must name their issuer (Google service-account agents are for Google Cloud)."
    }
  }
}

# the door reads the agents' map and the published keys, nothing else in the key store
data "aws_iam_policy_document" "door_agents" {
  count = local.agents_on ? 1 : 0
  statement {
    sid     = "AgentsAndIssuerKeys"
    actions = ["secretsmanager:GetSecretValue"]
    resources = [
      "arn:${local.arn}:secretsmanager:${var.region}:${local.account}:secret:${var.name}/agents/*",
      "arn:${local.arn}:secretsmanager:${var.region}:${local.account}:secret:${var.name}/jwks/*",
    ]
  }
}

resource "aws_iam_role_policy" "door_agents" {
  count  = local.agents_on ? 1 : 0
  name   = "agents"
  role   = aws_iam_role.task["door"].id
  policy = data.aws_iam_policy_document.door_agents[0].json
}

# the job's lines: a failed refresh, and no successful one for 3 hours (the published keys may be going stale)
resource "aws_cloudwatch_log_metric_filter" "jwks" {
  for_each       = local.jwks_on ? { failed = "$.result = \"failed\"", ok = "$.result != \"failed\"" } : {}
  name           = "${var.name}-jwks-${each.key}"
  log_group_name = aws_cloudwatch_log_group.this["runner"].name
  pattern        = "{ $.message = \"jwks\" && ${each.value} }"
  metric_transformation {
    name      = "Jwks${title(each.key)}"
    namespace = "OneDoorAI"
    value     = "1"
  }
}

resource "aws_cloudwatch_metric_alarm" "jwks_failed" {
  count               = local.jwks_on ? 1 : 0
  alarm_name          = "${var.name}-jwks-failed"
  alarm_description   = "An agent issuer's keys could not be fetched or checked; the door keeps the last published set"
  namespace           = "OneDoorAI"
  metric_name         = "JwksFailed"
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "GreaterThanOrEqualToThreshold"
  treat_missing_data  = "notBreaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}

resource "aws_cloudwatch_metric_alarm" "jwks_stale" {
  count               = local.jwks_on ? 1 : 0
  alarm_name          = "${var.name}-jwks-stale"
  alarm_description   = "No issuer keys published for 3 hours"
  namespace           = "OneDoorAI"
  metric_name         = "JwksOk"
  statistic           = "Sum"
  period              = 3600
  evaluation_periods  = 3
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"
  alarm_actions       = [aws_sns_topic.alarms.arn]
}
