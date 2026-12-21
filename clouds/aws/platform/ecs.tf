# ECS on Fargate: the door (a service behind the load balancer, in both zones), the admin service (reached by the runner
# only, by name: admin.svc.<domain>), and two tasks run on demand or on a schedule: migrate (LiteLLM's database schema,
# before a new door) and the runner (the config step, the key step, the eval gate, budgets, the admin record, dbinit).
# Each has its own task role with only what it needs.

variable "state_bucket" {
  type        = string
  description = "The S3 bucket holding Terraform state (made by clouds/aws/scripts/bootstrap.sh): the runner keeps the config step's state under config/"
}

data "aws_caller_identity" "this" {}
data "aws_partition" "this" {}

locals {
  account = data.aws_caller_identity.this.account_id
  kms     = try(var.kms_keys[var.region], null) # null: AWS's own keys
  arn     = data.aws_partition.this.partition
  # the Bedrock models the settings serve: a cross-region profile (eu.amazon.nova-micro-v1:0) and the model it routes to
  bedrock_models   = distinct([for d in module.settings.deployments : d.model if d.provider == "bedrock"])
  bedrock_profiles = [for m in local.bedrock_models : m if can(regex("^(eu|us|apac|us-gov|global)[.]", m))]
  bedrock_bases    = distinct([for m in local.bedrock_models : replace(m, "/^(eu|us|apac|us-gov|global)[.]/", "")])
  guardrail_on     = contains(split(",", var.guardrails), "bedrock-guardrails")
  door_url         = "https://door.${var.domain}"
  admin_url        = "http://admin.svc.${var.domain}:8080"
  ca_pem           = try(tls_self_signed_cert.ca[0].cert_pem, "")
  secret_arn       = { for k, s in merge(aws_secretsmanager_secret.this, aws_secretsmanager_secret.dashboard) : k => s.arn }
  log              = { for k in concat(["door", "admin", "migrate", "runner"], local.dash_on ? ["dashboard", "signin"] : []) : k => "/${var.name}/${k}" }
}

resource "aws_ecs_cluster" "this" {
  name = var.name
  setting {
    name  = "containerInsights"
    value = "disabled"
  }
}

resource "aws_cloudwatch_log_group" "this" {
  for_each          = local.log
  name              = each.value
  retention_in_days = var.log_days
  kms_key_id        = local.kms
}

# ---- roles ----------------------------------------------------------------------------------------------------------------
data "aws_iam_policy_document" "tasks_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ecs-tasks.amazonaws.com"]
    }
    condition {
      test     = "StringEquals"
      variable = "aws:SourceAccount"
      values   = [local.account]
    }
  }
}

# ECS itself: pulls the images, writes the logs and hands each task its secrets
resource "aws_iam_role" "execution" {
  name               = "${var.name}-execution"
  assume_role_policy = data.aws_iam_policy_document.tasks_trust.json
}

resource "aws_iam_role_policy_attachment" "execution" {
  role       = aws_iam_role.execution.name
  policy_arn = "arn:${local.arn}:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
}

data "aws_iam_policy_document" "execution_secrets" {
  statement {
    actions   = ["secretsmanager:GetSecretValue"]
    resources = values(local.secret_arn)
  }
}

resource "aws_iam_role_policy" "execution_secrets" {
  name   = "platform-secrets"
  role   = aws_iam_role.execution.id
  policy = data.aws_iam_policy_document.execution_secrets.json
}

resource "aws_iam_role" "task" {
  for_each           = toset(["door", "admin", "runner"])
  name               = "${var.name}-${each.key}"
  assume_role_policy = data.aws_iam_policy_document.tasks_trust.json
}

# the door: the catalogue's Bedrock models only, in the allowed regions (an EU profile may route to any of them), and
# the Bedrock guardrail when it is on. Nothing else.
data "aws_iam_policy_document" "door" {
  statement {
    sid     = "Models"
    actions = ["bedrock:InvokeModel", "bedrock:InvokeModelWithResponseStream"]
    resources = concat(
      flatten([for r in var.bedrock_regions : [for b in local.bedrock_bases : "arn:${local.arn}:bedrock:${r}::foundation-model/${b}"]]),
      flatten([for r in var.bedrock_regions : [for p in local.bedrock_profiles : "arn:${local.arn}:bedrock:${r}:${local.account}:inference-profile/${p}"]]),
      ["arn:${local.arn}:bedrock:${var.region}::foundation-model/none"], # a policy needs one resource even with no models yet
    )
  }
  dynamic "statement" {
    for_each = local.guardrail_on ? [1] : []
    content {
      sid     = "Guardrail"
      actions = ["bedrock:ApplyGuardrail"]
      resources = distinct(concat(
        ["arn:${local.arn}:bedrock:${var.region}:${local.account}:guardrail/${local.default_guardrail.id}"],
        [for k, g in module.guardrails.guardrails : g.arn],
      ))
    }
  }
}

