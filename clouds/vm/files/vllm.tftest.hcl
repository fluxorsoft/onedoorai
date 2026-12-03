# 1.1.6 (D7, D8): vLLM rows on the VM, as the vllm adapter makes them (tests/test_providers.py compares the adapter with
# the same file): hosted_vllm/<served name> at <endpoint>/v1, the key by reference, the licence and the location in
# model_info, and the price: derived (cost_basis with the estimate's inputs), configured, or 0 with "no price set".
run "vllm_rows" {
  command = plan
  variables {
    settings_dir = "./tests/testdata/vllm"
  }
  assert {
    condition     = length(output.problems) == 0
    error_message = join("; ", output.problems)
  }
  assert {
    condition     = output.rows == jsondecode(file("${path.module}/tests/rows-vllm.json"))
    error_message = jsonencode(output.rows)
  }
}
