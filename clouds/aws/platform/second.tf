# The second region (second_region), as the Google Cloud edition's second region: the same door in another region,
# with its own network, load balancer, Redis and door tasks, and door.<domain> failing over to it. AWS has no
# cross-region internal load balancer, so the address fails over in DNS: Route 53 failover records in the private zone,
# each load balancer's health read from a CloudWatch alarm on its healthy door copies (Route 53's own checkers cannot
# reach private addresses). The database stays in the first region, reached over VPC peering; its copy in the second
# region (db_replica) is made the database by scripts/db_failover.sh and copied back by scripts/db_failback.sh. Redis
# is per region: limits are counted per region, as on Google Cloud. The key desk, the developers' door, the dashboard,
# the admin service and the jobs stay in the first region.
#
# second_region.region may be the first region itself: the second stack then runs beside the first, which tests the
# failover in one region (what the live test does in an account limited to one region). Replication to another region
# (secrets, images, guardrails) is made only when the regions differ.
locals {
  two        = var.second_region != null
  r2         = try(var.second_region.region, var.region)
  cross      = local.two && local.r2 != var.region
  n2         = "${var.name}-2"
  cidr2      = try(var.second_region.vpc_cidr, "10.81.0.0/16")
  subnets2   = local.two ? { for i, z in var.second_region.availability_zones : z => cidrsubnet(local.cidr2, 4, i) } : {}
  kms2       = local.cross ? try(var.kms_keys[local.r2], null) : local.kms
  replica_on = local.two && try(var.second_region.db_replica, true)
  db_host    = "db.${var.domain}" # the name record below, made with one region or two (A46)
  # the upgrade lane: the migration, the admin service and the second region's door take the new image first
  lane_image = coalesce(var.canary_door, var.images.door)
  # an image in this account's ECR, as the second region sees it (replicated there when the regions differ)
  in_r2     = { for k, v in { door = local.lane_image, words = var.images.words } : k => v == null ? null : (local.cross ? replace(v, ".${var.region}.", ".${local.r2}.") : v) }
  r2_secret = { for k, a in local.secret_arn : k => local.cross ? replace(a, ":${var.region}:", ":${local.r2}:") : a }
  # the platform secrets the second region's door is given (copied there when the regions differ)
  second_secrets = ["database-url", "master-key", "salt-key", "usage-writer-dsn"]
  guardrails2    = local.cross ? module.guardrails_second.guardrails : module.guardrails.guardrails
  default_guardrail2 = !local.guardrail_on ? null : (var.bedrock_guardrail != null ? (local.cross ? try(var.second_region.bedrock_guardrail, null) : var.bedrock_guardrail) : {
    id = local.guardrails2[var.name].id, version = local.guardrails2[var.name].version
  })
  team_guardrails2 = merge(
    { for t, n in module.settings.team_safety : t => "${local.guardrails2["${var.name}-${n}"].id}:${local.guardrails2["${var.name}-${n}"].version}" if local.guardrail_on },
    local.judge_key != null ? { (local.judge_key) = "${local.guardrails2["${var.name}-judge"].id}:${local.guardrails2["${var.name}-judge"].version}" } : {},
  )
  # the first door's settings, with the second region's Redis, region and guardrails
  door_env2 = [for e in local.door_env : (
    e.name == "REDIS_HOST" ? { name = e.name, value = try(aws_elasticache_replication_group.second[0].primary_endpoint_address, "") } :
    e.name == "AWS_REGION" ? { name = e.name, value = local.r2 } :
    e.name == "BEDROCK_GUARDRAIL_ID" ? { name = e.name, value = try(local.default_guardrail2.id, "") } :
    e.name == "BEDROCK_GUARDRAIL_VERSION" ? { name = e.name, value = try(local.default_guardrail2.version, "") } :
    e.name == "BEDROCK_GUARDRAILS" ? { name = e.name, value = jsonencode(local.team_guardrails2) } : e
  )]
  door_secrets2 = [for x in local.door_secrets : (
    x.name == "REDIS_PASSWORD" ? { name = x.name, valueFrom = try(aws_secretsmanager_secret.redis2[0].arn, "") } :
    { name = x.name, valueFrom = local.r2_secret[[for k, a in local.secret_arn : k if a == x.valueFrom][0]] }
  )]
  log2 = "/${var.name}/door-2"
  # two ranges overlap when they are the same network at the shorter of their two prefixes
  min_prefix = min(tonumber(split("/", var.vpc_cidr)[1]), tonumber(split("/", local.cidr2)[1]))
}

