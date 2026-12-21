# azure-blob (evidence store)

Azure Blob Storage, the evidence store of the Azure edition. Write-once: every blob is sent with `If-None-Match: *`, so
the service itself refuses a name already stored, and the container's locked time-based immutability policy keeps every
blob from being changed or deleted before its retention ends, by anyone.

- Code: `onedoorai.adapters.evidence_store.azure_blob:AzureBlob`, registered as `azure-blob`.
- Settings: `EVIDENCE_ACCOUNT` (the storage account's name or blob URL), `EVIDENCE_CONTAINER` (default `evidence`).
- Layout: `https://<account>.blob.core.windows.net/<container>/evidence/<alias>/<run id>/<file>`.
- Standard library only, with a token from the runner's managed identity (Storage Blob Data Contributor on the
  container); the dashboard reads with Storage Blob Data Reader.
- `python -c "from onedoorai.adapters.evidence_store.azure_blob import AzureBlob; print(AzureBlob().write_once_check())"`
  proves the container refuses a second write.
- Conformance tests: `tests/test_azure_adapters.py`, on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
