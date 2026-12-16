# The developers' door (developer_door), as on Google Cloud: the same image, settings and role as the door, run as
# GATEWAY_ROLE=developer, behind the same load balancer at dev.<domain>. It speaks what coding tools send (the Responses
# API, the Gemini API), takes a person's own key only (never the master key), checks questions whole and does not hold
# answers back. Usage records say door "developers". Off unless developer_door is set: nothing here exists then.
variable "developer_door" {
  type = object({
    count = optional(number, 1)
  })
  default     = null
  description = "The developers' door at dev.<domain> for coding tools (Codex CLI, Gemini CLI) with people's own keys"
}

locals {
  dev_on     = var.developer_door != null
  dev_domain = "dev.${var.domain}" # on the door's certificate too
}

resource "aws_ecs_task_definition" "developer" {
  count                    = local.dev_on ? 1 : 0
  family                   = "${var.name}-developer"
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
  container_definitions = jsonencode(concat(local.words_router, [{
    name                   = "door"
    image                  = var.images.door
    essential              = true
    command                = local.door_config
    portMappings           = [{ containerPort = 8080, protocol = "tcp" }]
    readonlyRootFilesystem = false
    environment            = concat([{ name = "GATEWAY_ROLE", value = "developer" }, { name = "GATEWAY_DOOR", value = "developers" }], local.door_env)
    secrets                = local.door_secrets
    logConfiguration       = local.door_logging
  }]))
}

resource "aws_lb_target_group" "developer" {
  count                = local.dev_on ? 1 : 0
  name                 = "${var.name}-developer"
  port                 = 8080
  protocol             = "HTTP"
  target_type          = "ip"
  vpc_id               = aws_vpc.this.id
  deregistration_delay = 30
  health_check {
    path    = "/health/liveliness"
    matcher = "200"
  }
}

resource "aws_lb_listener_rule" "developer" {
  count        = local.dev_on ? 1 : 0
  listener_arn = aws_lb_listener.https.arn
  priority     = 30
  action {
    type             = "forward"
    target_group_arn = aws_lb_target_group.developer[0].arn
  }
  condition {
    host_header {
      values = [local.dev_domain]
    }
  }
}

resource "aws_ecs_service" "developer" {
  count                              = local.dev_on ? 1 : 0
  name                               = "${var.name}-developer"
  cluster                            = aws_ecs_cluster.this.id
  task_definition                    = aws_ecs_task_definition.developer[0].arn
  desired_count                      = var.developer_door.count
  launch_type                        = "FARGATE"
  deployment_minimum_healthy_percent = 50
  deployment_maximum_percent         = 200
  health_check_grace_period_seconds  = 120
  network_configuration {
    subnets          = [for s in aws_subnet.private : s.id]
    security_groups  = [aws_security_group.this["door"].id]
    assign_public_ip = false
  }
  load_balancer {
    target_group_arn = aws_lb_target_group.developer[0].arn
    container_name   = "door"
    container_port   = 8080
  }
  deployment_circuit_breaker {
    enable   = true
    rollback = true
  }
  depends_on = [aws_lb_listener_rule.developer]
}

resource "aws_route53_record" "developer" {
  count   = local.dev_on ? 1 : 0
  zone_id = aws_route53_zone.private.zone_id
  name    = local.dev_domain
  type    = "A"
  alias {
    name                   = aws_lb.this.dns_name
    zone_id                = aws_lb.this.zone_id
    evaluate_target_health = true
  }
}

output "developer_url" {
  value       = local.dev_on ? "https://${local.dev_domain}" : null
  description = "The developers' door: point coding tools here with a person's own key"
}
