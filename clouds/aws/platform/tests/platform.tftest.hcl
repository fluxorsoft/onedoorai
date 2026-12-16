# The AWS edition's platform, planned offline with mock AWS providers: what each switch adds, what is refused, and the
# guarantees (no internet route, the door's role fenced to the catalogue's Bedrock models, the keys' read rule).
mock_provider "aws" {
  mock_data "aws_caller_identity" {
    defaults = { account_id = "123456789012" }
  }
  mock_data "aws_partition" {
    defaults = { partition = "aws" }
  }
  mock_data "aws_iam_policy_document" {
    defaults = { json = "{}" }
  }
  mock_resource "aws_ecs_task_definition" {
    defaults = { arn = "arn:aws:ecs:eu-north-1:123456789012:task-definition/onedoorai-runner:1", revision = 1 }
  }
  # ARN-shaped values where AWS's own checks read an ARN
  mock_resource "aws_iam_role" {
    defaults = { arn = "arn:aws:iam::123456789012:role/onedoorai-mock" }
  }
  mock_resource "aws_iam_policy" {
    defaults = { arn = "arn:aws:iam::123456789012:policy/onedoorai-mock" }
  }
  mock_resource "aws_sns_topic" {
    defaults = { arn = "arn:aws:sns:eu-north-1:123456789012:onedoorai-alarms" }
  }
  mock_resource "aws_lb" {
    defaults = { arn = "arn:aws:elasticloadbalancing:eu-north-1:123456789012:loadbalancer/app/onedoorai/1", arn_suffix = "app/onedoorai/1" }
  }
  mock_resource "aws_lb_target_group" {
    defaults = { arn = "arn:aws:elasticloadbalancing:eu-north-1:123456789012:targetgroup/onedoorai-door/1", arn_suffix = "targetgroup/onedoorai-door/1" }
  }
  mock_resource "aws_service_discovery_service" {
    defaults = { arn = "arn:aws:servicediscovery:eu-north-1:123456789012:service/srv-mock" }
  }
  mock_resource "aws_ecs_cluster" {
    defaults = { arn = "arn:aws:ecs:eu-north-1:123456789012:cluster/onedoorai" }
  }
  mock_resource "aws_acm_certificate" {
    defaults = { arn = "arn:aws:acm:eu-north-1:123456789012:certificate/mock" }
  }
}

variables {
  settings_dir = "../../../core/settings/testdata/aws"
  state_bucket = "onedoorai-state-123456789012"
  images = {
    door   = "123456789012.dkr.ecr.eu-north-1.amazonaws.com/onedoorai/door@sha256:1111111111111111111111111111111111111111111111111111111111111111"
    runner = "123456789012.dkr.ecr.eu-north-1.amazonaws.com/onedoorai/runner@sha256:2222222222222222222222222222222222222222222222222222222222222222"
  }
  deletion_protection = false
  certificate_wait    = "0s"
}

run "the_defaults" {
  command = apply
  assert {
    condition     = aws_lb.this.internal && aws_lb_listener.https.protocol == "HTTPS" && aws_lb_listener.https.port == 443
    error_message = "the door is internal and HTTPS only"
  }
  assert {
    condition     = tls_private_key.door[0].ecdsa_curve == "P256" && tls_private_key.ca[0].ecdsa_curve == "P256"
    error_message = "ACM imports ECDSA keys on P-256 or P-384 only"
  }
  assert {
    condition     = length(aws_subnet.private) == 2 && alltrue([for e in aws_vpc_endpoint.interface : e.private_dns_enabled])
    error_message = "two private subnets; endpoints with private DNS"
  }
  assert {
    condition = (strcontains(aws_ecs_task_definition.door.container_definitions, "\"GATEWAY_CLOUD\",\"value\":\"aws\"") &&
      strcontains(aws_ecs_task_definition.door.container_definitions, "rules,presidio") &&
      strcontains(aws_ecs_task_definition.door.container_definitions, "config-aws.yaml") &&
    !strcontains(aws_ecs_task_definition.door.container_definitions, "BEDROCK_GUARDRAIL_ID"))
    error_message = aws_ecs_task_definition.door.container_definitions
  }
  assert {
    condition = (strcontains(aws_ecs_task_definition.runner.container_definitions, "\"STATE_BACKEND\",\"value\":\"s3\"") &&
      strcontains(aws_ecs_task_definition.runner.container_definitions, "\"ADMIN_IDENTITY\",\"value\":\"none\"") &&
    strcontains(aws_ecs_task_definition.runner.container_definitions, "\"TF_VAR_cloud\",\"value\":\"aws\""))
    error_message = aws_ecs_task_definition.runner.container_definitions
  }
  assert {
    condition     = length(aws_scheduler_schedule.runner) == 3 && length(aws_s3_bucket.records) == 1 && contains(keys(aws_s3_bucket.records), "audit")
    error_message = "drift, budgets and audit on; the audit bucket only (no eval gate)"
  }
  assert {
    condition     = aws_s3_bucket_object_lock_configuration.records["audit"].rule[0].default_retention[0].mode == "GOVERNANCE"
    error_message = "the admin record is write-once"
  }
  assert {
    condition     = jsonencode(keys(module.team)) == jsonencode(["support"]) && jsonencode(module.team["support"].secrets) == jsonencode(["llm-gateway-key"])
    error_message = "one AWS team, its key secret"
  }
  assert {
    condition     = length(aws_iam_role.deploy) == 0 && !aws_db_instance.this.publicly_accessible && aws_db_instance.this.storage_encrypted
    error_message = "no deploy role unless asked; the database is private and encrypted"
  }
}

