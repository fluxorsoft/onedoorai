# The settings (core/settings) and, for each team on AWS (cloud: aws), its key secrets and its app's role (../team).
module "settings" {
  source = "../../../core/settings"
  dir    = var.settings_dir
}

locals {
  aws_teams = { for t, v in module.settings.teams : t => v if v.cloud == "aws" }
}

module "team" {
  source   = "../team"
  for_each = local.aws_teams

  team                = each.key
  place               = each.value.project
  name                = var.name
  region              = var.region
  account             = local.account
  partition           = local.arn
  members             = each.value.members
  eval_roles          = sort(keys(try(module.settings.eval_keys[each.key], {})))
  app_role            = try(each.value.app_role, null)
  deletion_protection = var.deletion_protection
  kms_key             = local.kms
  replica_region      = local.cross ? local.r2 : null
  replica_kms_key     = local.cross ? local.kms2 : null
}

# a team on another cloud in this settings folder is not served here: the plan says so before anything is made
check "teams_are_on_aws" {
  assert {
    condition     = length(local.aws_teams) == length(module.settings.teams)
    error_message = "teams not on AWS are ignored by this platform: ${join(", ", [for t, v in module.settings.teams : "${t} (cloud: ${v.cloud})" if v.cloud != "aws"])}"
  }
}

# 1.1.9: settings with evals need the eval gate's evidence store (eval_gate): without it the gate has nowhere to write
# (found in the Azure live test, 2026-12-20). A warning, so an apply already running keeps working.
check "evals_need_the_gate" {
  assert {
    condition     = module.settings.evals == null || var.eval_gate
    error_message = "the settings have evals (catalogue evals:) but eval_gate is off: the gate cannot keep its evidence. Set eval_gate = true."
  }
}
