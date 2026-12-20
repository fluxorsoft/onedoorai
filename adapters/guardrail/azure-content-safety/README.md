# azure-content-safety (guardrail)

Azure AI Content Safety, with Azure AI Language for personal data: the Azure edition's cloud guardrail, off by default
(the open guards, `rules` and `presidio`, stay the default). The door asks it through its guardrail bridge, so the
bridge's rules hold: streamed answers are held until checked, and an error, a timeout or an incomplete check refuses.

- Code: `onedoorai.adapters.guardrail.azure_content_safety:AzureContentSafety`, registered as `azure-content-safety`.
- Checks: Prompt Shields (requests only; the caller's words, never the team's own system prompt), text moderation (Hate,
  SelfHarm, Sexual, Violence at a severity), optional blocklists, and PII detection by category.
- Rules per team from the catalogue's `safety` rule sets (`injection`, `harmful`, `sensitive_data`: the same levels as
  on Google Cloud and AWS), passed by the platform as `AZURE_CONTENT_SAFETY_RULES`. The eval team's judge key has its own
  rule without Prompt Shields (Inspect's grading text is the gate's own words).
- A refusal names the checks that acted (`prompt_attack`, `content.violence`, `pii.creditcardnumber`), never the words.
- Standard library only, with a token from the door's managed identity (Cognitive Services User on the resource).
- Conformance tests: `tests/test_azure_adapters.py`, on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