# what a second region in another region cannot take yet: said in the plan, before anything is made
resource "terraform_data" "second_region_fits" {
  count = local.two || var.canary_door != null ? 1 : 0
  lifecycle {
    precondition {
      condition     = var.canary_door == null || local.two
      error_message = "canary_door (the upgrade lane) needs second_region: the second region's door takes the new image first"
    }
    precondition {
      condition     = !local.two || cidrhost("${cidrhost(var.vpc_cidr, 0)}/${local.min_prefix}", 0) != cidrhost("${cidrhost(local.cidr2, 0)}/${local.min_prefix}", 0)
      error_message = "second_region.vpc_cidr must not overlap vpc_cidr: the two networks are peered"
    }
    precondition {
      condition     = !local.cross || var.certificate_arn == null || try(var.second_region.certificate_arn, null) != null
      error_message = "with your own certificate_arn, give second_region.certificate_arn too (ACM certificates are regional)"
    }
    precondition {
      condition     = !local.cross || !local.guardrail_on || var.bedrock_guardrail == null || try(var.second_region.bedrock_guardrail, null) != null
      error_message = "with your own bedrock_guardrail, give second_region.bedrock_guardrail too (guardrails are regional)"
    }
    precondition {
      condition     = !local.cross || !(local.capture_on || local.agents_on)
      error_message = "a second region in another region does not yet serve teams that keep their words (capture) or agents by OIDC: their buckets and secrets are in the first region only. Use one region, or the second region in the same region"
    }
  }
}

module "guardrails_second" {
  source     = "../guardrails"
  providers  = { aws = aws.second }
  guardrails = local.cross && var.bedrock_guardrail == null ? local.own_guardrails : (local.cross ? { for k, v in local.own_guardrails : k => v if k != var.name } : {})
}

# ---- the network, peered to the first ------------------------------------------------------------------------------------
resource "aws_vpc" "second" {
  provider             = aws.second
  count                = local.two ? 1 : 0
  cidr_block           = local.cidr2
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = local.n2 }
}

resource "aws_subnet" "second" {
  provider          = aws.second
  for_each          = local.subnets2
  vpc_id            = aws_vpc.second[0].id
  availability_zone = each.key
  cidr_block        = each.value
  tags              = { Name = "${local.n2}-${each.key}" }
}

resource "aws_route_table" "second" {
  provider = aws.second
  count    = local.two ? 1 : 0
  vpc_id   = aws_vpc.second[0].id
  tags     = { Name = "${local.n2}-private" }
}

resource "aws_route_table_association" "second" {
  provider       = aws.second
  for_each       = aws_subnet.second
  subnet_id      = each.value.id
  route_table_id = aws_route_table.second[0].id
}

resource "aws_vpc_peering_connection" "second" {
  count       = local.two ? 1 : 0
  vpc_id      = aws_vpc.this.id
  peer_vpc_id = aws_vpc.second[0].id
  peer_region = local.cross ? local.r2 : null
  auto_accept = !local.cross
  tags        = { Name = "${var.name}-to-2" }
}

resource "aws_vpc_peering_connection_accepter" "second" {
  provider                  = aws.second
  count                     = local.cross ? 1 : 0
  vpc_peering_connection_id = aws_vpc_peering_connection.second[0].id
  auto_accept               = true
  tags                      = { Name = "${var.name}-to-2" }
}

locals {
  peering = try(local.cross ? aws_vpc_peering_connection_accepter.second[0].id : aws_vpc_peering_connection.second[0].id, null)
  # the first region's route tables: the private one, and the egress one when it exists
  first_tables = local.two ? concat([aws_route_table.private.id], aws_route_table.egress[*].id) : []
}

