# Write-once records: the eval gate's evidence (eval_gate) and the daily admin record (audit_record), each in its own S3
# bucket with Object Lock (governance mode, evidence_retention_days). The s3 adapter writes with If-None-Match, so an
# object is never replaced; Object Lock keeps it from deletion until its retention ends. Use 1 day on a test platform,
# and write down the date the bucket can go. Public access is blocked; only the VPC's S3 endpoint and this account's
# roles reach them (the bucket policy refuses anything else, and anything not sent over TLS).
locals {
  records        = merge(var.eval_gate ? { evidence = true } : {}, var.audit_record ? { audit = true } : {})
  record_buckets = [for k, _ in local.records : "${var.name}-${k}-${local.account}"]
}

variable "existing_records" {
  type        = set(string)
  default     = []
  description = "Records' buckets still there from an earlier platform (their objects outlive a destroy): taken back into the state, so this apply puts their guards on again. deploy.sh finds them; evidence or audit."
  validation {
    condition     = alltrue([for k in var.existing_records : contains(["evidence", "audit"], k)])
    error_message = "existing_records holds evidence and audit only."
  }
}

# a bucket that is already in the state is not imported again (Terraform skips it)
import {
  for_each = { for k in var.existing_records : k => k if contains(keys(local.records), k) }
  to       = aws_s3_bucket.records[each.key]
  id       = "${var.name}-${each.key}-${local.account}"
}

resource "aws_s3_bucket" "records" {
  for_each            = local.records
  bucket              = "${var.name}-${each.key}-${local.account}"
  object_lock_enabled = true
  force_destroy       = false
}

resource "aws_s3_bucket_versioning" "records" {
  for_each = aws_s3_bucket.records
  bucket   = each.value.id
  versioning_configuration {
    status = "Enabled"
  }
}

resource "aws_s3_bucket_object_lock_configuration" "records" {
  for_each = aws_s3_bucket.records
  bucket   = each.value.id
  rule {
    default_retention {
      mode = "GOVERNANCE"
      days = var.evidence_retention_days
    }
  }
  depends_on = [aws_s3_bucket_versioning.records]
}

resource "aws_s3_bucket_public_access_block" "records" {
  for_each                = aws_s3_bucket.records
  bucket                  = each.value.id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "records" {
  for_each = aws_s3_bucket.records
  bucket   = each.value.id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = local.kms == null ? "AES256" : "aws:kms"
      kms_master_key_id = local.kms
    }
  }
}

data "aws_iam_policy_document" "records" {
  for_each = aws_s3_bucket.records
  statement {
    sid       = "TlsOnly"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [each.value.arn, "${each.value.arn}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["false"]
    }
  }
  statement {
    sid       = "ThisAccountOnly"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [each.value.arn, "${each.value.arn}/*"]
    principals {
      type        = "*"
      identifiers = ["*"]
    }
    condition {
      test     = "StringNotEquals"
      variable = "aws:PrincipalAccount"
      values   = [local.account]
    }
  }
}

resource "aws_s3_bucket_policy" "records" {
  for_each   = aws_s3_bucket.records
  bucket     = each.value.id
  policy     = data.aws_iam_policy_document.records[each.key].json
  depends_on = [aws_s3_bucket_public_access_block.records]
}
