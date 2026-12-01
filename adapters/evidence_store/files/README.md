# files (evidence store)

A local or mounted folder, write-once: each file is written under a temporary name and linked to its own name, which
is refused when the name exists, so stored evidence is never replaced; stored files are made read-only. Addresses are
`file://` URIs; `get` refuses an address outside the store's folder.

- Code: `onedoorai.adapters.evidence_store.files:Files`, registered as `files` in the `onedoorai.evidence_store`
  entry-point group. Settings: `root` (or the gate's `--bucket`), else `EVIDENCE_DIR`.
- Write-once is the adapter's promise, not the disk's: give the gate's identity create rights and the dashboard read
  rights only, and back the folder up.
- Conformance tests: `tests/test_adapters.py`, on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
