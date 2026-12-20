"""Keeping the words in the open edition (any VM): each team's own bucket on the S3 store beside the door (SeaweedFS).

As on Google Cloud, AWS and Azure, a team that chose to keep its words (`capture:` in its settings, approved in the
catalogue) gets one line per question and per answer, kept in its own place only, deleted after its capture.days, and
readable by its named readers only. On the VM:

  the door      writes the lines to CAPTURE_FILE on the words folder (open/words/), never to its console: the
                Docker log is readable by anyone on the docker group, and the words must never be there
  the shipper   (compose profile words) moves them every few seconds into the bucket words-<team>, one object per
                round and replica (<yyyy>/<mm>/<dd>/<replica>-<time>.jsonl), written once (If-None-Match: *). Its S3
                identity may write to the teams' words buckets only: it cannot read or list anything (SeaweedFS's
                Write also allows a delete in those buckets: live test 2026-12-20)
  the runner    `onedoorai words keep` makes each team's bucket and deletes its objects older than capture.days
                (the daily jobs); a words bucket no longer in the settings is reported, never deleted
  open/words-access.sh   gives the shipper and each named reader their S3 identity (secrets/seaweedfs-s3.json): a
                reader may read and list the buckets of the teams that name it, nothing else. Their keys are in
                secrets/words-readers/<reader>.json, for the operator to hand to that reader only
  a reader      `onedoorai words read --key <their file> --team <team> [--day YYYY-MM-DD]`

  python -m onedoorai.words ship       (WORDS_STORE=s3: this module's shipper)
  onedoorai words keep --spec /srv/generated/words/words.json [--apply]
  onedoorai words access --spec words.json --config seaweedfs-s3.json --keys <secrets folder>
  onedoorai words read --key reader.json --team support [--day 2026-12-20]
"""
import argparse
import base64
import datetime
import hashlib
import json
import os
import re
import secrets
import socket
import sys
import urllib.parse
import xml.etree.ElementTree as ET

from .adapters._aws import EMPTY, HttpError, _quote, authorization, request
from .words import Shipper

PREFIX = "words"


def _read(path):
    with open(path, encoding="utf-8") as f:
        return f.read().strip()


def _code(e):
    try:
        root = ET.fromstring(e.body or b"")
        ns = root.tag[:root.tag.index("}") + 1] if root.tag.startswith("{") else ""
        return root.findtext(f"{ns}Code") or ""
    except ET.ParseError:
        return ""


class S3Client:
    """Path-style S3 with a static key (SeaweedFS on the VM). Signed with our own Signature Version 4 (adapters/_aws)."""

    def __init__(self, endpoint, access_key, secret_key, region="us-east-1", http=None, clock=None):
        if not str(endpoint).startswith(("http://", "https://")):
            raise ValueError("the S3 endpoint is needed, as http(s)://host[:port]")
        self.endpoint, self.region = endpoint.rstrip("/"), region
        self._access, self._secret = access_key, secret_key
        self._http = http or request
        self._clock = clock or (lambda: datetime.datetime.now(datetime.timezone.utc))

    @classmethod
    def from_env(cls, environ=None, http=None, clock=None):
        """The runner's identity (the evidence one, which may make buckets) unless WORDS_S3_* name another."""
        env = os.environ if environ is None else environ

        def pick(name):
            for prefix in ("WORDS_S3_", "EVIDENCE_S3_"):
                if env.get(prefix + name):
                    return env[prefix + name]
            return None
        access, secret = pick("ACCESS_KEY_FILE"), pick("SECRET_KEY_FILE")
        if not (access and secret):
            raise ValueError("the S3 key files are needed (WORDS_S3_ACCESS_KEY_FILE and WORDS_S3_SECRET_KEY_FILE)")
        return cls(pick("ENDPOINT") or "http://seaweedfs:8333", _read(access), _read(secret),
                   region=pick("REGION") or "us-east-1", http=http, clock=clock)

    def call(self, method, bucket="", key="", query="", body=None, extra=None):
        path = (f"/{_quote(bucket, safe='-_.~')}" if bucket else "/") + (f"/{_quote(key, safe='-_.~/')}" if key else "")
        url = self.endpoint + path + (f"?{query}" if query else "")
        payload = body if body is not None else b""
        digest = hashlib.sha256(payload).hexdigest() if payload else EMPTY
        headers = {"host": urllib.parse.urlsplit(url).netloc, "x-amz-date": self._clock().strftime("%Y%m%dT%H%M%SZ"),
                   "x-amz-content-sha256": digest, **(extra or {})}
        if method == "PUT":
            headers["Content-MD5"] = base64.b64encode(hashlib.md5(payload, usedforsecurity=False).digest()).decode()
        headers["Authorization"] = authorization(method, url, headers, digest, self._access, self._secret, self.region)
        return self._http(method, url, body if method == "PUT" else None, headers)

    def objects(self, bucket, prefix=""):
        """(key, last modified) of every object under the prefix."""
        token = None
        while True:
            q = {"list-type": "2", "prefix": prefix}
            if token:
                q["continuation-token"] = token
            body = self.call("GET", bucket, query=urllib.parse.urlencode(sorted(q.items()), quote_via=urllib.parse.quote))[1]
            root = ET.fromstring(body)
            ns = root.tag[:root.tag.index("}") + 1] if root.tag.startswith("{") else ""
            for c in root.findall(f"{ns}Contents"):
                when = datetime.datetime.fromisoformat((c.findtext(f"{ns}LastModified") or "").replace("Z", "+00:00"))
                yield c.findtext(f"{ns}Key") or "", when
            if (root.findtext(f"{ns}IsTruncated") or "").lower() != "true":
                return
            token = root.findtext(f"{ns}NextContinuationToken")
            if not token:
                return

    def buckets(self):
        root = ET.fromstring(self.call("GET")[1])
        ns = root.tag[:root.tag.index("}") + 1] if root.tag.startswith("{") else ""
        return [b.findtext(f"{ns}Name") or "" for b in root.iter(f"{ns}Bucket")]


