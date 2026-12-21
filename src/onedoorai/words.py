"""Keeping the words on Azure: the shipper beside the door (the Azure edition's words sidecar).

The door writes each team's words (onedoorai.litellm.capture) to CAPTURE_FILE, a file on a volume only the door and this
sidecar share, instead of its console: on Azure Container Apps every console line goes to Log Analytics, where the words
must never be. This sidecar moves them into Blob Storage, into the team's own container (`<WORDS_PREFIX>-<team>`), as
one append blob per day and replica (<yyyy>/<mm>/<dd>/<replica>.jsonl), with its own managed identity (Storage Blob Data
Contributor on those containers only). The platform deletes a team's blobs after its capture.days and lets its named
readers read its container only.

Every SHIP_SECONDS (default 10) the file is renamed to <file>.ship (the door opens it for each line, so its next line
starts a new file), then its lines are appended, team by team, and the renamed file is removed. When Blob Storage
cannot be reached the renamed file stays and is sent first next time: a line is sent at least once, never lost while
the replica runs. A line for a team without a container is dropped and counted, never sent elsewhere.

  python -m onedoorai.words ship     (WORDS_ACCOUNT, CAPTURE_FILE, WORDS_PREFIX default words)

The open edition ships to S3 buckets instead (WORDS_STORE=s3): onedoorai.words_open.
"""
import datetime
import json
import os
import socket
import sys
import time
import urllib.parse

from .adapters._azure import STORAGE, AzureError, TokenSource, call
from .adapters.evidence_store.azure_blob import VERSION, account_url

BLOCK = 4 * 1024 * 1024 - 1024  # an append block is at most 4 MiB


class Shipper:
    def __init__(self, account=None, path=None, prefix=None, tokens=None, http=None, clock=None, replica=None, environ=None):
        env = os.environ if environ is None else environ
        self.endpoint = account_url(account or env["WORDS_ACCOUNT"])
        self.path = path or env["CAPTURE_FILE"]
        self.prefix = prefix or env.get("WORDS_PREFIX") or "words"
        self.replica = replica or env.get("CONTAINER_APP_REPLICA_NAME") or socket.gethostname()
        self._tokens = tokens or TokenSource(environ=env, http=http)
        self._http = http
        self._clock = clock or (lambda: datetime.datetime.now(datetime.timezone.utc))
        self._made = set()
        self.dropped, self.dropped_teams = 0, set()

    def _call(self, method, url, body=None, extra=None):
        return call(method, url, resource=STORAGE, tokens=self._tokens, body=body,
                    headers={"x-ms-version": VERSION, **(extra or {})}, http=self._http, raw=True)

    def blob_url(self, team, day):
        name = f"{day:%Y/%m/%d}/{self.replica}.jsonl"
        return f"{self.endpoint}/{self.prefix}-{team}/{urllib.parse.quote(name)}"

    def _append(self, url, data):
        if url not in self._made:
            try:
                self._call("PUT", url, body=b"", extra={"x-ms-blob-type": "AppendBlob", "If-None-Match": "*",
                                                         "content-type": "application/x-ndjson"})
            except AzureError as e:
                if e.status not in (409, 412):  # already there: append to it
                    raise
            self._made.add(url)
        for i in range(0, len(data), BLOCK):
            self._call("PUT", url + "?comp=appendblock", body=data[i:i + BLOCK])

    def send(self, lines):
        """Appends the lines, grouped by team, to today's blob of each team. Raises when Blob Storage could not take them."""
        by_team = {}
        for raw in lines:
            try:
                team = json.loads(raw).get("team")
            except ValueError:
                team = None
            if not team or not all(c.isalnum() or c == "-" for c in team):
                self.dropped += 1
                continue
            by_team.setdefault(team, []).append(raw.rstrip("\n") + "\n")
        now = self._clock()
        for team, got in sorted(by_team.items()):
            if not self.store(team, now, "".join(got).encode()):
                self.dropped += len(got)  # a team that does not keep its words here: never sent elsewhere
                self.dropped_teams.add(team)
        return sum(len(v) for v in by_team.values())

    def store(self, team, now, data):
        """Appends to the team's blob of the day. False when the team has no container."""
        try:
            self._append(self.blob_url(team, now.date()), data)
        except AzureError as e:
            if e.status == 404 and e.code == "ContainerNotFound":
                return False
            raise
        return True

    def once(self):
        """One round: ships a file left from before, then the current one. The number of lines sent."""
        shipping = self.path + ".ship"
        if not os.path.exists(shipping):
            if not os.path.exists(self.path) or os.path.getsize(self.path) == 0:
                return 0
            os.replace(self.path, shipping)
            time.sleep(0.5)  # a line being written when the file moved still lands in it
        with open(shipping, encoding="utf-8") as f:
            lines = [ln for ln in f if ln.strip()]
        sent = self.send(lines)
        os.remove(shipping)
        return sent


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] in (["keep"], ["access"], ["read"]):  # the open edition's words buckets (onedoorai.words_open)
        from .words_open import main as words_open
        return words_open(argv)
    if argv != ["ship"]:
        print("usage: python -m onedoorai.words ship | keep | access | read", file=sys.stderr)
        return 2
    if (os.environ.get("WORDS_STORE") or "azure") == "s3":  # the open edition: each team's bucket on SeaweedFS
        from .words_open import S3Shipper
        s = S3Shipper()
    else:
        s = Shipper()
    every = float(os.environ.get("SHIP_SECONDS") or 10)
    print(json.dumps({"message": "words shipper", "account": s.endpoint, "every_seconds": every}), flush=True)
    while True:
        try:
            sent = s.once()
            if sent or s.dropped:
                print(json.dumps({"message": "words shipped", "lines": sent, "dropped": s.dropped,
                                  "dropped_teams": sorted(s.dropped_teams)}), flush=True)
                s.dropped, s.dropped_teams = 0, set()
        except Exception as e:  # never the words: only what went wrong
            print(json.dumps({"message": "words not shipped", "severity": "ERROR",
                              "why": f"{type(e).__name__}: {getattr(e, 'code', '') or e}"[:300]}), flush=True)
        time.sleep(every)


if __name__ == "__main__":
    raise SystemExit(main())
