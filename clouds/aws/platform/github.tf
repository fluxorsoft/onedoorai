# The deploy role for the settings repository's workflows (github_repository): GitHub's OIDC, no stored keys, accepted
# only from the repository's `gateway` environment (protect it with reviewers), or, with github_environment = "" (a
# GitHub plan without environments), only from its main branch. A repository with GitHub's immutable
# subjects (owner and repository IDs in the token) names its prefix in github_subject_prefix. It may push images,
# apply this platform and run its tasks; like the build role, it is fenced to names that start with var.name.
data "aws_iam_openid_connect_provider" "github" {
  count = var.github_repository == null ? 0 : 1
  url   = "https://token.actions.githubusercontent.com"
}

data "aws_iam_policy_document" "deploy_trust" {
  count = var.github_repository == null ? 0 : 1
  statement {
    actions = ["sts:AssumeRoleWithWebIdentity"]
    principals {
      type        = "Federated"
      identifiers = [data.aws_iam_openid_connect_provider.github[0].arn]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:aud"
      values   = ["sts.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "token.actions.githubusercontent.com:sub"
      values   = ["${coalesce(var.github_subject_prefix, "repo:${var.github_repository}")}:${var.github_environment == "" ? "ref:refs/heads/main" : "environment:${var.github_environment}"}"]
    }
  }
}

resource "aws_iam_role" "deploy" {
  count                = var.github_repository == null ? 0 : 1
  name                 = "${var.name}-deploy"
  assume_role_policy   = data.aws_iam_policy_document.deploy_trust[0].json
  max_session_duration = 3600
}

# What the deploy role may do, as the Google Cloud edition's deployer (admin of the services the platform uses): apply
# this platform and run its tasks. AWS's PowerUserAccess (every service but IAM and Organizations), plus IAM fenced to
# roles and policies named <name>-*, and two guards: it never changes itself (a change to its own trust or policy is
# applied from a laptop), and it acts only in var.region (us-east-1 for global services; model calls in the EU).
locals {
  own_iam_actions = ["iam:CreateRole", "iam:DeleteRole", "iam:UpdateRole", "iam:UpdateAssumeRolePolicy", "iam:TagRole",
    "iam:UntagRole", "iam:PutRolePolicy", "iam:DeleteRolePolicy", "iam:AttachRolePolicy", "iam:DetachRolePolicy",
    "iam:CreatePolicy", "iam:DeletePolicy", "iam:CreatePolicyVersion", "iam:DeletePolicyVersion", "iam:TagPolicy",
  "iam:UntagPolicy"]
}
data "aws_iam_policy_document" "deploy" {
  statement {
    sid       = "OwnRolesAndPolicies"
    actions   = local.own_iam_actions
    resources = ["arn:${local.arn}:iam::${local.account}:role/${var.name}-*", "arn:${local.arn}:iam::${local.account}:policy/${var.name}-*"]
  }
  statement {
    sid       = "PassOwnRolesToTheServices"
    actions   = ["iam:PassRole"]
    resources = ["arn:${local.arn}:iam::${local.account}:role/${var.name}-*"]
    condition {
      test     = "StringEquals"
      variable = "iam:PassedToService"
      values   = ["ecs-tasks.amazonaws.com", "scheduler.amazonaws.com", "rds.amazonaws.com"]
    }
  }
  statement {
    sid       = "ServiceLinkedRoles"
    actions   = ["iam:CreateServiceLinkedRole"]
    resources = ["*"]
    condition {
      test     = "StringEquals"
      variable = "iam:AWSServiceName"
      values = ["ecs.amazonaws.com", "elasticloadbalancing.amazonaws.com", "rds.amazonaws.com", "elasticache.amazonaws.com",
      "application-autoscaling.amazonaws.com"]
    }
  }
  statement {
    sid       = "ReadIam"
    actions   = ["iam:Get*", "iam:List*"]
    resources = ["*"]
  }
  statement {
    sid       = "NeverChangeItself"
    effect    = "Deny"
    actions   = local.own_iam_actions
    resources = ["arn:${local.arn}:iam::${local.account}:role/${var.name}-deploy"]
  }
  statement {
    sid         = "OnlyThisRegion"
    effect      = "Deny"
    not_actions = ["iam:*", "sts:*", "organizations:*", "support:*", "budgets:*", "ce:*", "route53:*", "bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    resources   = ["*"]
    condition {
      test     = "StringNotEquals"
      variable = "aws:RequestedRegion"
      values   = [var.region, "us-east-1"]
    }
  }
}

resource "aws_iam_role_policy" "deploy" {
  count  = var.github_repository == null ? 0 : 1
  name   = "deploy"
  role   = aws_iam_role.deploy[0].id
  policy = data.aws_iam_policy_document.deploy.json
}

resource "aws_iam_role_policy_attachment" "deploy_power_user" {
  count      = var.github_repository == null ? 0 : 1
  role       = aws_iam_role.deploy[0].name
  policy_arn = "arn:${local.arn}:iam::aws:policy/PowerUserAccess"
}

output "deploy_role" {
  value = try(aws_iam_role.deploy[0].arn, null)
}