resource "aws_iam_role_policy" "door" {
  name   = "door"
  role   = aws_iam_role.task["door"].id
  policy = data.aws_iam_policy_document.door.json
}

# the runner: the config step's state, the key store's secrets (every place under <name>/, never the platform's own),
# the evidence and admin-record buckets (write once: no delete), and the gate's eval keys through the same store
data "aws_iam_policy_document" "runner" {
  statement {
    sid       = "State"
    actions   = ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"]
    resources = ["arn:${local.arn}:s3:::${var.state_bucket}/config/*"]
  }
  statement {
    sid       = "StateList"
    actions   = ["s3:ListBucket"]
    resources = ["arn:${local.arn}:s3:::${var.state_bucket}"]
  }
  statement {
    sid = "Keys"
    actions = ["secretsmanager:GetSecretValue", "secretsmanager:PutSecretValue", "secretsmanager:CreateSecret",
      "secretsmanager:ListSecretVersionIds", "secretsmanager:UpdateSecretVersionStage", "secretsmanager:DescribeSecret",
    "secretsmanager:TagResource"]
    resources = ["arn:${local.arn}:secretsmanager:${var.region}:${local.account}:secret:${var.name}/*"]
  }
  statement {
    sid       = "NotThePlatformsOwn"
    effect    = "Deny"
    actions   = ["secretsmanager:PutSecretValue", "secretsmanager:CreateSecret", "secretsmanager:UpdateSecretVersionStage"]
    resources = ["arn:${local.arn}:secretsmanager:${var.region}:${local.account}:secret:${var.name}/platform/*"]
  }
  dynamic "statement" {
    for_each = var.price_check ? [1] : []
    content {
      sid       = "PriceCheck" # the account's Bedrock cost, read-only
      actions   = ["ce:GetCostAndUsage"]
      resources = ["*"]
    }
  }
  dynamic "statement" {
    for_each = length(local.record_buckets) > 0 ? [1] : []
    content {
      sid       = "Records"
      actions   = ["s3:PutObject", "s3:GetObject", "s3:ListBucket"]
      resources = flatten([for b in local.record_buckets : ["arn:${local.arn}:s3:::${b}", "arn:${local.arn}:s3:::${b}/*"]])
    }
  }
}

resource "aws_iam_role_policy" "runner" {
  name   = "runner"
  role   = aws_iam_role.task["runner"].id
  policy = data.aws_iam_policy_document.runner.json
}

