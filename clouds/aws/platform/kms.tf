# Your own KMS key (kms_keys): the roles that read or write what it encrypts may use it, through the one service that
# holds the data (kms:ViaService), and for nothing else. The services themselves (RDS, ElastiCache, CloudWatch Logs)
# use it under the key's own policy and the grants they make.
locals {
  kms_users = local.kms == null ? {} : merge(
    # ECS hands every task its secrets
    { execution = { role = aws_iam_role.execution.id, actions = ["kms:Decrypt"], via = ["secretsmanager"] } },
    # the door reads the agents' map and its secrets (later) through Secrets Manager
    # (and, with capture, its log router writes the words to S3)
    { door = { role = aws_iam_role.task["door"].id, actions = local.capture_on ? ["kms:Decrypt", "kms:GenerateDataKey"] : ["kms:Decrypt"], via = local.capture_on ? ["secretsmanager", "s3"] : ["secretsmanager"] } },
    # the runner writes keys and records
    { runner = { role = aws_iam_role.task["runner"].id, actions = ["kms:Decrypt", "kms:Encrypt", "kms:GenerateDataKey"], via = ["secretsmanager", "s3"] } },
    local.dash_on ? { dashboard = { role = aws_iam_role.dashboard[0].id, actions = ["kms:Decrypt"], via = ["s3"] } } : {},
  )
}

data "aws_iam_policy_document" "kms" {
  for_each = local.kms_users
  statement {
    actions   = each.value.actions
    resources = [local.kms]
    condition {
      test     = "StringEquals"
      variable = "kms:ViaService"
      values   = [for v in each.value.via : "${v}.${var.region}.amazonaws.com"]
    }
  }
}

resource "aws_iam_role_policy" "kms" {
  for_each = local.kms_users
  name     = "own-key"
  role     = each.value.role
  policy   = data.aws_iam_policy_document.kms[each.key].json
}
