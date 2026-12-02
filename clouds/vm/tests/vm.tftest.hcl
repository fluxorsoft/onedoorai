# clouds/vm writes three files from the settings and nothing else (a pretend local provider: no file is written)
mock_provider "local" {}

run "three_files_from_the_open_example" {
  command = plan
  assert {
    condition = (local_file.door_config.filename == "../../open/generated/door/config.yaml"
      && local_file.teams.filename == "../../open/generated/runner/teams.json"
    && local_file.wanted.filename == "../../open/generated/runner/wanted.json")
    error_message = "the files are not where open/compose.yaml reads them"
  }
  assert {
    condition     = local_file.door_config.content == module.files.litellm_config && local_file.wanted.content == module.files.wanted
    error_message = "the files must hold what the settings say"
  }
  assert {
    condition     = local_file.door_config.file_permission == "0644" && local_file.teams.file_permission == "0644"
    error_message = "the files hold no secret and are read by the containers"
  }
}
