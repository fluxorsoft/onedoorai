# ---- the key desk (as on Google Cloud, 1.1.6 D2): a signed-in person gets their own key, nothing else ----------------------
# On when the settings put a member on the key desk (`keydesk: true` on a member or a team); nothing here exists
# otherwise. One ECS service (the door image, GATEWAY_ROLE=keydesk: no LiteLLM is started) behind the load balancer at
# keydesk.<domain>. People's OIDC tokens (the issuers with a keydesk_audience) authenticate each request; the desk
# fetches those issuers' keys, so it runs in the egress subnets (HTTPS out through the NAT gateway), not with the door.
#
# What it may do, and nothing more:
# - read <name>/<team>/llm-key-<handle> of each member on the key desk (no other secret: not the master key, the
#   database address, a team's or an eval key);
# - write its audit objects under evidence/audit/keydesk- in the evidence bucket (never read, list, replace or delete
#   one; Object Lock keeps them);
# - nothing on the admin service, the database or the door: no role there, and the task holds no master key.
variable "key_desk" {
  type = object({
    count  = optional(number, 1)
    cpu    = optional(number, 256)
    memory = optional(number, 512)
  })
  default     = {}
  description = "The key desk's size, when the settings put members on it (keydesk: true)"
}

locals {
  desk_on      = module.settings.key_desk != null
  desk_domain  = "keydesk.${var.domain}" # on the door's certificate too
  desk_issuers = [for e in coalesce(module.settings.identity_issuers, []) : e if try(e.keydesk_audience, null) != null]
  desk_members = { for t, v in module.settings.teams : t => {
    project = v.project
    members = [for m in v.members : merge({ handle = m.handle, id = m.id }, can(m.email) ? { email = m.email } : {}, can(m.identity) ? { identity = m.identity } : {}) if can(m.keydesk)]
  } if length([for m in v.members : 1 if can(m.keydesk)]) > 0 }
  desk_secrets = flatten([for t, v in local.desk_members : [for m in v.members :
  "arn:${local.arn}:secretsmanager:${var.region}:${local.account}:secret:${var.name}/${v.project}/llm-key-${m.handle}-??????"]])
}

resource "aws_iam_role" "keydesk" {
  count              = local.desk_on ? 1 : 0
  name               = "${var.name}-keydesk"
  assume_role_policy = data.aws_iam_policy_document.tasks_trust.json
}

data "aws_iam_policy_document" "keydesk" {
  count = local.desk_on ? 1 : 0
  statement {
    sid       = "MembersOwnKeys"
    actions   = ["secretsmanager:GetSecretValue"]
    resources = local.desk_secrets
  }
  statement {
    sid       = "AuditObjects"
    actions   = ["s3:PutObject"]
    resources = ["arn:${local.arn}:s3:::${var.name}-evidence-${local.account}/evidence/audit/keydesk-*"]
  }
  dynamic "statement" {
    for_each = local.kms == null ? [] : [1]
    content {
      sid       = "OwnKey"
      actions   = ["kms:Decrypt", "kms:GenerateDataKey"]
      resources = [local.kms]
      condition {
        test     = "StringEquals"
        variable = "kms:ViaService"
        values   = ["secretsmanager.${var.region}.amazonaws.com", "s3.${var.region}.amazonaws.com"]
      }
    }
  }
}

resource "aws_iam_role_policy" "keydesk" {
  count  = local.desk_on ? 1 : 0
  name   = "keydesk"
  role   = aws_iam_role.keydesk[0].id
  policy = data.aws_iam_policy_document.keydesk[0].json
}

resource "aws_security_group" "keydesk" {
  count       = local.desk_on ? 1 : 0
  name        = "${var.name}-keydesk"
  description = "OneDoorAI key desk"
  vpc_id      = aws_vpc.this.id
}

