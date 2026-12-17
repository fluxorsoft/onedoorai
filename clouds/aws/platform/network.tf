# The network: private subnets in two zones, no internet gateway, no NAT. AWS services through VPC endpoints (private DNS,
# so the services' usual names resolve to private addresses). Nothing in this VPC can reach the internet.
locals {
  # interface endpoints: Bedrock (models and guardrails), Secrets Manager (keys, task secrets), CloudWatch Logs, ECR
  # (images), STS (role sessions)
  interface_endpoints = ["bedrock-runtime", "secretsmanager", "logs", "ecr.api", "ecr.dkr", "sts"]
  subnets             = { for i, z in var.availability_zones : z => cidrsubnet(var.vpc_cidr, 4, i) }
}

resource "aws_vpc" "this" {
  cidr_block           = var.vpc_cidr
  enable_dns_support   = true
  enable_dns_hostnames = true
  tags                 = { Name = var.name }
}

resource "aws_subnet" "private" {
  for_each          = local.subnets
  vpc_id            = aws_vpc.this.id
  availability_zone = each.key
  cidr_block        = each.value
  tags              = { Name = "${var.name}-${each.key}" }
}

# local routes only (and the S3 gateway endpoint): no route to the internet
resource "aws_route_table" "private" {
  vpc_id = aws_vpc.this.id
  tags   = { Name = "${var.name}-private" }
}

resource "aws_route_table_association" "private" {
  for_each       = aws_subnet.private
  subnet_id      = each.value.id
  route_table_id = aws_route_table.private.id
}

resource "aws_security_group" "endpoints" {
  name        = "${var.name}-endpoints"
  description = "VPC endpoints: HTTPS from inside the VPC"
  vpc_id      = aws_vpc.this.id
}

resource "aws_vpc_security_group_ingress_rule" "endpoints" {
  security_group_id = aws_security_group.endpoints.id
  cidr_ipv4         = var.vpc_cidr
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

resource "aws_vpc_endpoint" "interface" {
  for_each            = toset(local.interface_endpoints)
  vpc_id              = aws_vpc.this.id
  service_name        = "com.amazonaws.${var.region}.${each.key}"
  vpc_endpoint_type   = "Interface"
  private_dns_enabled = true
  subnet_ids          = [for s in aws_subnet.private : s.id]
  security_group_ids  = [aws_security_group.endpoints.id]
  tags                = { Name = "${var.name}-${replace(each.key, ".", "-")}" }
}

resource "aws_vpc_endpoint" "s3" {
  vpc_id            = aws_vpc.this.id
  service_name      = "com.amazonaws.${var.region}.s3"
  vpc_endpoint_type = "Gateway"
  route_table_ids   = concat([aws_route_table.private.id], aws_route_table.egress[*].id) # the egress route table: ECR layers not through the NAT
  tags              = { Name = "${var.name}-s3" }
}

# ---- security groups: who may talk to whom ------------------------------------------------------------------------------
resource "aws_security_group" "this" {
  for_each    = toset(["alb", "door", "admin", "runner", "db", "redis", "dashboard"])
  name        = "${var.name}-${each.key}"
  description = "OneDoorAI ${each.key}"
  vpc_id      = aws_vpc.this.id
}

locals {
  # [to, from security group, port]
  sg_rules = {
    door-from-alb        = ["door", "alb", 8080]
    admin-from-runner    = ["admin", "runner", 8080]
    db-from-door         = ["db", "door", 5432]
    db-from-admin        = ["db", "admin", 5432]
    db-from-runner       = ["db", "runner", 5432]
    db-from-dashboard    = ["db", "dashboard", 5432]
    redis-from-door      = ["redis", "door", 6379]
    redis-from-admin     = ["redis", "admin", 6379]
    redis-from-runner    = ["redis", "runner", 6379]
    alb-from-runner-gate = ["alb", "runner", 443] # the eval gate calls the door, as an app would
  }
}

resource "aws_vpc_security_group_ingress_rule" "between" {
  for_each                     = local.sg_rules
  security_group_id            = aws_security_group.this[each.value[0]].id
  referenced_security_group_id = aws_security_group.this[each.value[1]].id
  ip_protocol                  = "tcp"
  from_port                    = each.value[2]
  to_port                      = each.value[2]
}

# the door's address answers HTTPS from the VPC and the ranges the platform team lists (app_cidrs)
resource "aws_vpc_security_group_ingress_rule" "alb_https" {
  for_each          = toset(concat([var.vpc_cidr], var.app_cidrs))
  security_group_id = aws_security_group.this["alb"].id
  cidr_ipv4         = each.key
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

# everything inside may call out within the VPC only (the endpoints, the database, Redis, the door); the VPC has no
# route beyond it, so this is the network's own limit written down
resource "aws_vpc_security_group_egress_rule" "inside" {
  for_each          = aws_security_group.this
  security_group_id = each.value.id
  cidr_ipv4         = var.vpc_cidr
  ip_protocol       = "-1"
}

# S3 through the gateway endpoint: its prefix list, HTTPS only
resource "aws_vpc_security_group_egress_rule" "s3" {
  for_each          = toset(["door", "admin", "runner", "dashboard"]) # ECR image layers are in S3 too
  security_group_id = aws_security_group.this[each.key].id
  prefix_list_id    = aws_vpc_endpoint.s3.prefix_list_id
  ip_protocol       = "tcp"
  from_port         = 443
  to_port           = 443
}

# ---- names ----------------------------------------------------------------------------------------------------------------
resource "aws_route53_zone" "private" {
  name = var.domain
  vpc {
    vpc_id = aws_vpc.this.id
  }
  lifecycle {
    ignore_changes = [vpc] # the second region's VPC is added by aws_route53_zone_association.second
  }
}

# one region: door.<domain> is the load balancer. With second_region: the first region's while it is healthy, else the
# second's (Route 53 failover records on each load balancer's health, second.tf)
resource "aws_route53_record" "door" {
  zone_id         = aws_route53_zone.private.zone_id
  name            = "door.${var.domain}"
  type            = "A"
  set_identifier  = local.two ? "primary" : null
  health_check_id = local.two ? aws_route53_health_check.door["primary"].id : null
  dynamic "failover_routing_policy" {
    for_each = local.two ? [1] : []
    content {
      type = "PRIMARY"
    }
  }
  alias {
    name                   = aws_lb.this.dns_name
    zone_id                = aws_lb.this.zone_id
    evaluate_target_health = true
  }
}

# the admin service and the database by name, inside the VPC only (Cloud Map for the admin task's address)
resource "aws_service_discovery_private_dns_namespace" "this" {
  name = "svc.${var.domain}"
  vpc  = aws_vpc.this.id
}

resource "aws_service_discovery_service" "admin" {
  name = "admin"
  dns_config {
    namespace_id = aws_service_discovery_private_dns_namespace.this.id
    dns_records {
      type = "A"
      ttl  = 10
    }
  }
}