run "the_doors_role_is_fenced_to_the_catalogues_bedrock_models" {
  command = plan
  assert {
    condition = (contains(data.aws_iam_policy_document.door.statement[0].resources, "arn:aws:bedrock:eu-north-1::foundation-model/amazon.nova-micro-v1:0") &&
      contains(data.aws_iam_policy_document.door.statement[0].resources, "arn:aws:bedrock:eu-west-1:123456789012:inference-profile/eu.amazon.nova-lite-v1:0") &&
    !anytrue([for r in data.aws_iam_policy_document.door.statement[0].resources : strcontains(r, "*")]))
    error_message = jsonencode(data.aws_iam_policy_document.door.statement[0].resources)
  }
  assert {
    condition     = length(data.aws_iam_policy_document.door.statement) == 1
    error_message = "no guardrail permission while bedrock-guardrails is off"
  }
}

run "bedrock_guardrails_when_chosen" {
  command = apply
  variables {
    guardrails        = "rules,bedrock-guardrails"
    bedrock_guardrail = { id = "gr123", version = "2" }
  }
  assert {
    condition = (strcontains(aws_ecs_task_definition.door.container_definitions, "\"BEDROCK_GUARDRAIL_ID\",\"value\":\"gr123\"") &&
    length(data.aws_iam_policy_document.door.statement) == 2)
    error_message = "the guardrail's id on the door and its permission on the door's role"
  }
}

run "the_eval_gate_adds_its_evidence_bucket" {
  command = apply
  variables {
    eval_gate = true
  }
  assert {
    condition = (length(aws_s3_bucket.records) == 2 &&
    strcontains(aws_ecs_task_definition.runner.container_definitions, "\"EVIDENCE_BUCKET\",\"value\":\"onedoorai-evidence-123456789012\""))
    error_message = aws_ecs_task_definition.runner.container_definitions
  }
}

run "every_switch_off_adds_nothing" {
  command = plan
  variables {
    drift_check   = false
    budget_alerts = false
    audit_record  = false
  }
  assert {
    condition     = length(aws_scheduler_schedule.runner) == 0 && length(aws_iam_role.scheduler) == 0 && length(aws_s3_bucket.records) == 0
    error_message = "no schedules, no scheduler role, no buckets"
  }
}

run "a_deploy_role_from_the_gateway_environment_only" {
  command = plan
  variables {
    github_repository = "example/onedoorai-settings"
  }
  assert {
    condition     = length(aws_iam_role.deploy) == 1 && aws_iam_role.deploy[0].name == "onedoorai-deploy"
    error_message = "the deploy role"
  }
  assert {
    condition     = contains(flatten([for c in tolist(tolist(data.aws_iam_policy_document.deploy_trust[0].statement)[0].condition) : c.values]), "repo:example/onedoorai-settings:environment:gateway")
    error_message = "the name form of the subject"
  }
  assert {
    condition = (length(aws_iam_role_policy_attachment.deploy_power_user) == 1 &&
      contains([for st in data.aws_iam_policy_document.deploy.statement : st.sid if st.effect == "Deny"], "NeverChangeItself") &&
    contains([for st in data.aws_iam_policy_document.deploy.statement : st.sid if st.effect == "Deny"], "OnlyThisRegion"))
    error_message = "the deploy role applies the platform, never changes itself, and stays in its region"
  }
}

run "a_repository_with_immutable_subjects_names_its_prefix" {
  command = plan
  variables {
    github_repository     = "example/onedoorai-settings"
    github_subject_prefix = "repo:example@123/onedoorai-settings@456"
  }
  assert {
    condition     = contains(flatten([for c in tolist(tolist(data.aws_iam_policy_document.deploy_trust[0].statement)[0].condition) : c.values]), "repo:example@123/onedoorai-settings@456:environment:gateway")
    error_message = "the immutable subject only"
  }
}

run "a_draft_guardrail_is_refused" {
  command = plan
  variables {
    guardrails        = "bedrock-guardrails"
    bedrock_guardrail = { id = "gr123", version = "DRAFT" }
  }
  expect_failures = [var.bedrock_guardrail]
}

run "images_not_pinned_by_digest_are_refused" {
  command = plan
  variables {
    images = { door = "onedoorai/door:latest", runner = "onedoorai/runner:latest" }
  }
  expect_failures = [var.images]
}

# The import of a records bucket left by a destroy (existing_records) is not tested here: terraform test 1.16.5 panics
# on an import block under a mock provider. It was proven with a real plan in a live test (README, Tear down).

run "existing_records_names_the_records_buckets_only" {
  command = plan
  variables {
    existing_records = ["state"]
  }
  expect_failures = [var.existing_records]
}
