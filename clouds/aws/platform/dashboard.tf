# ---- the dashboard (dashboard): read-only, behind a sign-in proxy ------------------------------------------------------
# Off unless `dashboard` is set: nothing here exists then, and the VPC keeps no route to the internet at all.
#
# Two tasks, each in its own subnets:
#   signin     oauth2-proxy (the same proxy as the open edition), behind the load balancer at dashboard.<domain>. It
#              signs people in with the company's identity provider (OIDC), so it must reach that provider: it runs in
#              the egress subnets, whose only way out is one NAT gateway. It holds the OIDC client secret and a cookie
#              secret, nothing else: no AWS permissions, no database.
#   dashboard  the OneDoorAI dashboard, in the private subnets with the door (no internet route). It answers the
#              signin task only (security group, and DASHBOARD_PROXY_FROM: the egress subnets), and reads: the usage
#              records (the read-only database user) and the evidence bucket (GetObject, ListBucket). No LiteLLM key,
#              no master key, no admin service, no Secrets Manager of its own.
# The door, admin, runner, database and Redis subnets are unchanged: their route table has no route out.
#
# The settings and their Git history are baked into the dashboard's image at deploy time (deploy.sh, DASHBOARD=on), so
# the task needs no clone, no deploy key and no access to GitHub.

variable "dashboard" {
  type = object({
    oidc_issuer   = string       # the identity provider, e.g. https://login.microsoftonline.com/<tenant>/v2.0
    client_id     = string       # the OIDC client made for the dashboard at that provider
    email_domains = list(string) # who may sign in, by e-mail domain (narrow it further at the provider)
    cpu           = optional(number, 512)
    memory        = optional(number, 2048)
    days          = optional(number, 90) # how far back usage records are read
  })
  default     = null
  description = "The read-only dashboard behind oauth2-proxy at dashboard.<domain>. Needs images.dashboard and images.signin, and the OIDC client's secret in <name>/platform/dashboard-client-secret (deploy.sh with DASHBOARD=on does both)."
  validation {
    condition     = var.dashboard == null || try(length(var.dashboard.email_domains) > 0 && startswith(var.dashboard.oidc_issuer, "https://") && var.dashboard.days >= 1, false)
    error_message = "dashboard needs an https oidc_issuer, at least one e-mail domain, and days of 1 or more."
  }
}

locals {
  dash_on      = var.dashboard != null
  dash_domain  = "dashboard.${var.domain}" # on the door's certificate too
  egress_cidrs = { for i, z in var.availability_zones : z => cidrsubnet(var.vpc_cidr, 4, 2 + i) }
  public_cidrs = { for i, z in var.availability_zones : z => cidrsubnet(var.vpc_cidr, 8, 64 + i) }
  dash_secrets = local.dash_on ? ["dashboard-client-secret", "dashboard-cookie-secret"] : []
}

# ---- the way out, for the sign-in proxy only ----------------------------------------------------------------------------
resource "aws_internet_gateway" "this" {
  count  = local.dash_on ? 1 : 0
  vpc_id = aws_vpc.this.id
  tags   = { Name = var.name }
}

resource "aws_subnet" "public" {
  for_each          = local.dash_on ? local.public_cidrs : {}
  vpc_id            = aws_vpc.this.id
  availability_zone = each.key
  cidr_block        = each.value
  tags              = { Name = "${var.name}-public-${each.key}" }
}

resource "aws_route_table" "public" {
  count  = local.dash_on ? 1 : 0
  vpc_id = aws_vpc.this.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.this[0].id
  }
  tags = { Name = "${var.name}-public" }
}

resource "aws_route_table_association" "public" {
  for_each       = aws_subnet.public
  subnet_id      = each.value.id
  route_table_id = aws_route_table.public[0].id
}

resource "aws_eip" "nat" {
  count  = local.dash_on ? 1 : 0
  domain = "vpc"
  tags   = { Name = "${var.name}-nat" }
}

# one NAT gateway, in the first zone: the sign-in proxy only needs the provider, and a second one doubles the cost
resource "aws_nat_gateway" "this" {
  count         = local.dash_on ? 1 : 0
  allocation_id = aws_eip.nat[0].id
  subnet_id     = aws_subnet.public[var.availability_zones[0]].id
  tags          = { Name = var.name }
  depends_on    = [aws_internet_gateway.this]
}

resource "aws_subnet" "egress" {
  for_each          = local.dash_on ? local.egress_cidrs : {}
  vpc_id            = aws_vpc.this.id
  availability_zone = each.key
  cidr_block        = each.value
  tags              = { Name = "${var.name}-egress-${each.key}" }
}

resource "aws_route_table" "egress" {
  count  = local.dash_on ? 1 : 0
  vpc_id = aws_vpc.this.id
  route {
    cidr_block     = "0.0.0.0/0"
    nat_gateway_id = aws_nat_gateway.this[0].id
  }
  tags = { Name = "${var.name}-egress" }
}

resource "aws_route_table_association" "egress" {
  for_each       = aws_subnet.egress
  subnet_id      = each.value.id
  route_table_id = aws_route_table.egress[0].id
}

