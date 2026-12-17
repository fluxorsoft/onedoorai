# Keeping the words (a team's capture: in the settings), as on Google Cloud: one line per question and per answer, for
# the teams that chose it only. The door writes them (onedoorai.litellm.capture); a log router beside it (ECS FireLens,
# gateways/litellm/aws/words) takes them out of the door's log stream, so they never reach CloudWatch Logs, and puts
# them in the words bucket, one folder per team, deleted after the team's capture.days and readable by its named
# readers only (IAM role or user ARNs). Nothing here exists unless a team keeps its words.
locals {
  capture_on    = length(module.settings.capture) > 0
  words_bucket  = "${var.name}-words-${local.account}"
  words_arn     = "arn:${local.arn}:s3:::${local.words_bucket}"
  words_readers = { for t, c in module.settings.capture : t => c.readers if length(c.readers) > 0 }
}

resource "aws_s3_bucket" "words" {
  count         = local.capture_on ? 1 : 0
  bucket        = local.words_bucket
  force_destroy = true # as on Google Cloud (delete_contents_on_destroy): the words go with the platform
  lifecycle {
    precondition {
      condition     = var.images.words != null
      error_message = "A team keeps its words (capture): images.words is needed (deploy.sh with CAPTURE=on builds it)."
    }
    precondition {
      condition = alltrue(flatten([for t, c in module.settings.capture : [
      for r in c.readers : can(regex("^arn:aws[a-z-]*:iam::[0-9]{12}:(role|user)/.+$", r))]]))
      error_message = "On AWS a capture reader is an IAM role or user ARN (arn:aws:iam::<account>:role/<name>)."
    }
  }
}

resource "aws_s3_bucket_ownership_controls" "words" {
  count  = local.capture_on ? 1 : 0
  bucket = aws_s3_bucket.words[0].id
  rule {
    object_ownership = "BucketOwnerEnforced"
  }
}

resource "aws_s3_bucket_public_access_block" "words" {
  count                   = local.capture_on ? 1 : 0
  bucket                  = aws_s3_bucket.words[0].id
  block_public_acls       = true
  block_public_policy     = true
  ignore_public_acls      = true
  restrict_public_buckets = true
}

resource "aws_s3_bucket_server_side_encryption_configuration" "words" {
  count  = local.capture_on ? 1 : 0
  bucket = aws_s3_bucket.words[0].id
  rule {
    apply_server_side_encryption_by_default {
      sse_algorithm     = local.kms == null ? "AES256" : "aws:kms"
      kms_master_key_id = local.kms
    }
    bucket_key_enabled = local.kms != null
  }
}

# each team's folder is deleted after its own capture.days
resource "aws_s3_bucket_lifecycle_configuration" "words" {
  count  = local.capture_on ? 1 : 0
  bucket = aws_s3_bucket.words[0].id
  dynamic "rule" {
    for_each = module.settings.capture
    content {
      id     = "team-${rule.key}"
      status = "Enabled"
      filter {
        prefix = "${rule.key}/"
      }
      expiration {
        days = rule.value.days
      }
      abort_incomplete_multipart_upload {
        days_after_initiation = 1
      }
    }
  }
}

data "aws_iam_policy_document" "words" {
  count = local.capture_on ? 1 : 0
  statement {
    sid       = "TlsOnly"
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = [local.words_arn, "${local.words_arn}/*"]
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
  dynamic "statement" {
    for_each = local.words_readers
    content {
      sid       = "Read${replace(title(replace(statement.key, "-", " ")), " ", "")}"
      actions   = ["s3:GetObject"]
      resources = ["${local.words_arn}/${statement.key}/*"]
      principals {
        type        = "AWS"
        identifiers = statement.value
      }
    }
  }
  dynamic "statement" {
    for_each = local.words_readers
    content {
      sid       = "List${replace(title(replace(statement.key, "-", " ")), " ", "")}"
      actions   = ["s3:ListBucket"]
      resources = [local.words_arn]
      principals {
        type        = "AWS"
        identifiers = statement.value
      }
      condition {
        test     = "StringLike"
        variable = "s3:prefix"
        values   = ["${statement.key}/*"]
      }
    }
  }
}

resource "aws_s3_bucket_policy" "words" {
  count      = local.capture_on ? 1 : 0
  bucket     = aws_s3_bucket.words[0].id
  policy     = data.aws_iam_policy_document.words[0].json
  depends_on = [aws_s3_bucket_public_access_block.words]
}

# the router runs with the door's task role: it writes the words and the door's other lines, nothing else
data "aws_iam_policy_document" "words_router" {
  count = local.capture_on ? 1 : 0
  statement {
    sid       = "Words"
    actions   = ["s3:PutObject"]
    resources = ["${local.words_arn}/*"]
  }
  statement {
    sid       = "DoorLog"
    actions   = ["logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"]
    resources = ["${aws_cloudwatch_log_group.this["door"].arn}:*"]
  }
}

resource "aws_iam_role_policy" "words_router" {
  count  = local.capture_on ? 1 : 0
  name   = "words-router"
  role   = aws_iam_role.task["door"].id
  policy = data.aws_iam_policy_document.words_router[0].json
}

output "words_bucket" {
  value       = one(aws_s3_bucket.words[*].bucket)
  description = "Where the teams that keep their words find them (one folder per team), when any does"
}
