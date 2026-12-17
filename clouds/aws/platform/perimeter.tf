# A data perimeter (data_perimeter), as VPC Service Controls on Google Cloud: what leaves the VPC through its endpoints
# is this account's identities only, and (but for Bedrock, whose models belong to AWS) to this account's resources
# only. A stolen key from another account cannot be used from inside, and nothing inside can write to another
# account's bucket or secret. Outside the VPC, the records' bucket policies already refuse other accounts.
data "aws_iam_policy_document" "perimeter" {
  for_each = var.data_perimeter ? toset(concat(local.interface_endpoints, ["s3"])) : toset([])
  statement {
    sid       = "ThisAccountOnly"
    actions   = ["*"]
    resources = ["*"]
    principals {
      type        = "AWS"
      identifiers = ["*"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:PrincipalAccount"
      values   = [local.account]
    }
    dynamic "condition" {
      for_each = each.key == "bedrock-runtime" ? [] : [1]
      content {
        test     = "StringEquals"
        variable = "aws:ResourceAccount"
        values   = [local.account]
      }
    }
  }
  # Reading this account's own public objects needs no identity (an OIDC issuer's keys published from this account's
  # S3, fetched by the jwks job: found live). Reads only, this account's buckets only: nothing can leave through it.
  dynamic "statement" {
    for_each = each.key == "s3" ? [1] : []
    content {
      sid       = "OwnPublicReads"
      actions   = ["s3:GetObject"]
      resources = ["*"]
      principals {
        type        = "*"
        identifiers = ["*"]
      }
      condition {
        test     = "StringEquals"
        variable = "aws:ResourceAccount"
        values   = [local.account]
      }
    }
  }
  # ECR keeps image layers in an AWS-owned bucket, and the layer link ECR hands out is signed by an AWS account,
  # not ours: a principal condition here refuses every image pull (found live). Read-only, one AWS bucket.
  dynamic "statement" {
    for_each = each.key == "s3" ? [1] : []
    content {
      sid       = "ImageLayers"
      actions   = ["s3:GetObject"]
      resources = ["arn:${local.arn}:s3:::prod-${var.region}-starport-layer-bucket/*"]
      principals {
        type        = "AWS"
        identifiers = ["*"]
      }
    }
  }
}

resource "aws_vpc_endpoint_policy" "perimeter" {
  for_each        = data.aws_iam_policy_document.perimeter
  vpc_endpoint_id = each.key == "s3" ? aws_vpc_endpoint.s3.id : aws_vpc_endpoint.interface[each.key].id
  policy          = each.value.json
}
