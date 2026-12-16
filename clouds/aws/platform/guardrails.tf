# Amazon Bedrock Guardrails, made here as the Google Cloud edition makes its Model Armor templates: a default guardrail
# (when the door's guardrails name bedrock-guardrails and no bedrock_guardrail of your own is given), and one per safety
# rule set in the catalogue that a team uses (the team's `safety:`). Each is published as version 1; the door never uses
# DRAFT. A rule set's levels (Model Armor's confidence) map to Bedrock's filter strength: LOW_AND_ABOVE (the strictest)
# is HIGH, MEDIUM_AND_ABOVE is MEDIUM, HIGH (only the surest) is LOW. sensitive_data blocks financial and government
# numbers and credentials, in questions and answers.
locals {
  own_guardrails = local.guardrail_on ? merge(
    var.bedrock_guardrail == null ? { (var.name) = { injection = "MEDIUM_AND_ABOVE", harmful = "MEDIUM_AND_ABOVE", sensitive_data = true } } : {},
    { for n, r in module.settings.safety : "${var.name}-${n}" => r },
  ) : {}
  # the guardrail the door uses by default, and per team
  default_guardrail = var.bedrock_guardrail != null ? var.bedrock_guardrail : (
    local.guardrail_on ? { id = module.guardrails.guardrails[var.name].id, version = module.guardrails.guardrails[var.name].version } : null
  )
  team_guardrails = { for t, n in module.settings.team_safety : t => "${module.guardrails.guardrails["${var.name}-${n}"].id}:${module.guardrails.guardrails["${var.name}-${n}"].version}" if local.guardrail_on }
}


module "guardrails" {
  source     = "../guardrails"
  guardrails = local.own_guardrails
}

moved {
  from = aws_bedrock_guardrail.this
  to   = module.guardrails.aws_bedrock_guardrail.this
}

moved {
  from = aws_bedrock_guardrail_version.this
  to   = module.guardrails.aws_bedrock_guardrail_version.this
}
