# Amazon Bedrock Guardrails, made here as the Google Cloud edition makes its Model Armor templates: a default guardrail
# (when the door's guardrails name bedrock-guardrails and no bedrock_guardrail of your own is given), and one per safety
# rule set in the catalogue that a team uses (the team's `safety:`). Each is published as version 1; the door never uses
# DRAFT. A rule set's levels (Model Armor's confidence) map to Bedrock's filter strength: LOW_AND_ABOVE (the strictest)
# is HIGH, MEDIUM_AND_ABOVE is MEDIUM, HIGH (only the surest) is LOW. sensitive_data blocks financial and government
# numbers and credentials, in questions and answers.
locals {
  strength = { LOW_AND_ABOVE = "HIGH", MEDIUM_AND_ABOVE = "MEDIUM", HIGH = "LOW" }
  own_guardrails = local.guardrail_on ? merge(
    var.bedrock_guardrail == null ? { (var.name) = { injection = "MEDIUM_AND_ABOVE", harmful = "MEDIUM_AND_ABOVE", sensitive_data = true } } : {},
    { for n, r in module.settings.safety : "${var.name}-${n}" => r },
  ) : {}
  sensitive_types = ["CREDIT_DEBIT_CARD_NUMBER", "CREDIT_DEBIT_CARD_CVV", "CREDIT_DEBIT_CARD_EXPIRY", "PIN",
    "INTERNATIONAL_BANK_ACCOUNT_NUMBER", "SWIFT_CODE", "US_BANK_ACCOUNT_NUMBER", "US_BANK_ROUTING_NUMBER",
    "US_SOCIAL_SECURITY_NUMBER", "US_INDIVIDUAL_TAX_IDENTIFICATION_NUMBER", "UK_NATIONAL_INSURANCE_NUMBER",
  "UK_NATIONAL_HEALTH_SERVICE_NUMBER", "UK_UNIQUE_TAXPAYER_REFERENCE_NUMBER", "PASSWORD", "AWS_ACCESS_KEY", "AWS_SECRET_KEY"]
  # the guardrail the door uses by default, and per team
  default_guardrail = var.bedrock_guardrail != null ? var.bedrock_guardrail : (
    local.guardrail_on ? { id = aws_bedrock_guardrail.this[var.name].guardrail_id, version = aws_bedrock_guardrail_version.this[var.name].version } : null
  )
  team_guardrails = { for t, n in module.settings.team_safety : t => "${aws_bedrock_guardrail.this["${var.name}-${n}"].guardrail_id}:${aws_bedrock_guardrail_version.this["${var.name}-${n}"].version}" if local.guardrail_on }
}

resource "aws_bedrock_guardrail" "this" {
  for_each                  = local.own_guardrails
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
  for_each      = local.own_guardrails
  guardrail_arn = aws_bedrock_guardrail.this[each.key].guardrail_arn
  description   = "published by the platform"
  lifecycle {
    replace_triggered_by = [aws_bedrock_guardrail.this[each.key]]
  }
}
