# bedrock-guardrails (guardrail)

Amazon Bedrock Guardrails, the AWS edition's cloud guardrail: **off by default** (the open guards, `rules` and
`presidio`, are the default). Asked through the door's guardrail bridge (`DOOR_GUARDRAILS=bedrock-guardrails`, alone or
with the open guards), so the bridge's rules hold: everything the door reads is checked, streamed answers are held until
checked, and a raise, a timeout or an incomplete check refuses the call (503 `guardrail_unavailable` when it could not be
asked).

- Code: `onedoorai.adapters.guardrail.bedrock_guardrails:BedrockGuardrails`, registered as `bedrock-guardrails` in the
  `onedoorai.guardrail` entry-point group.
- One `ApplyGuardrail` call per text (source `INPUT` for what a caller sends, `OUTPUT` for an answer), signed with the
  door's task role, through the `bedrock-runtime` VPC endpoint.
- `GUARDRAIL_INTERVENED` refuses, whether the guardrail would block or mask: the door never passes on a text it changed.
  The refusal names the policies that acted (`content.prompt_attack`, `pii.email`, `topic.<name>`, ...), never the words.
- Settings: `BEDROCK_GUARDRAIL_ID` and `BEDROCK_GUARDRAIL_VERSION` (a published version, never `DRAFT`), or
  `BEDROCK_GUARDRAILS` per team (`{"support": "<id>:<version>"}`); `BEDROCK_GUARDRAIL_MAX_CHARACTERS` (default 100,000).
- Conformance tests: `tests/test_aws_adapters.py`, against a pretend Bedrock.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
