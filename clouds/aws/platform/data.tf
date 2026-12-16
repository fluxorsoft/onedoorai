# The database (RDS PostgreSQL: LiteLLM's keys, teams and spend, and the usage records' own database), Redis
# (ElastiCache: shared limits and cooldowns across the door's copies), and the secrets the tasks are given.
# Passwords are made fresh in each run and written only where they are used (write-only arguments): never in state or
# plans. The Redis AUTH token is the exception (ElastiCache keeps it as an ordinary argument): it is in the state, as
# the Google Cloud edition's Redis password is; the state bucket is private, versioned and encrypted.

ephemeral "random_password" "db" {
  length  = 32
  special = false
}

ephemeral "random_password" "master" {
  length  = 40
  special = false
}

ephemeral "random_password" "salt" {
  length  = 40
  special = false
}

ephemeral "random_password" "usage_writer" {
  length  = 32
  special = false
}

ephemeral "random_password" "usage_reader" {
  length  = 32
  special = false
}

resource "random_password" "redis" {
  length  = 40
  special = false
}

resource "aws_db_subnet_group" "this" {
  name       = var.name
  subnet_ids = [for s in aws_subnet.private : s.id]
}

resource "aws_db_parameter_group" "this" {
  name   = var.name
  family = "postgres16"
  parameter {
    name  = "rds.force_ssl" # no plain connections
    value = "1"
  }
}

resource "aws_db_instance" "this" {
  identifier                   = var.name
  engine                       = "postgres"
  engine_version               = "16"
  instance_class               = var.db_instance_class
  allocated_storage            = 20
  max_allocated_storage        = 100
  storage_encrypted            = true
  kms_key_id                   = local.kms
  db_name                      = "litellm"
  username                     = "litellm"
  password_wo                  = ephemeral.random_password.db.result
  password_wo_version          = var.db_password_round
  db_subnet_group_name         = aws_db_subnet_group.this.name
  parameter_group_name         = aws_db_parameter_group.this.name
  vpc_security_group_ids       = [aws_security_group.this["db"].id]
  multi_az                     = var.db_multi_az
  availability_zone            = var.db_multi_az ? null : var.availability_zones[0]
  publicly_accessible          = false
  backup_retention_period      = 7
  deletion_protection          = var.deletion_protection
  skip_final_snapshot          = !var.deletion_protection
  final_snapshot_identifier    = var.deletion_protection ? "${var.name}-final" : null
  auto_minor_version_upgrade   = true
  performance_insights_enabled = false
  copy_tags_to_snapshot        = true
}

resource "aws_elasticache_subnet_group" "this" {
  name       = var.name
  subnet_ids = [for s in aws_subnet.private : s.id]
}

resource "aws_elasticache_replication_group" "this" {
  replication_group_id       = var.name
  description                = "OneDoorAI limits and cooldowns"
  engine                     = "redis"
  engine_version             = "7.1"
  node_type                  = var.redis_node_type
  num_cache_clusters         = 1
  port                       = 6379
  subnet_group_name          = aws_elasticache_subnet_group.this.name
  security_group_ids         = [aws_security_group.this["redis"].id]
  at_rest_encryption_enabled = true
  kms_key_id                 = local.kms
  transit_encryption_enabled = true
  auth_token                 = random_password.redis.result
  automatic_failover_enabled = false
}

# ---- secrets (Secrets Manager): given to the tasks by ECS, never in a task definition's text ----------------------------
locals {
  platform_secrets = ["database-url", "master-key", "salt-key", "redis-password", "usage-writer-dsn", "usage-reader-dsn"]
}

resource "aws_secretsmanager_secret" "this" {
  for_each                = toset(local.platform_secrets)
  name                    = "${var.name}/platform/${each.key}"
  kms_key_id              = local.kms
  recovery_window_in_days = var.deletion_protection ? 7 : 0
  # with second_region in another region: what its door is given, copied there (its Redis password is its own)
  dynamic "replica" {
    for_each = local.cross && contains(local.second_secrets, each.key) ? [1] : []
    content {
      region     = local.r2
      kms_key_id = local.kms2
    }
  }
}

resource "aws_secretsmanager_secret_version" "database_url" {
  secret_id                = aws_secretsmanager_secret.this["database-url"].id
  secret_string_wo         = "postgresql://litellm:${ephemeral.random_password.db.result}@${local.db_host}:5432/litellm?sslmode=require"
  secret_string_wo_version = var.db_password_round
}

resource "aws_secretsmanager_secret_version" "master_key" {
  secret_id                = aws_secretsmanager_secret.this["master-key"].id
  secret_string_wo         = "sk-${ephemeral.random_password.master.result}"
  secret_string_wo_version = 1
}

# never change this one: it encrypts what LiteLLM keeps in the database
resource "aws_secretsmanager_secret_version" "salt_key" {
  secret_id                = aws_secretsmanager_secret.this["salt-key"].id
  secret_string_wo         = "sk-${ephemeral.random_password.salt.result}"
  secret_string_wo_version = 1
}

resource "aws_secretsmanager_secret_version" "redis_password" {
  secret_id                = aws_secretsmanager_secret.this["redis-password"].id
  secret_string_wo         = random_password.redis.result
  secret_string_wo_version = 1
}

# the usage records' database: the door may only INSERT (writer), the dashboard only SELECT (reader); made by the
# runner's dbinit mode with these passwords
resource "aws_secretsmanager_secret_version" "usage_writer" {
  secret_id                = aws_secretsmanager_secret.this["usage-writer-dsn"].id
  secret_string_wo         = "postgresql://usage_writer:${ephemeral.random_password.usage_writer.result}@${local.db_host}:5432/usage?sslmode=require"
  secret_string_wo_version = 1
}

resource "aws_secretsmanager_secret_version" "usage_reader" {
  secret_id                = aws_secretsmanager_secret.this["usage-reader-dsn"].id
  secret_string_wo         = "postgresql://usage_reader:${ephemeral.random_password.usage_reader.result}@${local.db_host}:5432/usage?sslmode=require"
  secret_string_wo_version = 1
}
