# Amazon Bedrock Guardrails in one region (the platform's own, and with second_region in the second region too): one
# guardrail per entry of `guardrails`, each published as version 1. See ../platform/guardrails.tf for what the entries are.
terraform {
  required_providers {
    aws = { source = "hashicorp/aws" }
  }
}

variable "guardrails" {
  type = map(object({ injection = string, harmful = string, sensitive_data = bool }))
}

locals {
  strength = { LOW_AND_ABOVE = "HIGH", MEDIUM_AND_ABOVE = "MEDIUM", HIGH = "LOW", NONE = "NONE" } # NONE: the judge's prompt-attack filter only
  sensitive_types = ["CREDIT_DEBIT_CARD_NUMBER", "CREDIT_DEBIT_CARD_CVV", "CREDIT_DEBIT_CARD_EXPIRY", "PIN",
    "INTERNATIONAL_BANK_ACCOUNT_NUMBER", "SWIFT_CODE", "US_BANK_ACCOUNT_NUMBER", "US_BANK_ROUTING_NUMBER",
    "US_SOCIAL_SECURITY_NUMBER", "US_INDIVIDUAL_TAX_IDENTIFICATION_NUMBER", "UK_NATIONAL_INSURANCE_NUMBER",
  "UK_NATIONAL_HEALTH_SERVICE_NUMBER", "UK_UNIQUE_TAXPAYER_REFERENCE_NUMBER", "PASSWORD", "AWS_ACCESS_KEY", "AWS_SECRET_KEY"]
}

resource "aws_bedrock_guardrail" "this" {
  for_each                  = var.guardrails
  name                      = each.key
  description               = "OneDoorAI safety rules ${each.key}"
  blocked_input_messaging   = "Refused by the door's safety rules."
  blocked_outputs_messaging = "Refused by the door's safety rules."
  content_policy_config {
    filters_config {
      type            = "PROMPT_ATTACK"
      input_strength  = local.strength[each.value.injection]
      output_strength = "NONE" # Bedrock checks prompt attacks on input only
    }
    dynamic "filters_config" {
      for_each = ["HATE", "INSULTS", "SEXUAL", "VIOLENCE", "MISCONDUCT"]
      content {
        type            = filters_config.value
        input_strength  = local.strength[each.value.harmful]
        output_strength = local.strength[each.value.harmful]
      }
    }
  }
  dynamic "sensitive_information_policy_config" {
    for_each = each.value.sensitive_data ? [1] : []
    content {
      dynamic "pii_entities_config" {
        for_each = local.sensitive_types
        content {
          type   = pii_entities_config.value
          action = "BLOCK"
        }
      }
    }
  }
}

resource "aws_bedrock_guardrail_version" "this" {
  for_each      = var.guardrails
  guardrail_arn = aws_bedrock_guardrail.this[each.key].guardrail_arn
  description   = "published by the platform"
  lifecycle {
    replace_triggered_by = [aws_bedrock_guardrail.this[each.key]]
  }
}

output "guardrails" {
  value       = { for k, g in aws_bedrock_guardrail.this : k => { id = g.guardrail_id, arn = g.guardrail_arn, version = aws_bedrock_guardrail_version.this[k].version } }
  description = "name => id, arn and the published version"
}

output "filters" {
  value       = { for k, g in aws_bedrock_guardrail.this : k => g.content_policy_config[0].filters_config }
  description = "name => the content filters (for the tests)"
}
