# Evidence in S3-compatible storage

The `s3` evidence store keeps the eval gate's evidence write-once in any S3-compatible store that honours a conditional
PUT. The open edition's Compose file runs SeaweedFS. Cloudflare R2 is a tested hosted option. On Google Cloud, use
`gcs`. Why these: [GUARDRAIL-FINDINGS](GUARDRAIL-FINDINGS.md#write-once-storage-for-evidence).

```yaml
adapters:
  evidence_store: s3          # the catalogue (schema 3)
```

| Setting | Where | Example |
|---|---|---|
| `EVIDENCE_BUCKET` | environment, or `--bucket` | `evidence` |
| `EVIDENCE_S3_ENDPOINT` | environment | `http://seaweedfs:8333`, or `https://<account id>.r2.cloudflarestorage.com` |
| `EVIDENCE_S3_REGION` | environment | `us-east-1` (SeaweedFS's default), `auto` (R2) |
| credentials | `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY`, or the files named by `EVIDENCE_S3_ACCESS_KEY_FILE` and `EVIDENCE_S3_SECRET_KEY_FILE` | never in settings |

## How it stays write-once

Every object is sent with `If-None-Match: *`. The store refuses a second write of the same name with
`412 Precondition Failed`, and the gate stops with "evidence is never replaced" (exit 2: a pass without stored evidence
is not a pass). When two runs race for one name, at most one succeeds. A `409` (a write of that name in progress) is
refused too.

The adapter signs its own requests (AWS Signature Version 4, standard library only, tested on AWS's published
examples). Addresses are path-style (`<endpoint>/<bucket>/<key>`). Inspect writes its logs to a local folder first, and
the gate then stores them, so every stored file goes through the same write-once path.

## Check a store before it holds evidence

A store that ignores the condition would replace evidence without an error. Check it once, from where the gate runs:

```bash
docker compose run --rm --entrypoint python runner -m onedoorai.adapters.evidence_store.s3 check
# {"message": "s3 write-once check", "write_once": true, ...}     exit 0; false and exit 1: do not use this store
```

The check writes a small object twice under `evidence/.write-once-check/`. The object stays; a locked bucket keeps it
until its retention ends.

## Retention: on the bucket, never per object

Write-once stops OneDoorAI from replacing evidence. Retention also stops anyone from deleting it.

**SeaweedFS** (S3 Object Lock):

- Make the bucket with Object Lock on. Object Lock can only be chosen when the bucket is made.
- Then give it a default retention, so every new object is kept, for example 400 days in compliance mode.
- In compliance mode, nobody can delete a stored object before its retention ends, not even the store's admin.
- With the AWS CLI pointed at SeaweedFS:

  ```bash
  aws --endpoint-url http://127.0.0.1:8333 s3api create-bucket --bucket evidence --object-lock-enabled-for-bucket
  aws --endpoint-url http://127.0.0.1:8333 s3api put-object-lock-configuration --bucket evidence \
    --object-lock-configuration '{"ObjectLockEnabled": "Enabled", "Rule": {"DefaultRetention": {"Mode": "COMPLIANCE", "Days": 400}}}'
  ```

  (Publish SeaweedFS's port to 127.0.0.1 for this, or run the same commands from a container on the Compose network.)
- Tested on SeaweedFS 4.56: a delete of a stored object in a locked bucket was refused (403); the same delete in a
  bucket without a lock succeeded.

**Cloudflare R2** (bucket lock rules):

- R2 has no S3 Object Lock headers. Add a bucket lock rule in R2: by age, until a date, or indefinitely.
- Locked objects cannot be deleted or overwritten.
- The adapter never sends per-object retention headers, so it works the same with or without a lock.

## Cloudflare R2

1. Make a bucket and an API token with object read and write on that bucket only.
2. Set `EVIDENCE_S3_ENDPOINT=https://<account id>.r2.cloudflarestorage.com`, `EVIDENCE_S3_REGION=auto`, and the token's
   access key and secret in the two secret files. A bucket made in the EU jurisdiction is reachable only on
   `https://<account id>.eu.r2.cloudflarestorage.com`; the default endpoint answers 403 AccessDenied for it.
3. Run the write-once check, then add a bucket lock rule. Inside the rule, a delete or an overwrite is refused with
   409; outside it, a delete succeeds (tested, 1.1.5).

R2's free tier includes 10 GB a month and egress at no charge; check Cloudflare's current prices.

## The dashboard and the admin record

- The dashboard reads the same store (`EVIDENCE_STORE=s3` with the same settings). Give it credentials that can only
  read and list. On SeaweedFS, `open/setup.sh` makes them (an identity with Read and List only). On R2, make a second
  API token with "Object Read only", for the evidence bucket only, and put it in the dashboard's secret files.
- The admin record of the open edition (`onedoorai audit --store s3`) goes into the same store, beside the
  runs (`evidence/audit/<UTC time>/record.json` in the bucket), write-once and chained day to day. The dashboard does
  not list these as runs.