# ---- task definitions ----------------------------------------------------------------------------------------------------
locals {
  common_env = [
    { name = "GATEWAY_CLOUD", value = "aws" },
    { name = "AWS_REGION", value = var.region },
    { name = "REDIS_HOST", value = aws_elasticache_replication_group.this.primary_endpoint_address },
    { name = "REDIS_PORT", value = "6379" },
    { name = "REDIS_SSL", value = "True" },
    { name = "KEY_STORE", value = "aws-secrets-manager" },
    { name = "KEY_STORE_PREFIX", value = var.name },
    { name = "KEY_STORE_KMS_KEY", value = local.kms == null ? "" : local.kms }, # secrets a job makes (agents' map, issuer keys)
  ]
  litellm_secrets = [
    { name = "DATABASE_URL", valueFrom = local.secret_arn["database-url"] },
    { name = "LITELLM_MASTER_KEY", valueFrom = local.secret_arn["master-key"] },
    { name = "LITELLM_SALT_KEY", valueFrom = local.secret_arn["salt-key"] },
    { name = "REDIS_PASSWORD", valueFrom = local.secret_arn["redis-password"] },
  ]
  logging = { for k, g in local.log : k => {
    logDriver = "awslogs"
    options   = { "awslogs-group" = g, "awslogs-region" = var.region, "awslogs-stream-prefix" = k }
  } }
  door_config = ["--config", "/etc/litellm/config-aws.yaml", "--port", "8080", "--num_workers", "1"]

  # the platform's switches for LiteLLM's own config, laid over it when the door starts (onedoorai.litellm.guard), as
  # on Google Cloud: unset switches change nothing
  general_settings = merge(
    var.spend_log_days == null ? {} : { maximum_spend_logs_retention_period = "${var.spend_log_days}d" },
    length(module.settings.tool_servers) > 0 ? { require_key_mcp_access_defined = true } : {},
    var.db_pool_per_task == null ? {} : { database_connection_pool_limit = var.db_pool_per_task },
  )
  gateway_settings = merge(
    length(local.general_settings) == 0 ? {} : { general_settings = local.general_settings },
    local.capture_on ? { litellm_settings = { callbacks = ["usage.usage", "capture.capture"] } } : {},
    # tool servers: listed here; a key gets none unless granted (the key step grants each agent its own)
    length(module.settings.tool_servers) > 0 ? { mcp_servers = module.settings.tool_servers } : {},
  )
  # what the door (and, later, the developers' door) is given beyond common_env
  door_switches = concat(
    length(local.gateway_settings) == 0 ? [] : [{ name = "GATEWAY_SETTINGS", value = jsonencode(local.gateway_settings) }],
    length(module.settings.tool_servers) > 0 ? concat([{ name = "MCP_ON", value = "1" }], var.check_tool_traffic ? [{ name = "CHECK_TOOL_TRAFFIC", value = "1" }] : []) : [],
    length(module.settings.team_provider_tools) > 0 ? [{ name = "PROVIDER_TOOLS", value = jsonencode(module.settings.team_provider_tools) }] : [],
    local.capture_on ? [{ name = "CAPTURE_TEAMS", value = jsonencode(sort(keys(module.settings.capture))) }] : [],
    local.door_agents,
  )
  # with capture, the door's lines go through its log router (words.tf), which keeps the words out of CloudWatch Logs
  door_logging = local.capture_on ? { logDriver = "awsfirelens", options = {} } : local.logging["door"]
  words_router = local.capture_on ? [{
    name              = "log-router"
    image             = var.images.words
    essential         = true
    memoryReservation = 64
    user              = "0"
    firelensConfiguration = {
      type    = "fluentbit"
      options = { "config-file-type" = "file", "config-file-value" = "/fluent-bit/etc/words.conf", "enable-ecs-log-metadata" = "false" }
    }
    environment = [
      { name = "WORDS_BUCKET", value = local.words_bucket },
      { name = "LOG_GROUP", value = local.log["door"] },
      { name = "AWS_REGION", value = var.region },
    ]
    logConfiguration = { logDriver = "awslogs", options = { "awslogs-group" = local.log["door"], "awslogs-region" = var.region, "awslogs-stream-prefix" = "router" } }
  }] : []
}

resource "aws_ecs_task_definition" "door" {
  family                   = "${var.name}-door"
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
    environment            = concat([{ name = "GATEWAY_ROLE", value = "gateway" }], local.door_env)
    secrets                = local.door_secrets
    logConfiguration       = local.door_logging
  }]))
}

locals {
  # both doors' settings (the apps' door here, the developers' door in developer.tf), beyond their role
  door_env = concat(local.common_env, [
    { name = "DOOR_GUARDRAILS", value = var.guardrails },
    { name = "COST_SINK", value = "postgres" },
    ], local.door_switches, local.guardrail_on ? [
    { name = "BEDROCK_GUARDRAIL_ID", value = local.default_guardrail.id },
    { name = "BEDROCK_GUARDRAIL_VERSION", value = local.default_guardrail.version },
    ] : [], length(local.team_guardrails) > 0 ? [
    { name = "BEDROCK_GUARDRAILS", value = jsonencode(local.team_guardrails) },
  ] : [])
  door_secrets = concat(local.litellm_secrets, [{ name = "COST_SINK_DSN", valueFrom = local.secret_arn["usage-writer-dsn"] }])
}

resource "aws_ecs_task_definition" "admin" {
  family                   = "${var.name}-admin"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 512
  memory                   = 2048
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task["admin"].arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode([{
    name             = "admin"
    image            = local.lane_image
    essential        = true
    command          = local.door_config
    portMappings     = [{ containerPort = 8080, protocol = "tcp" }]
    environment      = concat(local.common_env, [{ name = "GATEWAY_ROLE", value = "admin" }])
    secrets          = local.litellm_secrets
    logConfiguration = local.logging["admin"]
  }])
}

