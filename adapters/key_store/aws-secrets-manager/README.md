# aws-secrets-manager (key store)

AWS Secrets Manager, the key store of the AWS edition: one secret per key, `<prefix>/<place>/<secret>`
(`onedoorai/support/llm-gateway-key`), each new value a new version. Signed with the runner's task role (standard library
only), never a person's credentials.

- Code: `onedoorai.adapters.key_store.aws_secrets_manager:AwsSecretsManager`, registered as `aws-secrets-manager` in the
  `onedoorai.key_store` entry-point group. Settings: `prefix` (`KEY_STORE_PREFIX`, default `onedoorai`), `region`
  (`AWS_REGION`). The key step takes `--key-store aws-secrets-manager` (or `KEY_STORE=aws-secrets-manager`).
- A team's app reads only the current value: the AWS team module lets the app's role call `GetSecretValue` on its own
  secret with the condition `secretsmanager:VersionStage = AWSCURRENT`. A deleted key's versions lose their staging
  labels (and a deleted key that nothing replaced is covered by a retired marker first), so no app can read them.
- Conformance tests: `tests/test_key_store.py` and `tests/test_aws_adapters.py`, against a pretend Secrets Manager.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
