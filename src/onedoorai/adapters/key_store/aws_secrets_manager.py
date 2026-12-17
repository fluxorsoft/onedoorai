"""AWS Secrets Manager: the key store of the AWS edition. Standard library only (adapters/_aws.py signs the calls with
the runner's task role; no key file, no laptop credentials).

  <prefix>/<where>/<secret>          one secret per key; each new value is a new version

  where    the team file's `project` (on AWS: the team's place name, usually the team's name)
  secret   llm-gateway-key, llm-key-<handle>, llm-eval-key-<role>, or the agents' map

- write() adds a version (PutSecretValue, which moves AWSCURRENT to it and AWSPREVIOUS to the old one). A secret that does
  not exist yet is created (CreateSecret, tagged onedoorai=key): the AWS team module creates the team's secrets with their
  resource policy first, so this happens only for secrets that module does not know (the agents' map, an issuer's
  keys). With your own KMS key (KEY_STORE_KMS_KEY) such a secret is made with it, like the ones Terraform makes.
- read() gives the AWSCURRENT value, or None when there is none (or when the secret holds the retired marker below).
- retire() makes each version whose value is a deleted key (LiteLLM keeps a key as its SHA-256, so `gone` is those
  hashes) unreadable to the apps: its staging labels are removed, and the app roles may read only AWSCURRENT (the IAM
  condition secretsmanager:VersionStage, set by the AWS team module). A value that is AWSCURRENT itself (the key was
  deleted and not replaced) is first covered by the retired marker as a new current version. Secrets Manager keeps a
  version without labels for a while before removing it; the key is already deleted in LiteLLM, so it opens nothing.

Settings: `prefix` (KEY_STORE_PREFIX, default onedoorai), `region` (AWS_REGION), `kms_key` (KEY_STORE_KMS_KEY: the
key a new secret is made with; empty: AWS's own key).
"""
import hashlib
import os
import re
import uuid

from .._aws import AwsError, CredentialSource, json_call

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,119}$")
RETIRED = "onedoorai:retired"  # the value that covers a deleted key when nothing replaced it


def _part(value, what):
    if not isinstance(value, str) or not _NAME.match(value) or value in (".", ".."):
        raise ValueError(f"{what} '{value}' is not a plain name")
    return value


class AwsSecretsManager:
    name = "aws-secrets-manager"
    cloud = "aws"  # the cloud it belongs to (shown by the dashboard)

    def __init__(self, prefix=None, region=None, credentials=None, http=None, environ=None, kms_key=None):
        env = os.environ if environ is None else environ
        self.prefix = (prefix or env.get("KEY_STORE_PREFIX") or "onedoorai").strip("/")
        _part(self.prefix, "prefix")
        self.region = region or env.get("AWS_REGION") or env.get("AWS_DEFAULT_REGION")
        if not self.region:
            raise ValueError("the AWS region is needed (region, or AWS_REGION)")
        self.kms_key = kms_key or env.get("KEY_STORE_KMS_KEY") or None
        self._creds = credentials or CredentialSource(environ=env, http=http)
        self._http = http
        self._env = env

    def secret_id(self, where, secret):
        return f"{self.prefix}/{_part(where, 'place')}/{_part(secret, 'secret')}"

    def _call(self, action, payload):
        return json_call("secretsmanager", f"secretsmanager.{action}", payload, region=self.region,
                         credentials=self._creds, http=self._http, environ=self._env)

    def write(self, where, value, secret="llm-gateway-key"):
        sid = self.secret_id(where, secret)
        token = str(uuid.uuid4())
        try:
            return self._call("PutSecretValue", {"SecretId": sid, "SecretString": value, "ClientRequestToken": token})["VersionId"]
        except AwsError as e:
            if e.kind != "ResourceNotFoundException":
                raise
        new = {"Name": sid, "SecretString": value, "ClientRequestToken": token, "Tags": [{"Key": "onedoorai", "Value": "key"}]}
        if self.kms_key:
            new["KmsKeyId"] = self.kms_key
        made = self._call("CreateSecret", new)
        return made["VersionId"]

    def read(self, where, secret):
        try:
            got = self._call("GetSecretValue", {"SecretId": self.secret_id(where, secret), "VersionStage": "AWSCURRENT"})
        except AwsError as e:
            if e.kind == "ResourceNotFoundException":
                return None
            raise
        value = got.get("SecretString")
        return None if value in (None, RETIRED) else value

    def _versions(self, sid):
        token = None
        while True:
            q = {"SecretId": sid, "IncludeDeprecated": False, "MaxResults": 100}
            if token:
                q["NextToken"] = token
            page = self._call("ListSecretVersionIds", q)
            yield from page.get("Versions") or []
            token = page.get("NextToken")
            if not token:
                return

    def retire(self, where, secret, gone):
        sid = self.secret_id(where, secret)
        gone = set(gone or ())
        retired = []
        try:
            versions = list(self._versions(sid))
        except AwsError as e:
            if e.kind == "ResourceNotFoundException":
                return []
            raise
        for v in versions:
            vid, stages = v["VersionId"], list(v.get("VersionStages") or [])
            value = self._call("GetSecretValue", {"SecretId": sid, "VersionId": vid}).get("SecretString") or ""
            if hashlib.sha256(value.encode()).hexdigest() not in gone:
                continue
            if "AWSCURRENT" in stages:  # nothing replaced it: cover it, so it is no longer the current value
                self._call("PutSecretValue", {"SecretId": sid, "SecretString": RETIRED, "ClientRequestToken": str(uuid.uuid4())})
                stages = [s for s in stages if s != "AWSCURRENT"] + ["AWSPREVIOUS"]
            for stage in stages:
                if stage == "AWSCURRENT":
                    continue
                self._call("UpdateSecretVersionStage", {"SecretId": sid, "VersionStage": stage, "RemoveFromVersionId": vid})
            retired.append(vid)
        return retired
