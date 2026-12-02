# s3 (evidence store)

S3-compatible object storage, write-once: every object is sent with `If-None-Match: *`, so the store itself refuses a
second write of a name (412 Precondition Failed) and stored evidence is never replaced, also when two runs race. For the
open edition: SeaweedFS on the VM (the Compose file), Cloudflare R2, or another store that documents conditional writes.
Request signing (AWS Signature Version 4) is the adapter's own, standard library only, tested on AWS's published examples.

- Code: `onedoorai.adapters.evidence_store.s3:S3`, registered as `s3` in the `onedoorai.evidence_store` entry-point
  group. Settings: `bucket` (`EVIDENCE_BUCKET`), `endpoint` (`EVIDENCE_S3_ENDPOINT`), `region` (`EVIDENCE_S3_REGION`,
  default `us-east-1`; R2: `auto`). Credentials from `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`, or the files
  named by `EVIDENCE_S3_ACCESS_KEY_FILE` and `EVIDENCE_S3_SECRET_KEY_FILE`; never in settings.
- Retention on the bucket, never per object: S3 Object Lock default retention (SeaweedFS), or bucket lock rules (R2).
- Check a store once before it holds evidence: `python -m onedoorai.adapters.evidence_store.s3 check`
  ([EVIDENCE-S3](../../../docs/EVIDENCE-S3.md)).
- Conformance tests: `tests/test_s3.py` (a pretend S3 server), on every change.
- Level: [level.yaml](level.yaml). Community until a live run's results are recorded with `scripts/levels.py record`.