class S3Shipper(Shipper):
    """The shipper of onedoorai.words with each team's own bucket in place of its Blob container."""

    def __init__(self, client=None, path=None, prefix=None, clock=None, replica=None, environ=None, http=None):
        env = os.environ if environ is None else environ
        self.client = client or S3Client.from_env(env, http=http, clock=clock)
        self.endpoint = self.client.endpoint
        self.path = path or env["CAPTURE_FILE"]
        self.prefix = prefix or env.get("WORDS_PREFIX") or PREFIX
        self.replica = replica or socket.gethostname()
        self._clock = clock or (lambda: datetime.datetime.now(datetime.timezone.utc))
        self.dropped, self.dropped_teams = 0, set()

    def store(self, team, now, data):
        key = f"{now:%Y/%m/%d}/{self.replica}-{now:%H%M%S%f}.jsonl"
        try:
            self.client.call("PUT", f"{self.prefix}-{team}", key, body=data,
                             extra={"If-None-Match": "*", "Content-Type": "application/x-ndjson"})
        except HttpError as e:
            # a team without a words bucket (404), or one the shipper may not write to (403: SeaweedFS answers so
            # before it looks for the bucket, as when a team stopped keeping its words while its lines were waiting):
            # its lines are dropped, never sent elsewhere, and named in the shipper's log
            if (e.code == 404 and _code(e) in ("NoSuchBucket", "")) or e.code == 403:
                return False
            raise
        return True


def _spec(path):
    with open(path, encoding="utf-8") as f:
        spec = json.load(f)
    return spec.get("teams") or {}, spec.get("readers") or {}


def keep(spec_path, client, apply=False, now=None, out=print):
    """Makes each team's bucket and deletes its objects older than its capture.days."""
    if not os.path.exists(spec_path):  # settings applied before 1.1.9: no team keeps its words yet
        out(json.dumps({"message": "words: no words.json", "what_to_do": "terraform -chdir=clouds/vm apply"}))
        return 0
    teams, _ = _spec(spec_path)
    now = now or datetime.datetime.now(datetime.timezone.utc)
    for team, c in sorted(teams.items()):
        bucket, days = f"{PREFIX}-{team}", int(c["days"])
        made = False
        try:
            client.call("HEAD", bucket)
        except HttpError as e:
            if e.code != 404:
                raise
            made = True
            if apply:
                client.call("PUT", bucket)
        old = [] if made else [k for k, when in client.objects(bucket) if when < now - datetime.timedelta(days=days)]
        if apply:
            for k in old:
                client.call("DELETE", bucket, k)
        out(json.dumps({"message": "words kept" if apply else "words plan", "team": team, "bucket": bucket,
                        "days": days, "made": made, "deleted": len(old)}))
    for b in sorted(client.buckets()):
        if b.startswith(PREFIX + "-") and b[len(PREFIX) + 1:] not in teams:
            out(json.dumps({"message": "words bucket not in the settings", "bucket": b,
                            "what_to_do": "kept as it is: delete it by hand once its words may go"}))
    return 0


