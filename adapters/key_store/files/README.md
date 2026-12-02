# files (key store)

A folder on the machine that runs the key step and the gate: one folder per place, one folder per secret, one file per
version (`<root>/<project>/<secret>/<version>`). For the open edition, where there is no Secret Manager. Folders are
made with mode 0700 and files with 0600; a value is never changed in place (each write is a new version, created
exclusively), and a deleted key's versions are removed.

- Code: `onedoorai.adapters.key_store.files:Files`, registered as `files` in the `onedoorai.key_store` entry-point group.
  Settings: `root`, else `KEY_STORE_DIR`. The key step takes `--key-store files` (or `KEY_STORE=files`), the gate
  `--keys files`.
- The folder is only as safe as the machine: keep it on an encrypted disk, readable by the runner's user only, and back
  it up ([KEY-STORE](../../../docs/KEY-STORE.md)).
- Conformance tests: `tests/test_key_store.py`, on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