resource "aws_vpc_security_group_ingress_rule" "keydesk_from_alb" {
  count                        = local.desk_on ? 1 : 0
  security_group_id            = aws_security_group.keydesk[0].id
  referenced_security_group_id = aws_security_group.this["alb"].id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

# inside the VPC (the endpoints), and HTTPS out (the issuers' keys)
resource "aws_vpc_security_group_egress_rule" "keydesk_inside" {
  count             = local.desk_on ? 1 : 0
  security_group_id = aws_security_group.keydesk[0].id
  cidr_ipv4         = var.vpc_cidr
  ip_protocol       = "-1"
}

resource "aws_vpc_security_group_egress_rule" "keydesk_https" {
  count             = local.desk_on ? 1 : 0
  security_group_id = aws_security_group.keydesk[0].id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_cloudwatch_log_group" "keydesk" {
  count             = local.desk_on ? 1 : 0
  name              = "/${var.name}/keydesk"
  retention_in_days = var.log_days
  kms_key_id        = local.kms
}

resource "aws_ecs_task_definition" "keydesk" {
  count                    = local.desk_on ? 1 : 0
  family                   = "${var.name}-keydesk"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.key_desk.cpu
  memory                   = var.key_desk.memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.keydesk[0].arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode([{
    name         = "keydesk"
    image        = var.images.door # the door image, run as GATEWAY_ROLE=keydesk: no LiteLLM is started
    essential    = true
    portMappings = [{ containerPort = 8080, protocol = "tcp" }]
    environment = [
      { name = "GATEWAY_ROLE", value = "keydesk" },
      { name = "GATEWAY_CLOUD", value = "aws" },
      { name = "AWS_REGION", value = var.region },
      { name = "KEYDESK_HOST", value = "0.0.0.0" },
      { name = "KEYDESK_PORT", value = "8080" },
      { name = "KEYDESK_ISSUERS", value = jsonencode(local.desk_issuers) },
      { name = "KEYDESK_MEMBERS", value = jsonencode(local.desk_members) },
      { name = "KEY_STORE", value = "aws-secrets-manager" },
      { name = "KEY_STORE_PREFIX", value = var.name },
      { name = "KEY_STORE_KMS_KEY", value = local.kms == null ? "" : local.kms },
      { name = "AUDIT_STORE", value = "s3" },
      { name = "AUDIT_BUCKET", value = var.eval_gate ? aws_s3_bucket.records["evidence"].bucket : "" },
    ]
    logConfiguration = {
      logDriver = "awslogs"
      options   = { "awslogs-group" = aws_cloudwatch_log_group.keydesk[0].name, "awslogs-region" = var.region, "awslogs-stream-prefix" = "keydesk" }
    }
  }])
  lifecycle {
    precondition {
      condition     = var.eval_gate
      error_message = "the key desk keeps an audit object for every retrieval and refusal in the evidence bucket: set eval_gate (its Object Lock keeps them)."
    }
    precondition {
      condition     = length(local.desk_issuers) > 0
      error_message = "the key desk needs an identity issuer with a keydesk_audience in the catalogue's identity_issuers."
    }
  }
}

resource "aws_lb_target_group" "keydesk" {
  count                = local.desk_on ? 1 : 0
  name                 = "${var.name}-keydesk"
  port                 = 8080
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = aws_vpc.this.id
  deregistration_delay = 15
  health_check {
    path    = "/healthz"
    matcher = "200"
  }
}

resource "aws_lb_listener_rule" "keydesk" {
  count        = local.desk_on ? 1 : 0
  listener_arn = aws_lb_listener.https.arn
  priority     = 20
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.keydesk[0].arn
  }
  condition {
    host_header {
      values = [local.desk_domain]
    }
  }
}

resource "aws_ecs_service" "keydesk" {
  count                             = local.desk_on ? 1 : 0
  name                              = "${var.name}-keydesk"
  cluster                           = aws_ecs_cluster.this.id
  task_definition                   = aws_ecs_task_definition.keydesk[0].arn
  desired_count                     = var.key_desk.count
  launch_type                       = "FARGATE"
  health_check_grace_period_seconds = 60
  network_configuration {
    subnets          = [for s in aws_subnet.egress : s.id]
    security_groups  = [aws_security_group.keydesk[0].id]
    assign_public_ip = false
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.keydesk[0].arn
    container_name   = "keydesk"
    container_port   = 8080
  }
  depends_on = [aws_lb_listener_rule.keydesk, aws_route_table_association.egress]
}

resource "aws_route53_record" "keydesk" {
  count   = local.desk_on ? 1 : 0
  zone_id = aws_route53_zone.private.zone_id
  name    = local.desk_domain
  type    = "A"
  alias {
    name                   = aws_lb.this.dns_name
    zone_id                = aws_lb.this.zone_id
    evaluate_target_health = true
  }
}

output "keydesk_address" {
  value = local.desk_on ? "https://${local.desk_domain}" : null
}