def slug(reader):
    return re.sub(r"[^a-z0-9]+", "-", reader.lower()).strip("-")[:60] or "reader"


def access(spec_path, config_path, keys_dir, endpoint="http://seaweedfs:8333", out=print):
    """Writes the shipper's and the readers' S3 identities into the store's identity file (others are left as they are),
    and each reader's keys into <keys_dir>/words-readers/<reader>.json. Keys already made are kept."""
    teams, readers = _spec(spec_path)
    with open(config_path, encoding="utf-8") as f:
        config = json.load(f)
    ids = [i for i in config.get("identities", []) if not str(i.get("name", "")).startswith("words-")]

    def key_file(name):
        path = os.path.join(keys_dir, name)
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as f:
                f.write(secrets.token_hex(20))
        return _read(path)
    if teams:
        ids.append({"name": "words-shipper", "credentials": [{"accessKey": key_file("words-shipper-access-key"),
                                                             "secretKey": key_file("words-shipper-secret-key")}],
                    "actions": [f"Write:{PREFIX}-{t}" for t in sorted(teams)]})
    folder = os.path.join(keys_dir, "words-readers")
    os.makedirs(folder, exist_ok=True)
    wanted = {}
    for reader, its in sorted(readers.items()):
        its = sorted(t for t in its if t in teams)
        if not its:
            continue
        path = os.path.join(folder, slug(reader) + ".json")
        old = {}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                old = json.load(f)
        keys = {"access_key": old.get("access_key") or secrets.token_hex(20),
                "secret_key": old.get("secret_key") or secrets.token_hex(20)}
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"reader": reader, "teams": its, "endpoint": endpoint, **keys}, f, indent=1)
        wanted[os.path.basename(path)] = reader
        ids.append({"name": f"words-reader-{slug(reader)}", "credentials": [{"accessKey": keys["access_key"],
                                                                              "secretKey": keys["secret_key"]}],
                    "actions": [a for t in its for a in (f"Read:{PREFIX}-{t}", f"List:{PREFIX}-{t}")]})
        out(json.dumps({"message": "words reader", "reader": reader, "teams": its,
                        "keys": f"secrets/words-readers/{os.path.basename(path)}"}))
    for name in sorted(os.listdir(folder)):
        if name.endswith(".json") and name not in wanted:
            os.remove(os.path.join(folder, name))
            out(json.dumps({"message": "words reader removed", "file": name}))
    config["identities"] = ids
    tmp = config_path + ".new"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(config, f)
    os.replace(tmp, config_path)
    out(json.dumps({"message": "words access written", "teams": sorted(teams), "readers": len(wanted),
                    "next": "restart the store: docker compose restart seaweedfs"}))
    return 0


def read(key_path, team, day=None, client=None, out=sys.stdout):
    """A named reader's own team's words of one day (default today), one line each, in time order."""
    with open(key_path, encoding="utf-8") as f:
        k = json.load(f)
    client = client or S3Client(os.environ.get("WORDS_S3_ENDPOINT") or k.get("endpoint") or "http://seaweedfs:8333",
                                k["access_key"], k["secret_key"])
    day = day or datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    prefix = day.replace("-", "/") + "/"
    for key, _ in sorted(client.objects(f"{PREFIX}-{team}", prefix), key=lambda kw: (kw[0].rsplit("-", 1)[-1], kw[0])):
        out.write(client.call("GET", f"{PREFIX}-{team}", key)[1].decode("utf-8"))
    return 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    p = argparse.ArgumentParser(prog="onedoorai words", description="keeping the words in the open edition")
    sub = p.add_subparsers(dest="command", required=True)
    k = sub.add_parser("keep", help="make each team's words bucket and delete objects older than its capture.days")
    k.add_argument("--spec", required=True)
    k.add_argument("--apply", action="store_true")
    a = sub.add_parser("access", help="the shipper's and the named readers' S3 identities (open/words-access.sh)")
    a.add_argument("--spec", required=True)
    a.add_argument("--config", required=True)
    a.add_argument("--keys", required=True)
    r = sub.add_parser("read", help="a named reader: one day of their team's words")
    r.add_argument("--key", required=True)
    r.add_argument("--team", required=True)
    r.add_argument("--day")
    args = p.parse_args(argv)
    if args.command == "keep":
        return keep(args.spec, S3Client.from_env(), apply=args.apply)
    if args.command == "access":
        return access(args.spec, args.config, args.keys)
    return read(args.key, args.team, args.day)