resource "aws_route" "to_second" {
  count                     = length(local.first_tables)
  route_table_id            = local.first_tables[count.index]
  destination_cidr_block    = local.cidr2
  vpc_peering_connection_id = local.peering
}

resource "aws_route" "to_first" {
  provider                  = aws.second
  count                     = local.two ? 1 : 0
  route_table_id            = aws_route_table.second[0].id
  destination_cidr_block    = var.vpc_cidr
  vpc_peering_connection_id = local.peering
}

resource "aws_security_group" "second" {
  provider    = aws.second
  for_each    = local.two ? toset(["endpoints", "alb", "door", "redis", "db"]) : toset([])
  name        = "${local.n2}-${each.key}"
  description = "OneDoorAI second region ${each.key}"
  vpc_id      = aws_vpc.second[0].id
}

locals {
  # [to, from, port]: from a group of the second region, or a whole network (the first region's, over the peering)
  second_rules = local.two ? merge(
    {
      endpoints-https = ["endpoints", local.cidr2, 443]
      door-from-alb   = ["door", "alb", 8080]
      redis-from-door = ["redis", "door", 6379]
      db-from-door    = ["db", "door", 5432]
      db-from-first   = ["db", var.vpc_cidr, 5432] # after a failover the first region's door, admin and runner use the copy
      alb-from-first  = ["alb", var.vpc_cidr, 443]
      alb-from-second = ["alb", local.cidr2, 443]
    },
    { for c in var.app_cidrs : "alb-from-${c}" => ["alb", c, 443] },
  ) : {}
}

resource "aws_vpc_security_group_ingress_rule" "second" {
  provider                     = aws.second
  for_each                     = local.second_rules
  security_group_id            = aws_security_group.second[each.value[0]].id
  referenced_security_group_id = can(cidrhost(each.value[1], 0)) ? null : aws_security_group.second[each.value[1]].id
  cidr_ipv4                    = can(cidrhost(each.value[1], 0)) ? each.value[1] : null
  ip_protocol                  = "tcp"
  from_port                    = each.value[2]
  to_port                      = each.value[2]
}

# inside the second network, and to the first region's database over the peering; nothing beyond
resource "aws_vpc_security_group_egress_rule" "second_inside" {
  provider          = aws.second
  for_each          = aws_security_group.second
  security_group_id = each.value.id
  cidr_ipv4         = local.cidr2
  ip_protocol       = "-1"
}

resource "aws_vpc_security_group_egress_rule" "second_to_db" {
  provider          = aws.second
  count             = local.two ? 1 : 0
  security_group_id = aws_security_group.second["door"].id
  cidr_ipv4         = var.vpc_cidr
  ip_protocol       = "tcp"
  from_port         = 5432
  to_port           = 5432
}

