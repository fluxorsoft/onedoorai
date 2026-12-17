# The runner on a schedule (EventBridge Scheduler runs the task with MODE overridden): the drift check (plan: fails when
# LiteLLM or the keys differ from the settings), the budget levels (a log line per team; the budget alarm is built on
# them), the daily admin record and, with price_check, the weekly price check. The deploy workflow runs the runner itself for apply, dbinit and the eval gate.
locals {
  schedules = merge(
    var.drift_check ? { drift = { mode = "plan", at = "cron(0 6 * * ? *)" } } : {},
    var.budget_alerts ? { budgets = { mode = "budgets", at = "cron(15 * * * ? *)" } } : {},
    var.audit_record ? { audit = { mode = "audit", at = "cron(30 5 * * ? *)" } } : {},
    # Mondays, after Cost Explorer has the last full week; in the egress subnets (Cost Explorer has no VPC endpoint)
    var.price_check ? { pricecheck = { mode = "pricecheck", at = "cron(0 7 ? * MON *)", outbound = true } } : {},
    # agents by OIDC: the issuers' keys, hourly, for the door (which has no internet route); as Google Cloud's <name>-jwks
    local.jwks_on ? { jwks = { mode = "jwks", at = "cron(5 * * * ? *)", outbound = true, env = local.jwks_job_env } } : {},
  )
}

data "aws_iam_policy_document" "scheduler_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["scheduler.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account]
    }
  }
}

resource "aws_iam_role" "scheduler" {
  count              = length(local.schedules) > 0 ? 1 : 0
  name               = "${var.name}-scheduler"
  assume_role_policy = data.aws_iam_policy_document.scheduler_trust.json
}

data "aws_iam_policy_document" "scheduler" {
  statement {
    actions   = ["ecs:RunTask"]
    resources = ["${trimsuffix(aws_ecs_task_definition.runner.arn, ":${aws_ecs_task_definition.runner.revision}")}:*"]
    condition {
      test     = "ArnEquals"
      variable = "ecs:cluster"
      values   = [aws_ecs_cluster.this.arn]
    }
  }
  statement {
    actions   = ["iam:PassRole"]
    resources = [aws_iam_role.execution.arn, aws_iam_role.task["runner"].arn]
  }
}

resource "aws_iam_role_policy" "scheduler" {
  count  = length(local.schedules) > 0 ? 1 : 0
  name   = "run-the-runner"
  role   = aws_iam_role.scheduler[0].id
  policy = data.aws_iam_policy_document.scheduler.json
}

resource "aws_scheduler_schedule" "runner" {
  for_each                     = local.schedules
  name                         = "${var.name}-${each.key}"
  schedule_expression          = each.value.at
  schedule_expression_timezone = "UTC"
  flexible_time_window {
    mode = "OFF"
  }
  target {
    arn      = aws_ecs_cluster.this.arn
    role_arn = aws_iam_role.scheduler[0].arn
    input = jsonencode({
      containerOverrides = [{ name = "runner", environment = concat([{ name = "MODE", value = each.value.mode }],
      [for k, v in try(each.value.env, {}) : { name = k, value = v }]) }]
    })
    ecs_parameters {
      task_definition_arn = aws_ecs_task_definition.runner.arn
      launch_type         = "FARGATE"
      network_configuration {
        subnets          = try(each.value.outbound, false) ? [for s in aws_subnet.egress : s.id] : [for s in aws_subnet.private : s.id]
        security_groups  = try(each.value.outbound, false) ? [aws_security_group.outbound[0].id] : [aws_security_group.this["runner"].id]
        assign_public_ip = false
      }
    }
    retry_policy {
      maximum_retry_attempts = 1
    }
  }
}
