output "door_url" {
  value       = "${local.door_url}/v1"
  description = "What apps call (inside the VPC, or from the ranges in app_cidrs through the customer's own networking)"
}

output "door_ca_pem" {
  value       = local.ca_pem
  description = "The certificate authority apps trust for the door (LLM_CA_PEM); empty with your own certificate"
}

output "cluster" { value = aws_ecs_cluster.this.name }
output "runner_task" { value = aws_ecs_task_definition.runner.family }
output "migrate_task" { value = aws_ecs_task_definition.migrate.family }
output "door_service" { value = aws_ecs_service.door.name }
output "admin_service" { value = aws_ecs_service.admin.name }
output "subnets" { value = [for s in aws_subnet.private : s.id] }
output "runner_security_group" { value = aws_security_group.this["runner"].id }

output "teams" {
  value       = { for t, m in module.team : t => { app_role = m.app_role, key_secret = m.key_secret } }
  description = "Each team's app role and the secret it reads its key from (the current value only)"
}

output "evidence_bucket" { value = try(aws_s3_bucket.records["evidence"].bucket, null) }
output "audit_bucket" { value = try(aws_s3_bucket.records["audit"].bucket, null) }

output "images" {
  value       = var.images
  description = "The images this platform runs (deploy.sh reuses them for a platform-only apply or a destroy)"
}