resource "aws_vpc_security_group_egress_rule" "second_s3" {
  provider          = aws.second
  count             = local.two ? 1 : 0
  security_group_id = aws_security_group.second["door"].id
  prefix_list_id    = aws_vpc_endpoint.second_s3[0].prefix_list_id
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

# the first region's door, admin, runner and the rest reach the database copy after a failover
resource "aws_vpc_security_group_egress_rule" "to_second_db" {
  for_each          = local.two ? aws_security_group.this : {}
  security_group_id = each.value.id
  cidr_ipv4         = local.cidr2
  ip_protocol       = "tcp"
  from_port         = 5432
  to_port           = 5432
}

# the first region's jobs call door.<domain> (the eval gate, the scorecard, the retirement re-test): after a failover it
# is the second region's load balancer (found live: the runner could reach the copy's database but not the door)
resource "aws_vpc_security_group_egress_rule" "runner_to_second_door" {
  count             = local.two ? 1 : 0
  security_group_id = aws_security_group.this["runner"].id
  cidr_ipv4         = local.cidr2
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

# the first region's database answers the second region's door
resource "aws_vpc_security_group_ingress_rule" "db_from_second" {
  count             = local.two ? 1 : 0
  security_group_id = aws_security_group.this["db"].id
  cidr_ipv4         = local.cidr2
  ip_protocol       = "tcp"
  from_port         = 5432
  to_port           = 5432
}

resource "aws_vpc_endpoint" "second" {
  provider            = aws.second
  for_each            = local.two ? toset(local.interface_endpoints) : toset([])
  vpc_id              = aws_vpc.second[0].id
  service_name        = "com.amazonaws.${local.r2}.${each.key}"
  vpc_endpoint_type   = "Interface"
  private_dns_enabled = true
  subnet_ids          = [for s in aws_subnet.second : s.id]
  security_group_ids  = [aws_security_group.second["endpoints"].id]
  tags                = { Name = "${local.n2}-${replace(each.key, ".", "-")}" }
}

resource "aws_vpc_endpoint" "second_s3" {
  provider          = aws.second
  count             = local.two ? 1 : 0
  vpc_id            = aws_vpc.second[0].id
  service_name      = "com.amazonaws.${local.r2}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = [aws_route_table.second[0].id]
  tags              = { Name = "${local.n2}-s3" }
}

resource "aws_vpc_endpoint_policy" "second_perimeter" {
  provider        = aws.second
  for_each        = local.two ? data.aws_iam_policy_document.perimeter : {}
  vpc_endpoint_id = each.key == "s3" ? aws_vpc_endpoint.second_s3[0].id : aws_vpc_endpoint.second[each.key].id
  policy          = each.value.json
}

# the private zone answers in the second network too (door.<domain>, db.<domain>)
resource "aws_route53_zone_association" "second" {
  count      = local.two ? 1 : 0
  zone_id    = aws_route53_zone.private.zone_id
  vpc_id     = aws_vpc.second[0].id
  vpc_region = local.r2
}

# ---- the database's name, and its copy -------------------------------------------------------------------------------------
# with two regions every task reaches the database as db.<domain>: db_failover.sh points it at the copy
# every app reaches the database as db.<domain>, with one region or two, so the address in the database secrets stays the
# same when a second region is added or taken away (found on Azure, live test 2026-12-21, A46)
resource "aws_route53_record" "db" {
  zone_id = aws_route53_zone.private.zone_id
  name    = "db.${var.domain}"
  type    = "CNAME"
  ttl     = 30
  records = [aws_db_instance.this.address]
}

moved {
  from = aws_route53_record.db[0]
  to   = aws_route53_record.db
}

data "aws_kms_alias" "rds_second" {
  provider = aws.second
  count    = local.cross && local.replica_on && local.kms2 == null ? 1 : 0
  name     = "alias/aws/rds"
}

resource "aws_db_subnet_group" "second" {
  provider   = aws.second
  count      = local.replica_on ? 1 : 0
  name       = local.n2
  subnet_ids = [for s in aws_subnet.second : s.id]
}

resource "aws_db_parameter_group" "second" {
  provider = aws.second
  count    = local.replica_on ? 1 : 0
  name     = local.n2
  family   = "postgres16"
  parameter {
    name  = "rds.force_ssl"
    value = "1"
  }
}

resource "aws_db_instance" "replica" {
  provider                   = aws.second
  count                      = local.replica_on ? 1 : 0
  identifier                 = "${var.name}-copy"
  replicate_source_db        = aws_db_instance.this.arn # an ARN whenever the copy has its own subnet group, even in one region (live test 4)
  instance_class             = var.db_instance_class
  storage_encrypted          = true
  kms_key_id                 = local.cross ? coalesce(local.kms2, try(data.aws_kms_alias.rds_second[0].target_key_arn, null)) : null
  db_subnet_group_name       = aws_db_subnet_group.second[0].name
  parameter_group_name       = aws_db_parameter_group.second[0].name
  vpc_security_group_ids     = [aws_security_group.second["db"].id]
  availability_zone          = var.second_region.availability_zones[0]
  publicly_accessible        = false
  skip_final_snapshot        = true
  deletion_protection        = var.deletion_protection
  auto_minor_version_upgrade = true
  depends_on                 = [aws_vpc_peering_connection.second]
}

# ---- Redis, the load balancer and the door ---------------------------------------------------------------------------------
resource "random_password" "redis2" {
  count   = local.two ? 1 : 0
  length  = 40
  special = false
}

resource "aws_elasticache_subnet_group" "second" {
  provider   = aws.second
  count      = local.two ? 1 : 0
  name       = local.n2
  subnet_ids = [for s in aws_subnet.second : s.id]
}

resource "aws_elasticache_replication_group" "second" {
  provider                   = aws.second
  count                      = local.two ? 1 : 0
  replication_group_id       = local.n2
  description                = "OneDoorAI limits and cooldowns, second region"
  engine                     = "redis"
  engine_version             = "7.1"
  node_type                  = var.redis_node_type
  num_cache_clusters         = 1
  port                       = 6379
  subnet_group_name          = aws_elasticache_subnet_group.second[0].name
  security_group_ids         = [aws_security_group.second["redis"].id]
  at_rest_encryption_enabled = true
  kms_key_id                 = local.kms2
  transit_encryption_enabled = true
  auth_token                 = random_password.redis2[0].result
  automatic_failover_enabled = false
}

resource "aws_secretsmanager_secret" "redis2" {
  provider                = aws.second
  count                   = local.two ? 1 : 0
  name                    = "${var.name}/platform/redis-password-2"
  kms_key_id              = local.kms2
  recovery_window_in_days = var.deletion_protection ? 7 : 0
}

resource "aws_secretsmanager_secret_version" "redis2" {
  provider                 = aws.second
  count                    = local.two ? 1 : 0
  secret_id                = aws_secretsmanager_secret.redis2[0].id
  secret_string_wo         = random_password.redis2[0].result
  secret_string_wo_version = 1
}

# ECS hands the second region's door its secrets (the copies there, or the first region's in one region)
data "aws_iam_policy_document" "execution_second" {
  count = local.two ? 1 : 0
  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = concat([for k in local.second_secrets : "${local.r2_secret[k]}*"], [aws_secretsmanager_secret.redis2[0].arn])
  }
  dynamic "statement" {
    for_each = local.cross && local.kms2 != null ? [1] : []
    content {
      actions   = ["kms:Decrypt"]
      resources = [local.kms2]
      condition {
        test     = "StringEquals"
        variable = "kms:ViaService"
        values   = ["secretsmanager.${local.r2}.amazonaws.com"]
      }
    }
  }
}

resource "aws_iam_role_policy" "execution_second" {
  count  = local.two ? 1 : 0
  name   = "second-region-secrets"
  role   = aws_iam_role.execution.id
  policy = data.aws_iam_policy_document.execution_second[0].json
}

# the door's images in the second region: ECR copies this platform's repositories there
resource "aws_ecr_replication_configuration" "second" {
  count = local.cross ? 1 : 0
  replication_configuration {
    rule {
      destination {
        region      = local.r2
        registry_id = local.account
      }
      repository_filter {
        filter      = "${var.name}/"
        filter_type = "PREFIX_MATCH"
      }
    }
  }
}

resource "aws_acm_certificate" "second" {
  provider          = aws.second
  count             = local.cross && var.certificate_arn == null ? 1 : 0
  private_key       = tls_private_key.door[0].private_key_pem
  certificate_body  = tls_locally_signed_cert.door[0].cert_pem
  certificate_chain = tls_self_signed_cert.ca[0].cert_pem
  depends_on        = [time_sleep.certificate]
  lifecycle {
    create_before_destroy = true
  }
}

resource "aws_lb" "second" {
  provider                   = aws.second
  count                      = local.two ? 1 : 0
  name                       = local.n2
  internal                   = true
  load_balancer_type         = "application"
  subnets                    = [for s in aws_subnet.second : s.id]
  security_groups            = [aws_security_group.second["alb"].id]
  drop_invalid_header_fields = true
  idle_timeout               = 600
  enable_deletion_protection = var.deletion_protection
}

resource "aws_lb_target_group" "second" {
  provider             = aws.second
  count                = local.two ? 1 : 0
  name                 = "${local.n2}-door"
  port                 = 8080
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = aws_vpc.second[0].id
  deregistration_delay = 30
  health_check {
    path                = "/health/liveliness"
    matcher             = "200"
    interval            = 15
    healthy_threshold   = 2
    unhealthy_threshold = 3
  }
}

resource "aws_lb_listener" "second" {
  provider          = aws.second
  count             = local.two ? 1 : 0
  load_balancer_arn = aws_lb.second[0].arn
  port              = 443
  protocol          = "HTTPS"
  ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
  certificate_arn   = local.cross ? coalesce(try(var.second_region.certificate_arn, null), try(aws_acm_certificate.second[0].arn, null)) : coalesce(var.certificate_arn, try(aws_acm_certificate.door[0].arn, null))
  default_action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.second[0].arn
  }
}

