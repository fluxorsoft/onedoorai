# Writes the settings module's outputs for the onboarding template's settings as one JSON document. Run at a release to
# refresh testdata/upgrade-<version>.json: scripts/tf.sh clouds/gcp/platform/testdata/fixture init, then apply.
terraform {
  required_version = ">= 1.11"
}

module "settings" {
  source = "../../../../../core/settings"
  dir    = "../../../../../onboarding/settings"
}

output "settings" { value = jsonencode(module.settings) }