# LiteLLM's database schema, run before a new door revision (the deploy workflow runs it, then updates the services)
resource "aws_ecs_task_definition" "migrate" {
  family                   = "${var.name}-migrate"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024 # as the Google Cloud edition's migrate job: 1 GB was killed for memory (live test 1)
  memory                   = 2048
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task["admin"].arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode([{
    name             = "migrate"
    image            = local.lane_image
    essential        = true
    entryPoint       = ["/app/.venv/bin/python", "/app/litellm/proxy/prisma_migration.py"]
    environment      = [{ name = "DISABLE_SCHEMA_UPDATE", value = "false" }]
    secrets          = [{ name = "DATABASE_URL", valueFrom = local.secret_arn["database-url"] }]
    logConfiguration = local.logging["migrate"]
  }])
}

resource "aws_ecs_task_definition" "runner" {
  family                   = "${var.name}-runner"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 1024
  memory                   = 4096
  execution_role_arn       = aws_iam_role.execution.arn
  task_role_arn            = aws_iam_role.task["runner"].arn
  runtime_platform {
    operating_system_family = "LINUX"
    cpu_architecture        = "X86_64"
  }
  container_definitions = jsonencode([{
    name      = "runner"
    image     = var.images.runner
    essential = true
    environment = concat(local.common_env, [
      { name = "MODE", value = "plan" },
      { name = "STATE_BACKEND", value = "s3" },
      { name = "STATE_BUCKET", value = var.state_bucket },
      { name = "ADMIN_URL", value = local.admin_url },
      { name = "ADMIN_IDENTITY", value = "none" },
      { name = "TF_VAR_cloud", value = "aws" },
      { name = "GATE_KEYS", value = "aws-secrets-manager" },
      { name = "GATE_DOOR", value = "${local.door_url}/v1" },
      { name = "LLM_CA_PEM", value = local.ca_pem },
      ], var.eval_gate ? [
      { name = "EVIDENCE_STORE", value = "s3" },
      { name = "EVIDENCE_BUCKET", value = aws_s3_bucket.records["evidence"].bucket },
      { name = "GATEWAY_CLOUD", value = "aws" }, # 1.1.9: the evidence says where the gate ran
      ] : [], var.audit_record ? [
      { name = "AUDIT_STORE", value = "s3" },
      { name = "AUDIT_BUCKET", value = aws_s3_bucket.records["audit"].bucket },
      ] : [], var.price_check ? [
      { name = "PRICE_CHECK_ABOVE", value = tostring(var.price_check_above) },
      ] : [], local.agents_on ? [
      { name = "AGENTS_SECRET", value = local.agents_secret }, # the key step writes the agents' map here
    ] : [])
    secrets = [
      { name = "TF_VAR_master_key", valueFrom = local.secret_arn["master-key"] },
      { name = "DATABASE_URL", valueFrom = local.secret_arn["database-url"] },
      { name = "USAGE_WRITER_DSN", valueFrom = local.secret_arn["usage-writer-dsn"] },
      { name = "USAGE_READER_DSN", valueFrom = local.secret_arn["usage-reader-dsn"] },
    ]
    logConfiguration = local.logging["runner"]
  }])
}

# ---- services ---------------------------------------------------------------------------------------------------------------
resource "aws_ecs_service" "door" {
  name                               = "${var.name}-door"
  cluster                            = aws_ecs_cluster.this.id
  task_definition                    = aws_ecs_task_definition.door.arn
  desired_count                      = var.door_count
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
    target_group_arn = aws_lb_target_group.door.arn
    container_name   = "door"
    container_port   = 8080
  }
  deployment_circuit_breaker {
    enable   = true
    rollback = true # a bad new door never replaces a working one
  }
  depends_on = [aws_lb_listener.https]
}

resource "aws_ecs_service" "admin" {
  name            = "${var.name}-admin"
  cluster         = aws_ecs_cluster.this.id
  task_definition = aws_ecs_task_definition.admin.arn
  desired_count   = 1
  launch_type     = "FARGATE"
  network_configuration {
    subnets          = [for s in aws_subnet.private : s.id]
    security_groups  = [aws_security_group.this["admin"].id]
    assign_public_ip = false
  }
  service_registries {
    registry_arn = aws_service_discovery_service.admin.arn
  }
}