resource "aws_ecs_cluster" "second" {
  provider = aws.second
  count    = local.two ? 1 : 0
  name     = local.n2
  setting {
    name  = "containerInsights"
    value = "disabled"
  }
}

resource "aws_cloudwatch_log_group" "second" {
  provider          = aws.second
  count             = local.two ? 1 : 0
  name              = local.log2
  retention_in_days = var.log_days
  kms_key_id        = local.kms2
}

resource "aws_ecs_task_definition" "second" {
  provider                 = aws.second
  count                    = local.two ? 1 : 0
  family                   = "${local.n2}-door"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = var.door_cpu
  memory                   = var.door_memory
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task["door"].arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode(concat(local.capture_on ? [merge(local.words_router[0], {
    image = local.in_r2.words
    environment = [
      { name = "WORDS_BUCKET", value = local.words_bucket },
      { name = "LOG_GROUP", value = local.log2 },
      { name = "AWS_REGION", value = local.r2 },
    ]
    logConfiguration = { logDriver = "awslogs", options = { "awslogs-group" = local.log2, "awslogs-region" = local.r2, "awslogs-stream-prefix" = "router" } }
    })] : [], [{
    name                   = "door"
    image                  = local.in_r2.door
    essential              = true
    command                = local.door_config
    portMappings           = [{ containerPort = 8080, protocol = "tcp" }]
    readonlyRootFilesystem = false
    environment            = concat([{ name = "GATEWAY_ROLE", value = "gateway" }], local.door_env2)
    secrets                = local.door_secrets2
    logConfiguration = local.capture_on ? { logDriver = "awsfirelens", options = {} } : {
      logDriver = "awslogs", options = { "awslogs-group" = local.log2, "awslogs-region" = local.r2, "awslogs-stream-prefix" = "door" }
    }
  }]))
}