# ---- who may talk to whom -----------------------------------------------------------------------------------------------
resource "aws_security_group" "signin" {
  count       = local.dash_on ? 1 : 0
  name        = "${var.name}-signin"
  description = "OneDoorAI dashboard sign-in proxy"
  vpc_id      = aws_vpc.this.id
}

resource "aws_vpc_security_group_ingress_rule" "signin_from_alb" {
  count                        = local.dash_on ? 1 : 0
  security_group_id            = aws_security_group.signin[0].id
  referenced_security_group_id = aws_security_group.this["alb"].id
  ip_protocol                  = "tcp"
  from_port                    = 4180
  to_port                      = 4180
}

resource "aws_vpc_security_group_ingress_rule" "dashboard_from_signin" {
  count                        = local.dash_on ? 1 : 0
  security_group_id            = aws_security_group.this["dashboard"].id
  referenced_security_group_id = aws_security_group.signin[0].id
  ip_protocol                  = "tcp"
  from_port                    = 8080
  to_port                      = 8080
}

# inside the VPC (the dashboard, the endpoints), and HTTPS out (the identity provider)
resource "aws_vpc_security_group_egress_rule" "signin_inside" {
  count             = local.dash_on ? 1 : 0
  security_group_id = aws_security_group.signin[0].id
  cidr_ipv4         = var.vpc_cidr
  ip_protocol       = "-1"
}

