# Amazon Bedrock Guardrails, made here as the Google Cloud edition makes its Model Armor templates: a default guardrail
# (when the door's guardrails name bedrock-guardrails and no bedrock_guardrail of your own is given), and one per safety
# rule set in the catalogue that a team uses (the team's `safety:`). Each is published as version 1; the door never uses
# DRAFT. A rule set's levels (Model Armor's confidence) map to Bedrock's filter strength: LOW_AND_ABOVE (the strictest)
# is HIGH, MEDIUM_AND_ABOVE is MEDIUM, HIGH (only the surest) is LOW. sensitive_data blocks financial and government
# numbers and credentials, in questions and answers.
locals {
  # the eval team's judge (founder decision, live test 4): Inspect sends its grading instructions as the user's message,
  # which Bedrock's prompt-attack filter refuses. The judge key gets its own guardrail: the eval team's rules (or the
  # default's) with that one filter off; harmful content and sensitive data still apply. Every other key is unchanged.
  eval_team = try(module.settings.evals.team, null)
  judge_key = local.guardrail_on && local.eval_team != null ? try(module.settings.eval_keys[local.eval_team]["judge"].name, null) : null
  judge_rules = merge(
    try(module.settings.safety[module.settings.team_safety[local.eval_team]], { injection = "MEDIUM_AND_ABOVE", harmful = "MEDIUM_AND_ABOVE", sensitive_data = true }),
    { injection = "NONE" },
  )
  own_guardrails = local.guardrail_on ? merge(
    var.bedrock_guardrail == null ? { (var.name) = { injection = "MEDIUM_AND_ABOVE", harmful = "MEDIUM_AND_ABOVE", sensitive_data = true } } : {},
    { for n, r in module.settings.safety : "${var.name}-${n}" => r },
    local.judge_key != null ? { "${var.name}-judge" = local.judge_rules } : {},
  ) : {}
  # the guardrail the door uses by default, and per team
  default_guardrail = var.bedrock_guardrail != null ? var.bedrock_guardrail : (
    local.guardrail_on ? { id = module.guardrails.guardrails[var.name].id, version = module.guardrails.guardrails[var.name].version } : null
  )
  team_guardrails = merge(
    { for t, n in module.settings.team_safety : t => "${module.guardrails.guardrails["${var.name}-${n}"].id}:${module.guardrails.guardrails["${var.name}-${n}"].version}" if local.guardrail_on },
    local.judge_key != null ? { (local.judge_key) = "${module.guardrails.guardrails["${var.name}-judge"].id}:${module.guardrails.guardrails["${var.name}-judge"].version}" } : {},
  )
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
