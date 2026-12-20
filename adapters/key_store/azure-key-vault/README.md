# azure-key-vault (key store)

Azure Key Vault, the key store of the Azure edition. Each team's key is a secret named
`<prefix>--<place>--<secret>`; each new value is a new version, and a deleted key's versions are disabled (never read
again, kept for the audit).

- Code: `onedoorai.adapters.key_store.azure_key_vault:AzureKeyVault`, registered as `azure-key-vault`.
- Settings: `KEY_STORE_VAULT` (the vault's name or URL), `KEY_STORE_PREFIX` (default `onedoorai`).
- Names Key Vault cannot hold (anything but letters, digits and dashes) are made plain with a short hash, so two names
  never meet; the Azure team module names secrets the same way.
- RBAC vault: the door and the key desk have Key Vault Secrets Officer on it, apps Key Vault Secrets User on their own
  team's secret only. Key Vault has no customer-managed key for secrets (its own HSM-backed keys protect them); the
  platform's own keys cover storage and the database.
- Standard library only, with a token from the managed identity.
- Conformance tests: `tests/test_azure_adapters.py`, on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