resource "aws_vpc_security_group_egress_rule" "signin_https" {
  count             = local.dash_on ? 1 : 0
  security_group_id = aws_security_group.signin[0].id
  cidr_ipv4         = "0.0.0.0/0"
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

# ---- secrets: the client's (put by deploy.sh from DASHBOARD_CLIENT_SECRET, never in state) and the cookie's (made here,
# write-only) -----------------------------------------------------------------------------------------------------------------
ephemeral "random_password" "cookie" {
  length  = 32 # oauth2-proxy takes a 32-byte cookie secret as it is
  special = false
}

resource "aws_secretsmanager_secret" "dashboard" {
  for_each                = toset(local.dash_secrets)
  name                    = "${var.name}/platform/${each.key}"
  recovery_window_in_days = var.deletion_protection ? 7 : 0
}

resource "aws_secretsmanager_secret_version" "dashboard_cookie" {
  count                    = local.dash_on ? 1 : 0
  secret_id                = aws_secretsmanager_secret.dashboard["dashboard-cookie-secret"].id
  secret_string_wo         = ephemeral.random_password.cookie.result
  secret_string_wo_version = 1
}

# ---- the dashboard's role: read the evidence, nothing else (its database user may only SELECT) ---------------------------
resource "aws_iam_role" "dashboard" {
  count              = local.dash_on ? 1 : 0
  name               = "${var.name}-dashboard"
  assume_role_policy = data.aws_iam_policy_document.tasks_trust.json
}

data "aws_iam_policy_document" "dashboard" {
  count = local.dash_on && var.eval_gate ? 1 : 0
  statement {
    sid       = "ReadEvidence"
    actions   = ["s3:GetObject", "s3:ListBucket"]
    resources = ["arn:${local.arn}:s3:::${aws_s3_bucket.records["evidence"].bucket}", "arn:${local.arn}:s3:::${aws_s3_bucket.records["evidence"].bucket}/*"]
  }
}

resource "aws_iam_role_policy" "dashboard" {
  count  = local.dash_on && var.eval_gate ? 1 : 0
  name   = "dashboard"
  role   = aws_iam_role.dashboard[0].id
  policy = data.aws_iam_policy_document.dashboard[0].json
}

# ---- the tasks ------------------------------------------------------------------------------------------------------------
resource "aws_service_discovery_service" "dashboard" {
  count = local.dash_on ? 1 : 0
  name  = "dashboard"
  dns_config {
    namespace_id = aws_service_discovery_private_dns_namespace.this.id
    dns_records {
      type = "A"
      ttl  = 10
    }
  }
}

resource "aws_ecs_task_definition" "dashboard" {
  count                    = local.dash_on ? 1 : 0
  family                   = "${var.name}-dashboard"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.dashboard.cpu
  memory                   = var.dashboard.memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.dashboard[0].arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode([{
    name         = "dashboard"
    image        = var.images.dashboard
    essential    = true
    portMappings = [{ containerPort = 8080, protocol = "tcp" }]
    environment = concat([
      { name = "AWS_REGION", value = var.region },
      { name = "DASHBOARD_AUTH", value = "proxy" },
      { name = "DASHBOARD_PROXY_FROM", value = join(",", values(local.egress_cidrs)) },
      { name = "DASHBOARD_DAYS", value = tostring(var.dashboard.days) },
      { name = "COST_SINK", value = "postgres" },
      ], var.eval_gate ? [
      { name = "EVIDENCE_STORE", value = "s3" },
      { name = "EVIDENCE_BUCKET", value = aws_s3_bucket.records["evidence"].bucket },
    ] : [])
    secrets          = [{ name = "COST_SINK_DSN", valueFrom = local.secret_arn["usage-reader-dsn"] }]
    logConfiguration = local.logging["dashboard"]
  }])
  lifecycle {
    precondition {
      condition     = try(var.images.dashboard, null) != null && try(var.images.signin, null) != null
      error_message = "dashboard needs its images: images.dashboard and images.signin (deploy.sh with DASHBOARD=on)."
    }
  }
}

resource "aws_ecs_service" "dashboard" {
  count           = local.dash_on ? 1 : 0
  name            = "${var.name}-dashboard"
  cluster         = aws_ecs_cluster.this.id
  task_definition = aws_ecs_task_definition.dashboard[0].arn
  desired_count   = 1
  launch_type     = "FARGATE"
  network_configuration {
    subnets          = [for s in aws_subnet.private : s.id]
    security_groups  = [aws_security_group.this["dashboard"].id]
    assign_public_ip = false
  }
  service_registries {
    registry_arn = aws_service_discovery_service.dashboard[0].arn
  }
}

resource "aws_ecs_task_definition" "signin" {
  count                    = local.dash_on ? 1 : 0
  family                   = "${var.name}-signin"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 256
  memory                   = 512
  execution_role_arn       = aws_iam_role.execution.arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode([{
    name         = "signin"
    image        = var.images.signin
    essential    = true
    portMappings = [{ containerPort = 4180, protocol = "tcp" }]
    environment = concat([
      { name = "OAUTH2_PROXY_PROVIDER", value = "oidc" },
      { name = "OAUTH2_PROXY_OIDC_ISSUER_URL", value = var.dashboard.oidc_issuer },
      { name = "OAUTH2_PROXY_CLIENT_ID", value = var.dashboard.client_id },
      { name = "OAUTH2_PROXY_EMAIL_DOMAINS", value = join(",", var.dashboard.email_domains) },
      { name = "OAUTH2_PROXY_HTTP_ADDRESS", value = "0.0.0.0:4180" },
      { name = "OAUTH2_PROXY_REDIRECT_URL", value = "https://${local.dash_domain}/oauth2/callback" },
      { name = "OAUTH2_PROXY_UPSTREAMS", value = "http://dashboard.svc.${var.domain}:8080" },
      { name = "OAUTH2_PROXY_PASS_USER_HEADERS", value = "true" }, # X-Forwarded-Email, set by the proxy (a caller's own is replaced)
      { name = "OAUTH2_PROXY_COOKIE_SECURE", value = "true" },
      { name = "OAUTH2_PROXY_REVERSE_PROXY", value = "true" },
      { name = "OAUTH2_PROXY_SKIP_PROVIDER_BUTTON", value = "true" },
    ])
    secrets = [
      { name = "OAUTH2_PROXY_CLIENT_SECRET", valueFrom = aws_secretsmanager_secret.dashboard["dashboard-client-secret"].arn },
      { name = "OAUTH2_PROXY_COOKIE_SECRET", valueFrom = aws_secretsmanager_secret.dashboard["dashboard-cookie-secret"].arn },
    ]
    logConfiguration = local.logging["signin"]
  }])
}

resource "aws_lb_target_group" "signin" {
  count                = local.dash_on ? 1 : 0
  name                 = "${var.name}-signin"
  port                 = 4180
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = aws_vpc.this.id
  deregistration_delay = 15
  health_check {
    path    = "/ping"
    matcher = "200"
  }
}

resource "aws_lb_listener_rule" "dashboard" {
  count        = local.dash_on ? 1 : 0
  listener_arn = aws_lb_listener.https.arn
  priority     = 10
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.signin[0].arn
  }
  condition {
    host_header {
      values = [local.dash_domain]
    }
  }
}

resource "aws_ecs_service" "signin" {
  count                             = local.dash_on ? 1 : 0
  name                              = "${var.name}-signin"
  cluster                           = aws_ecs_cluster.this.id
  task_definition                   = aws_ecs_task_definition.signin[0].arn
  desired_count                     = 1
  launch_type                       = "FARGATE"
  health_check_grace_period_seconds = 60
  network_configuration {
    subnets          = [for s in aws_subnet.egress : s.id]
    security_groups  = [aws_security_group.signin[0].id]
    assign_public_ip = false
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.signin[0].arn
    container_name   = "signin"
    container_port   = 4180
  }
  depends_on = [aws_lb_listener_rule.dashboard, aws_route_table_association.egress]
}

resource "aws_route53_record" "dashboard" {
  count   = local.dash_on ? 1 : 0
  zone_id = aws_route53_zone.private.zone_id
  name    = local.dash_domain
  type    = "A"
  alias {
    name                   = aws_lb.this.dns_name
    zone_id                = aws_lb.this.zone_id
    evaluate_target_health = true
  }
}

output "dashboard_url" {
  value       = local.dash_on ? "https://${local.dash_domain}" : null
  description = "The dashboard's address (inside the VPC, or from app_cidrs through the customer's own networking)"
}

output "signin_subnets" {
  value = [for s in aws_subnet.egress : s.id]
}