resource "aws_ecs_service" "second" {
  provider                           = aws.second
  count                              = local.two ? 1 : 0
  name                               = "${local.n2}-door"
  cluster                            = aws_ecs_cluster.second[0].id
  task_definition                    = aws_ecs_task_definition.second[0].arn
  desired_count                      = var.second_region.door_count
  launch_type                        = "FARGATE"
  deployment_minimum_healthy_percent = 50
  deployment_maximum_percent         = 200
  health_check_grace_period_seconds  = 120
  network_configuration {
    subnets          = [for s in aws_subnet.second : s.id]
    security_groups  = [aws_security_group.second["door"].id]
    assign_public_ip = false
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.second[0].arn
    container_name   = "door"
    container_port   = 8080
  }
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  depends_on = [aws_lb_listener.second, aws_iam_role_policy.execution_second]
}

# ---- failover: each load balancer's health from its healthy door copies ---------------------------------------------------
# On every platform, not only with a second region: with no copy left the load balancer answers 503 itself, which the
# door-5xx alarm (the copies' own errors) never sees (found live).
resource "aws_cloudwatch_metric_alarm" "healthy_primary" {
  count               = 1
  alarm_name          = "${var.name}-door-down"
  alarm_description   = local.two ? "No healthy door copy in the first region: door.${var.domain} moves to the second region" : "No healthy door copy: every call to door.${var.domain} fails"
  namespace           = "AWS/ApplicationELB"
  metric_name         = "HealthyHostCount"
  dimensions          = { LoadBalancer = aws_lb.this.arn_suffix, TargetGroup = aws_lb_target_group.door.arn_suffix }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching" # a target group with no copies left publishes no HealthyHostCount at all (found live)
  alarm_actions       = [aws_sns_topic.alarms.arn]
  ok_actions          = [aws_sns_topic.alarms.arn]
}

