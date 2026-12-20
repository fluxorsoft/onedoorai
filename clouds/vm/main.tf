# The open edition on one VM: the settings (core/settings, the same rules as the Google Cloud edition) written as files,
# nothing else. No cloud provider, no remote state: run it where the settings are, then copy or mount the folder:
#
#   terraform -chdir=clouds/vm init && terraform -chdir=clouds/vm apply -var settings_dir=$PWD/settings/current
#
#   <out_dir>/door/config.yaml      the door's LiteLLM config (models, the open guardrail), mounted read-only by
#                                   open/compose.yaml
#   <out_dir>/runner/teams.json     the teams, budgets and limits:  onedoorai keys --teams ...
#   <out_dir>/runner/wanted.json    the keys:                       onedoorai keys --wanted ...
#   <out_dir>/door/capture.json     the teams that keep their words (the door's CAPTURE_TEAMS_FILE)
#   <out_dir>/words/words.json      their capture.days and readers: onedoorai words keep, open/words-access.sh
terraform {
  required_version = ">= 1.11"
  required_providers {
    local = { source = "hashicorp/local", version = "~> 2.5" }
  }
}

variable "settings_dir" {
  type        = string
  default     = "../../settings/open-example"
  description = "Folder with catalogue.yaml and teams/*.yaml (cloud: vm)"
}

variable "out_dir" {
  type        = string
  default     = "../../open/generated"
  description = "Where the files are written (open/compose.yaml reads ./generated)"
}

module "files" {
  source       = "./files"
  settings_dir = var.settings_dir
}

resource "local_file" "door_config" {
  filename        = "${var.out_dir}/door/config.yaml"
  content         = module.files.litellm_config
  file_permission = "0644"
}

resource "local_file" "agent_issuers" {
  filename        = "${var.out_dir}/door/agent-issuers.json"
  content         = module.files.agent_issuers
  file_permission = "0644"
}

resource "local_file" "keydesk_issuers" {
  filename        = "${var.out_dir}/keydesk/issuers.json"
  content         = module.files.keydesk_issuers
  file_permission = "0644"
}

resource "local_file" "keydesk_members" {
  filename        = "${var.out_dir}/keydesk/members.json"
  content         = module.files.keydesk_members
  file_permission = "0644"
}

resource "local_file" "capture_teams" {
  filename        = "${var.out_dir}/door/capture.json"
  content         = module.files.capture_teams
  file_permission = "0644"
}

resource "local_file" "words" {
  filename        = "${var.out_dir}/words/words.json"
  content         = module.files.words
  file_permission = "0644"
}

resource "local_file" "teams" {
  filename        = "${var.out_dir}/runner/teams.json"
  content         = module.files.teams
  file_permission = "0644"
}

resource "local_file" "wanted" {
  filename        = "${var.out_dir}/runner/wanted.json"
  content         = module.files.wanted
  file_permission = "0644"
}

output "files" {
  value = [local_file.door_config.filename, local_file.teams.filename, local_file.wanted.filename]
}
