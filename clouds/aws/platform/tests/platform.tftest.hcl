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
  mock_resource "aws_bedrock_guardrail" {
    defaults = { guardrail_arn = "arn:aws:bedrock:eu-north-1:123456789012:guardrail/gr0mock", guardrail_id = "gr0mock" }
  }
  mock_resource "aws_bedrock_guardrail_version" {
    defaults = { version = "1" }
  }
  mock_resource "aws_lb_listener" {
    defaults = { arn = "arn:aws:elasticloadbalancing:eu-north-1:123456789012:listener/app/onedoorai/1/2" }
  }
  mock_resource "aws_secretsmanager_secret" {
    defaults = { arn = "arn:aws:secretsmanager:eu-north-1:123456789012:secret:onedoorai/platform/mock" }
  }
  mock_resource "aws_acm_certificate" {
    defaults = { arn = "arn:aws:acm:eu-north-1:123456789012:certificate/mock" }
  }
}

mock_provider "aws" {
  alias = "second"
  mock_data "aws_kms_alias" {
    defaults = { target_key_arn = "arn:aws:kms:eu-west-1:123456789012:key/00000000-0000-0000-0000-000000000000" }
  }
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
  mock_resource "aws_bedrock_guardrail" {
    defaults = { guardrail_arn = "arn:aws:bedrock:eu-north-1:123456789012:guardrail/gr0mock", guardrail_id = "gr0mock" }
  }
  mock_resource "aws_bedrock_guardrail_version" {
    defaults = { version = "1" }
  }
  mock_resource "aws_lb_listener" {
    defaults = { arn = "arn:aws:elasticloadbalancing:eu-north-1:123456789012:listener/app/onedoorai/1/2" }
  }
  mock_resource "aws_secretsmanager_secret" {
    defaults = { arn = "arn:aws:secretsmanager:eu-west-1:123456789012:secret:onedoorai/platform/redis-password-2-mock" }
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
    condition = (
      length(aws_cloudwatch_metric_alarm.healthy_primary) == 1 && aws_cloudwatch_metric_alarm.healthy_primary[0].treat_missing_data == "breaching"
      && length(aws_route53_health_check.door) == 0
    )
    error_message = "every platform alarms when no door copy is left (no copies = no HealthyHostCount data = down)"
  }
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

run "without_environments_the_role_accepts_the_main_branch_only" {
  command = plan
  variables {
    github_repository  = "example/onedoorai-settings"
    github_environment = ""
  }
  assert {
    condition     = flatten([for c in tolist(tolist(data.aws_iam_policy_document.deploy_trust[0].statement)[0].condition) : c.values if c.variable == "token.actions.githubusercontent.com:sub"]) == ["repo:example/onedoorai-settings:ref:refs/heads/main"]
    error_message = "the main branch only, no environment"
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

run "the_dashboard_is_off_and_nothing_reaches_the_internet" {
  command = plan
  assert {
    condition     = length(aws_internet_gateway.this) == 0 && length(aws_nat_gateway.this) == 0 && length(aws_ecs_service.dashboard) == 0 && length(aws_ecs_service.signin) == 0
    error_message = "without the dashboard there is no internet gateway, no NAT and no dashboard"
  }
}

run "the_dashboard_behind_its_sign_in_proxy" {
  command = apply
  variables {
    eval_gate = true
    dashboard = { oidc_issuer = "https://id.example.com", client_id = "dashboard", email_domains = ["example.com"], email_claim = "preferred_username", allowed_group = "ops" }
    images = {
      door      = "123456789012.dkr.ecr.eu-north-1.amazonaws.com/onedoorai/door@sha256:1111111111111111111111111111111111111111111111111111111111111111"
      runner    = "123456789012.dkr.ecr.eu-north-1.amazonaws.com/onedoorai/runner@sha256:2222222222222222222222222222222222222222222222222222222222222222"
      dashboard = "123456789012.dkr.ecr.eu-north-1.amazonaws.com/onedoorai/dashboard@sha256:3333333333333333333333333333333333333333333333333333333333333333"
      signin    = "123456789012.dkr.ecr.eu-north-1.amazonaws.com/onedoorai/signin@sha256:4444444444444444444444444444444444444444444444444444444444444444"
    }
  }
  assert {
    condition     = length(setintersection(toset([for e in jsondecode(aws_ecs_task_definition.signin[0].container_definitions)[0].environment : "${e.name}=${e.value}"]), toset(["OAUTH2_PROXY_OIDC_EMAIL_CLAIM=preferred_username", "OAUTH2_PROXY_ALLOWED_GROUPS=ops", "OAUTH2_PROXY_OIDC_GROUPS_CLAIM=groups"]))) == 3
    error_message = "the sign-in proxy checks the chosen claim and lets the allowed group in only"
  }
  # the door's subnets keep no route out; only the sign-in proxy's subnets go through the NAT gateway
  assert {
    condition     = length(aws_route_table.private.route) == 0 && length(aws_nat_gateway.this) == 1
    error_message = "the private route table has no route; one NAT gateway"
  }
  assert {
    condition     = toset([for r in aws_route_table.egress[0].route : r.cidr_block]) == toset(["0.0.0.0/0"]) && aws_ecs_service.signin[0].network_configuration[0].subnets == toset([for s in aws_subnet.egress : s.id])
    error_message = "the sign-in proxy runs in the egress subnets, the only ones with a way out"
  }
  assert {
    condition     = aws_ecs_service.dashboard[0].network_configuration[0].subnets == toset([for s in aws_subnet.private : s.id]) && aws_ecs_service.dashboard[0].network_configuration[0].assign_public_ip == false
    error_message = "the dashboard runs in the private subnets, with the door"
  }
  # the dashboard answers the sign-in proxy only: no rule from the load balancer
  assert {
    condition     = !contains(keys(aws_vpc_security_group_ingress_rule.between), "dashboard-from-alb") && aws_vpc_security_group_ingress_rule.dashboard_from_signin[0].referenced_security_group_id == aws_security_group.signin[0].id
    error_message = "the dashboard is reached through the sign-in proxy only"
  }
  assert {
    condition     = contains([for e in jsondecode(aws_ecs_task_definition.dashboard[0].container_definitions)[0].environment : "${e.name}=${e.value}"], "DASHBOARD_AUTH=proxy") && contains([for e in jsondecode(aws_ecs_task_definition.dashboard[0].container_definitions)[0].environment : "${e.name}=${e.value}"], "DASHBOARD_PROXY_FROM=10.80.32.0/20,10.80.48.0/20")
    error_message = "the dashboard trusts the proxy's sign-in only"
  }
  assert {
    condition     = [for x in jsondecode(aws_ecs_task_definition.dashboard[0].container_definitions)[0].secrets : x.name] == ["COST_SINK_DSN"] && aws_ecs_task_definition.dashboard[0].task_role_arn == aws_iam_role.dashboard[0].arn
    error_message = "the dashboard reads usage with the read-only database user"
  }
  assert {
    condition     = flatten([for c in aws_lb_listener_rule.dashboard[0].condition : [for h in c.host_header : h.values]]) == ["dashboard.onedoorai.internal"] && aws_route53_record.dashboard[0].name == "dashboard.onedoorai.internal"
    error_message = "dashboard.<domain> goes to the sign-in proxy"
  }
  assert {
    condition     = output.dashboard_url == "https://dashboard.onedoorai.internal"
    error_message = "the dashboard's address"
  }
}

run "the_dashboard_needs_an_e_mail_domain" {
  command = plan
  variables {
    dashboard = { oidc_issuer = "https://id.example.com", client_id = "dashboard", email_domains = [] }
  }
  expect_failures = [var.dashboard]
}

run "the_dashboard_needs_its_images" {
  command = plan
  variables {
    dashboard = { oidc_issuer = "https://id.example.com", client_id = "dashboard", email_domains = ["example.com"] }
  }
  expect_failures = [aws_ecs_task_definition.dashboard]
}

run "litellm_switches_reach_the_door" {
  command = apply
  variables {
    spend_log_days   = 30
    db_pool_per_task = 10
  }
  assert {
    condition     = jsondecode([for e in jsondecode(aws_ecs_task_definition.door.container_definitions)[0].environment : e.value if e.name == "GATEWAY_SETTINGS"][0]).general_settings == { maximum_spend_logs_retention_period = "30d", database_connection_pool_limit = 10 }
    error_message = "spend_log_days and db_pool_per_task reach LiteLLM's general_settings"
  }
}

run "no_switches_no_gateway_settings" {
  command = apply
  assert {
    condition     = length([for e in jsondecode(aws_ecs_task_definition.door.container_definitions)[0].environment : e if e.name == "GATEWAY_SETTINGS"]) == 0
    error_message = "unset switches change nothing"
  }
}

run "the_price_check_runs_weekly_in_the_egress_subnets" {
  command = apply
  variables {
    price_check       = true
    price_check_above = 5
  }
  assert {
    condition     = [for e in jsondecode(aws_ecs_task_definition.runner.container_definitions)[0].environment : e.value if e.name == "PRICE_CHECK_ABOVE"] == ["5"]
    error_message = "the runner is told the alarm's level"
  }
  assert {
    condition     = aws_scheduler_schedule.runner["pricecheck"].schedule_expression == "cron(0 7 ? * MON *)" && length(aws_nat_gateway.this) == 1 && length(aws_ecs_service.dashboard) == 0
    error_message = "Mondays, with the NAT gateway and without the dashboard"
  }
  assert {
    condition     = aws_scheduler_schedule.runner["pricecheck"].target[0].ecs_parameters[0].network_configuration[0].subnets == toset([for s in aws_subnet.egress : s.id]) && aws_scheduler_schedule.runner["drift"].target[0].ecs_parameters[0].network_configuration[0].subnets == toset([for s in aws_subnet.private : s.id])
    error_message = "only the price check runs in the egress subnets; the drift check stays private"
  }
  assert {
    condition     = length(aws_route_table.private.route) == 0 && length(aws_cloudwatch_metric_alarm.price_drift) == 1
    error_message = "the private route table keeps no route; a drift alarm"
  }
}

run "the_platform_makes_its_bedrock_guardrails_as_google_cloud_makes_model_armor_templates" {
  command = apply
  variables {
    settings_dir = "../../../core/settings/testdata/aws-safety"
    guardrails   = "rules,bedrock-guardrails"
  }
  assert {
    condition     = toset(keys(module.guardrails.guardrails)) == toset(["onedoorai", "onedoorai-strict"])
    error_message = "a default guardrail and one per rule set a team uses"
  }
  assert {
    condition     = one([for f in module.guardrails.filters["onedoorai-strict"] : f.input_strength if f.type == "PROMPT_ATTACK"]) == "HIGH" && one([for f in module.guardrails.filters["onedoorai"] : f.input_strength if f.type == "VIOLENCE"]) == "MEDIUM"
    error_message = "LOW_AND_ABOVE is Bedrock's HIGH; the default is MEDIUM"
  }
  assert {
    condition     = contains(keys(jsondecode([for e in jsondecode(aws_ecs_task_definition.door.container_definitions)[0].environment : e.value if e.name == "BEDROCK_GUARDRAILS"][0])), "support")
    error_message = "the support team's guardrail reaches the door"
  }
}

run "the_judge_key_gets_a_guardrail_without_the_prompt_attack_filter" {
  command = apply
  variables {
    settings_dir = "../../../settings/aws-evals-example"
    guardrails   = "rules,bedrock-guardrails"
    eval_gate    = true
  }
  assert {
    condition     = one([for f in module.guardrails.filters["onedoorai-judge"] : f.input_strength if f.type == "PROMPT_ATTACK"]) == "NONE" && one([for f in module.guardrails.filters["onedoorai-judge"] : f.input_strength if f.type == "VIOLENCE"]) == "MEDIUM"
    error_message = "the judge's guardrail has no prompt-attack filter and keeps the others"
  }
  assert {
    condition     = one([for f in module.guardrails.filters["onedoorai"] : f.input_strength if f.type == "PROMPT_ATTACK"]) == "MEDIUM"
    error_message = "the default guardrail keeps its prompt-attack filter"
  }
  assert {
    condition     = keys(jsondecode([for e in jsondecode(aws_ecs_task_definition.door.container_definitions)[0].environment : e.value if e.name == "BEDROCK_GUARDRAILS"][0])) == ["evals_judge"]
    error_message = "the door asks the judge's guardrail for the judge key only"
  }
}

run "your_own_key_everywhere" {
  command = apply
  variables {
    kms_keys  = { "eu-north-1" = "arn:aws:kms:eu-north-1:123456789012:key/1111aaaa-2222-3333-4444-555566667777" }
    eval_gate = true
  }
  assert {
    condition     = aws_db_instance.this.kms_key_id == var.kms_keys["eu-north-1"] && aws_elasticache_replication_group.this.kms_key_id == var.kms_keys["eu-north-1"]
    error_message = "the database and Redis use the key"
  }
  assert {
    condition     = alltrue([for s in aws_secretsmanager_secret.this : s.kms_key_id == var.kms_keys["eu-north-1"]]) && module.team["support"].kms_key == var.kms_keys["eu-north-1"]
    error_message = "every platform and team secret uses the key"
  }
  assert {
    condition     = alltrue([for g in aws_cloudwatch_log_group.this : g.kms_key_id == var.kms_keys["eu-north-1"]]) && one([for r in aws_s3_bucket_server_side_encryption_configuration.records["evidence"].rule : r.apply_server_side_encryption_by_default[0].sse_algorithm]) == "aws:kms"
    error_message = "the logs and the records use the key"
  }
  assert {
    condition     = toset(keys(aws_iam_role_policy.kms)) == toset(["execution", "door", "runner"])
    error_message = "the roles that need the key, and no others"
  }
}

run "a_key_in_another_region_is_refused" {
  command = plan
  variables {
    kms_keys = { "eu-north-1" = "arn:aws:kms:eu-west-1:123456789012:key/1111aaaa-2222-3333-4444-555566667777" }
  }
  expect_failures = [var.kms_keys]
}

run "the_data_perimeter_on_every_endpoint" {
  command = apply
  variables {
    data_perimeter = true
  }
  assert {
    condition     = length(aws_vpc_endpoint_policy.perimeter) == 7
    error_message = "six interface endpoints and the S3 gateway endpoint"
  }
}

run "no_team_keeps_its_words_and_nothing_is_made_for_it" {
  command = apply
  assert {
    condition     = length(aws_s3_bucket.words) == 0 && length(jsondecode(aws_ecs_task_definition.door.container_definitions)) == 1 && jsondecode(aws_ecs_task_definition.door.container_definitions)[0].logConfiguration.logDriver == "awslogs" && !strcontains(aws_ecs_task_definition.door.container_definitions, "CAPTURE_TEAMS")
    error_message = "no words bucket, no log router, the door logs as before"
  }
}

run "a_team_keeps_its_words_in_its_own_folder_away_from_the_door_logs" {
  command = apply
  variables {
    settings_dir = "../../../core/settings/testdata/aws-capture"
    images = {
      door   = "123456789012.dkr.ecr.eu-north-1.amazonaws.com/onedoorai/door@sha256:1111111111111111111111111111111111111111111111111111111111111111"
      runner = "123456789012.dkr.ecr.eu-north-1.amazonaws.com/onedoorai/runner@sha256:2222222222222222222222222222222222222222222222222222222222222222"
      words  = "123456789012.dkr.ecr.eu-north-1.amazonaws.com/onedoorai/words@sha256:3333333333333333333333333333333333333333333333333333333333333333"
    }
  }
  assert {
    condition     = aws_s3_bucket.words[0].bucket == "onedoorai-words-123456789012" && one([for r in aws_s3_bucket_lifecycle_configuration.words[0].rule : r.expiration[0].days if r.filter[0].prefix == "support/"]) == 30
    error_message = "one bucket, the support folder deleted after its 30 days"
  }
  assert {
    condition = (
      [for c in jsondecode(aws_ecs_task_definition.door.container_definitions) : c.name] == ["log-router", "door"]
      && jsondecode(aws_ecs_task_definition.door.container_definitions)[1].logConfiguration.logDriver == "awsfirelens"
      && jsondecode(aws_ecs_task_definition.door.container_definitions)[0].firelensConfiguration.options["config-file-value"] == "/fluent-bit/etc/words.conf"
    )
    error_message = "the door's lines go through its log router"
  }
  assert {
    condition     = jsondecode([for e in jsondecode(aws_ecs_task_definition.door.container_definitions)[1].environment : e.value if e.name == "CAPTURE_TEAMS"][0]) == ["support"] && strcontains([for e in jsondecode(aws_ecs_task_definition.door.container_definitions)[1].environment : e.value if e.name == "GATEWAY_SETTINGS"][0], "capture.capture")
    error_message = "the door writes the support team's words, and only theirs"
  }
  assert {
    condition = (
      flatten([for st in data.aws_iam_policy_document.words[0].statement : [for p in st.principals : p.identifiers] if st.sid == "ReadSupport"]) == ["arn:aws:iam::123456789012:role/support-leads"]
      && flatten([for st in data.aws_iam_policy_document.words[0].statement : st.resources if st.sid == "ReadSupport"]) == ["arn:aws:s3:::onedoorai-words-123456789012/support/*"]
      && toset(flatten([for st in data.aws_iam_policy_document.words_router[0].statement : st.actions])) == toset(["s3:PutObject", "logs:CreateLogStream", "logs:PutLogEvents", "logs:DescribeLogStreams"])
    )
    error_message = "the named reader reads the team's folder; the door may write words, never read them"
  }
}

run "the_words_need_their_router_image" {
  command = plan
  variables {
    settings_dir = "../../../core/settings/testdata/aws-capture"
  }
  expect_failures = [aws_s3_bucket.words]
}

run "agents_sign_in_by_oidc_against_keys_published_hourly" {
  command = apply
  variables {
    settings_dir  = "../../../core/settings/testdata/aws-agents"
    agent_issuers = ["acme"]
  }
  assert {
    condition = (
      contains([for e in jsondecode(aws_ecs_task_definition.door.container_definitions)[0].environment : e.name], "AGENTS_SECRET")
      && [for e in jsondecode(aws_ecs_task_definition.door.container_definitions)[0].environment : e.value if e.name == "AGENT_JWKS_PREFIX"] == ["jwks/"]
      && jsondecode([for e in jsondecode(aws_ecs_task_definition.door.container_definitions)[0].environment : e.value if e.name == "AGENT_ISSUERS"][0])[0].name == "acme"
      && [for e in jsondecode(aws_ecs_task_definition.runner.container_definitions)[0].environment : e.value if e.name == "AGENTS_SECRET"] == ["agents/map"]
    )
    error_message = "the door reads the agents' map and the published keys; the key step writes the map"
  }
  assert {
    condition     = aws_scheduler_schedule.runner["jwks"].schedule_expression == "cron(5 * * * ? *)" && length(aws_nat_gateway.this) == 1 && length(aws_security_group.outbound) == 1 && length(aws_route_table.private.route) == 0
    error_message = "hourly, from the egress subnets; the door's subnets keep no route out"
  }
  assert {
    condition     = toset(flatten([for st in data.aws_iam_policy_document.door_agents[0].statement : st.resources])) == toset(["arn:aws:secretsmanager:eu-north-1:123456789012:secret:onedoorai/agents/*", "arn:aws:secretsmanager:eu-north-1:123456789012:secret:onedoorai/jwks/*"]) && length(aws_cloudwatch_metric_alarm.jwks_stale) == 1
    error_message = "the door reads the map and the keys only; a stale-keys alarm"
  }
}

run "aws_agents_need_their_issuer" {
  command = plan
  variables {
    settings_dir = "../../../core/settings/testdata/aws-agents"
  }
  expect_failures = [terraform_data.agents_need_an_issuer]
}

run "people_get_their_own_key_at_the_key_desk_and_nothing_else" {
  command = apply
  variables {
    settings_dir = "../../../core/settings/testdata/aws-people"
    eval_gate    = true
  }
  assert {
    condition = (
      toset(flatten([for st in data.aws_iam_policy_document.keydesk[0].statement : st.resources if st.sid == "MembersOwnKeys"])) == toset([
        "arn:aws:secretsmanager:eu-north-1:123456789012:secret:onedoorai/support/llm-key-dev-two-??????",
      "arn:aws:secretsmanager:eu-north-1:123456789012:secret:onedoorai/support/llm-key-ann-lee-??????"])
      && flatten([for st in data.aws_iam_policy_document.keydesk[0].statement : st.resources if st.sid == "AuditObjects"]) == ["arn:aws:s3:::onedoorai-evidence-123456789012/evidence/audit/keydesk-*"]
      && toset(flatten([for st in data.aws_iam_policy_document.keydesk[0].statement : st.actions])) == toset(["secretsmanager:GetSecretValue", "s3:PutObject"])
    )
    error_message = "the desk reads the members' own keys and writes its audit objects, nothing else"
  }
  assert {
    condition = (
      !strcontains(aws_ecs_task_definition.keydesk[0].container_definitions, "MASTER_KEY") && !strcontains(aws_ecs_task_definition.keydesk[0].container_definitions, "DATABASE_URL")
      && [for e in jsondecode(aws_ecs_task_definition.keydesk[0].container_definitions)[0].environment : e.value if e.name == "GATEWAY_ROLE"] == ["keydesk"]
      && one(one(aws_lb_listener_rule.keydesk[0].condition).host_header).values == toset(["keydesk.onedoorai.internal"])
      && length(aws_nat_gateway.this) == 1 && length(aws_route_table.private.route) == 0
    )
    error_message = "no master key or database; keydesk.<domain>; HTTPS out from the egress subnets only"
  }
}

run "the_key_desk_keeps_its_audit_in_the_evidence_bucket" {
  command = plan
  variables {
    settings_dir = "../../../core/settings/testdata/aws-people"
  }
  expect_failures = [aws_ecs_task_definition.keydesk]
}

run "the_developers_door_beside_the_apps_door" {
  command = apply
  variables {
    developer_door = {}
  }
  assert {
    condition = (
      [for e in jsondecode(aws_ecs_task_definition.developer[0].container_definitions)[0].environment : e.value if e.name == "GATEWAY_ROLE"] == ["developer"]
      && [for e in jsondecode(aws_ecs_task_definition.developer[0].container_definitions)[0].environment : e.value if e.name == "GATEWAY_DOOR"] == ["developers"]
      && [for e in jsondecode(aws_ecs_task_definition.door.container_definitions)[0].environment : e.value if e.name == "GATEWAY_ROLE"] == ["gateway"]
      && one(one(aws_lb_listener_rule.developer[0].condition).host_header).values == toset(["dev.onedoorai.internal"])
      && contains(tls_cert_request.door[0].dns_names, "dev.onedoorai.internal")
      && length(aws_nat_gateway.this) == 0
    )
    error_message = "the same door as a developers' door at dev.<domain>; no route out"
  }
}

run "a_second_region_beside_the_first_fails_over_in_dns" {
  command = apply
  variables {
    second_region = { region = "eu-north-1", availability_zones = ["eu-north-1a", "eu-north-1b"] }
  }
  assert {
    condition = (
      aws_route53_record.door.failover_routing_policy[0].type == "PRIMARY" && aws_route53_record.door_second[0].failover_routing_policy[0].type == "SECONDARY"
      && aws_route53_record.door.health_check_id == aws_route53_health_check.door["primary"].id
      && aws_route53_health_check.door["primary"].type == "CLOUDWATCH_METRIC"
      && aws_route53_health_check.door["primary"].insufficient_data_health_status == "Unhealthy"
      && aws_cloudwatch_metric_alarm.healthy_primary[0].metric_name == "HealthyHostCount"
    )
    error_message = "door.<domain>: the first region while it has a healthy copy, else the second"
  }
  assert {
    condition = (
      aws_route53_record.db.records == toset([aws_db_instance.this.address]) && aws_route53_record.db.ttl == 30
      && aws_db_instance.replica[0].replicate_source_db == aws_db_instance.this.arn
      && length(aws_vpc_peering_connection_accepter.second) == 0 && aws_vpc_peering_connection.second[0].auto_accept
    )
    error_message = "the database by name (db.<domain>), its copy beside it, the networks peered in one region"
  }
  assert {
    condition = (
      [for e in jsondecode(aws_ecs_task_definition.second[0].container_definitions)[0].environment : e.value if e.name == "REDIS_HOST"] == [aws_elasticache_replication_group.second[0].primary_endpoint_address]
      && [for x in jsondecode(aws_ecs_task_definition.second[0].container_definitions)[0].secrets : x.valueFrom if x.name == "REDIS_PASSWORD"] == [aws_secretsmanager_secret.redis2[0].arn]
      && [for x in jsondecode(aws_ecs_task_definition.second[0].container_definitions)[0].secrets : x.valueFrom if x.name == "DATABASE_URL"] == [local.secret_arn["database-url"]]
      && jsondecode(aws_ecs_task_definition.second[0].container_definitions)[0].image == var.images.door
    )
    error_message = "the second door: its own Redis, the first region's other secrets and image"
  }
  assert {
    condition     = length(aws_ecr_replication_configuration.second) == 0 && length(aws_acm_certificate.second) == 0 && length(module.team["support"].secrets) == 1
    error_message = "nothing copied to another region when the second stack is in the same region"
  }
  assert {
    condition     = length(aws_route.to_second) == 1 && length(aws_route.to_first) == 1 && contains(keys(aws_vpc_security_group_egress_rule.to_second_db), "door")
    error_message = "routes both ways over the peering; the first region's tasks may reach the copy"
  }
}

run "a_second_region_elsewhere_copies_secrets_images_and_keys_there" {
  command = apply
  variables {
    second_region = { region = "eu-west-1", availability_zones = ["eu-west-1a", "eu-west-1b"] }
  }
  assert {
    condition = (
      length(aws_ecr_replication_configuration.second) == 1 && length(aws_acm_certificate.second) == 1
      && length(aws_vpc_peering_connection_accepter.second) == 1 && aws_vpc_peering_connection.second[0].peer_region == "eu-west-1"
      && length(aws_secretsmanager_secret.this["database-url"].replica) == 1 && length(aws_secretsmanager_secret.this["redis-password"].replica) == 0
      && strcontains(jsondecode(aws_ecs_task_definition.second[0].container_definitions)[0].image, ".dkr.ecr.eu-west-1.amazonaws.com/")
      && alltrue([for x in jsondecode(aws_ecs_task_definition.second[0].container_definitions)[0].secrets : strcontains(x.valueFrom, ":eu-west-1:")])
    )
    error_message = "another region: the door's secrets, images and certificate copied there and read there"
  }
}

run "the_upgrade_lane_needs_a_second_region" {
  command = plan
  variables {
    canary_door = "123456789012.dkr.ecr.eu-north-1.amazonaws.com/onedoorai/door@sha256:3333333333333333333333333333333333333333333333333333333333333333"
  }
  expect_failures = [terraform_data.second_region_fits]
}

run "the_upgrade_lane_new_image_first_to_the_migration_the_admin_and_the_second_door" {
  command = apply
  variables {
    second_region = { region = "eu-north-1", availability_zones = ["eu-north-1a", "eu-north-1b"] }
    canary_door   = "123456789012.dkr.ecr.eu-north-1.amazonaws.com/onedoorai/door@sha256:3333333333333333333333333333333333333333333333333333333333333333"
  }
  assert {
    condition = (
      jsondecode(aws_ecs_task_definition.second[0].container_definitions)[0].image == var.canary_door
      && jsondecode(aws_ecs_task_definition.migrate.container_definitions)[0].image == var.canary_door
      && jsondecode(aws_ecs_task_definition.admin.container_definitions)[0].image == var.canary_door
      && jsondecode(aws_ecs_task_definition.door.container_definitions)[0].image == var.images.door
    )
    error_message = "the first region keeps its door until the checks pass"
  }
}

run "the_two_networks_may_not_overlap" {
  command = plan
  variables {
    second_region = { region = "eu-north-1", availability_zones = ["eu-north-1a", "eu-north-1b"], vpc_cidr = "10.80.128.0/17" }
  }
  expect_failures = [terraform_data.second_region_fits]
}

run "one_region_reaches_the_database_by_its_name_too" {
  command = apply
  assert {
    condition     = aws_route53_record.db.name == "db.${var.domain}" && aws_route53_record.db.records == toset([aws_db_instance.this.address])
    error_message = "db.<domain> is made with one region too, so the secrets keep one address when a second region comes or goes (A46)"
  }
}