resource "aws_cloudwatch_metric_alarm" "healthy_second" {
  provider            = aws.second
  count               = local.two ? 1 : 0
  alarm_name          = "${local.n2}-door-down"
  alarm_description   = "No healthy door copy in the second region"
  namespace           = "AWS/ApplicationELB"
  metric_name         = "HealthyHostCount"
  dimensions          = { LoadBalancer = aws_lb.second[0].arn_suffix, TargetGroup = aws_lb_target_group.second[0].arn_suffix }
  statistic           = "Maximum"
  period              = 60
  evaluation_periods  = 1
  threshold           = 1
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "breaching"                                   # a target group with no copies left publishes no HealthyHostCount at all (found live)
  alarm_actions       = local.cross ? [] : [aws_sns_topic.alarms.arn] # an alarm's topic is in its own region
}

resource "aws_route53_health_check" "door" {
  for_each = local.two ? {
    primary = { alarm = aws_cloudwatch_metric_alarm.healthy_primary[0].alarm_name, region = var.region }
    second  = { alarm = aws_cloudwatch_metric_alarm.healthy_second[0].alarm_name, region = local.r2 }
  } : {}
  type                    = "CLOUDWATCH_METRIC"
  cloudwatch_alarm_name   = each.value.alarm
  cloudwatch_alarm_region = each.value.region
  # Route 53 reads the alarm's metric, not its state, and a door with no copy left publishes no data at all: "no data"
  # must be unhealthy, or a door that is gone stays "healthy" for ever (found live). A rare gap in AWS's own metrics
  # then sends calls to the other door for a minute, which is harmless.
  insufficient_data_health_status = "Unhealthy"
  tags                            = { Name = "${var.name}-door-${each.key}" }
}

resource "aws_route53_record" "door_second" {
  count           = local.two ? 1 : 0
  zone_id         = aws_route53_zone.private.zone_id
  name            = "door.${var.domain}"
  type            = "A"
  set_identifier  = "second"
  health_check_id = aws_route53_health_check.door["second"].id
  failover_routing_policy {
    type = "SECONDARY"
  }
  alias {
    name                   = aws_lb.second[0].dns_name
    zone_id                = aws_lb.second[0].zone_id
    evaluate_target_health = true
  }
}

output "second_region" {
  value = local.two ? {
    region       = local.r2
    cluster      = aws_ecs_cluster.second[0].name
    door_service = aws_ecs_service.second[0].name
    subnets      = [for s in aws_subnet.second : s.id]
    door_group   = aws_security_group.second["door"].id
  } : null
  description = "The second region's door (null: one region)"
}

output "db_failover" {
  value = local.two ? {
    name          = var.name
    region        = var.region
    second_region = local.r2
    primary       = aws_db_instance.this.identifier
    replica       = try(aws_db_instance.replica[0].identifier, null)
    zone          = aws_route53_zone.private.zone_id
    record        = "db.${var.domain}"
    state_bucket  = var.state_bucket
    cluster       = aws_ecs_cluster.this.name
    services      = compact([aws_ecs_service.door.name, aws_ecs_service.admin.name, try(aws_ecs_service.developer[0].name, ""), try(aws_ecs_service.keydesk[0].name, ""), try(aws_ecs_service.dashboard[0].name, "")])
    cluster2      = aws_ecs_cluster.second[0].name
    services2     = [aws_ecs_service.second[0].name]
    runner_task   = aws_ecs_task_definition.runner.family
    subnets       = [for s in aws_subnet.private : s.id]
    runner_group  = aws_security_group.this["runner"].id
  } : null
  description = "What scripts/db_failover.sh and db_failback.sh need: terraform output -json db_failover | db_failover.sh"
}
