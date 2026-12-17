"""The key desk (1.1.6, D2): a signed-in person gets their own personal key, and nothing else.

  POST /keydesk/v1/key      Authorization: Bearer <the person's OIDC token>   body (optional): {"team": "<team>"}
  GET  /healthz

One endpoint. It returns ONLY the authenticated person's own key: there is no endpoint that lists keys, takes a member or
key name, or returns another member's key (a body naming anything but a team is ignored). It is read-only: it retrieves
the newest key the key step made; it never mints, rotates, extends or revokes. Provisioning stays with the runner
(onedoorai keys), docs/KEY-STORE.md.

What it holds: read access to member keys only (the VM's members folder, read-only; on Google Cloud, Secret Manager
access to members' llm-key-<handle> secrets only). No LiteLLM master key, no admin address, no database URL: it refuses
to start with any of them in its environment.

Person to member (the first rule that applies decides; docs/IDENTITY.md):
  1. issuer and subject: the member's recorded identity equals the token's issuer and `sub`;
  2. Entra ID (an issuer with kind: entra): the recorded subject is the user's object id, compared with `oid`, and `tid`
     must be the tenant in the issuer URL (`sub` is per application in Entra and is not used);
  3. email, last: only a verified email (`email_verified: true`) from an issuer with single_tenant: true, against the
     member's email (or 1.1.5 id), and never for a member with an identity recorded.
Rules pointing at different members: refused and audited. No match: 403. Agents never sign in here (their tokens have
the door's audience, and resolve to no member).

Limits: 10 retrievals an hour per subject, 30 requests a minute per client address (429). Audit: one JSON line per
retrieval and refusal (message "key desk", event keydesk.login, keydesk.retrieve or keydesk.refuse, issuer, subject,
member, team, reason; never a key or a token) and a write-once object through the evidence store adapter
(<prefix>/audit/keydesk-<UTC time>-<id>/event.json). If the object cannot be written, the request is refused (503) and no
key is returned. Requests over the client limit are logged only (a flood cannot fill the store).

Environment:
  KEYDESK_ISSUERS(_FILE)   the catalogue's identity_issuers with a keydesk_audience (JSON); none: the desk exits
  KEYDESK_MEMBERS(_FILE)   {team: {"project": ..., "members": [{handle, id, email, identity}]}}: key-desk members only
  KEY_STORE                files (KEY_STORE_DIR: the members folder's root, read-only) or secret-manager
  AUDIT_STORE              the evidence store adapter for the audit objects (s3, files, gcs), with its own settings
  KEYDESK_HOST, KEYDESK_PORT (default 127.0.0.1, 8080)
"""
import json
import os
import secrets
import sys
import threading
import time
import urllib.parse
from collections import defaultdict, deque

ROUTE = "/keydesk/v1/key"
FORBIDDEN_ENV = ("LITELLM_MASTER_KEY", "DATABASE_URL", "ADMIN_PROXY", "TF_VAR_master_key")
PER_SUBJECT_HOUR = 10
PER_CLIENT_MINUTE = 30
MAX_BODY = 4096


class Refused(Exception):
    def __init__(self, code, reason, **who):
        super().__init__(reason)
        self.code, self.reason, self.who = code, reason, who


def _json_env(name):
    raw = os.environ.get(name)
    if not raw and os.environ.get(name + "_FILE"):
        try:
            with open(os.environ[name + "_FILE"], encoding="utf-8") as f:
                raw = f.read()
        except OSError:
            raw = ""
    return json.loads(raw) if raw else None


def entra_tenant(issuer_url):
    """The tenant id in an Entra ID issuer URL (https://login.microsoftonline.com/<tenant>/v2.0), or None."""
    parts = urllib.parse.urlparse(issuer_url).path.strip("/").split("/")
    return parts[0] if parts and parts[0] else None


def match(principal, issuer, members):
    """[(team, member)] the person is, by the rules above; Refused when the rules disagree. issuer: the issuer's
    settings (name, kind, single_tenant, issuer). members: {team: {"members": [...]}}."""
    claims = principal.claims or {}
    by_identity, by_email = [], []
    for team, t in sorted(members.items()):
        for m in t.get("members") or []:
            ident = m.get("identity")
            if ident and ident.get("issuer") == issuer["name"]:
                if issuer.get("kind") == "entra":
                    if claims.get("tid") == entra_tenant(issuer["issuer"]) and str(claims.get("oid") or "") == ident.get("subject"):
                        by_identity.append((team, m))
                elif principal.subject == ident.get("subject"):
                    by_identity.append((team, m))
            elif not ident and issuer.get("single_tenant") and claims.get("email_verified") is True and principal.email:
                if principal.email.lower() in {str(m.get("email") or "").lower(), str(m.get("id") or "").lower()} - {""}:
                    by_email.append((team, m))
    if by_identity and by_email:
        raise Refused(403, "the subject and the email point at different members")
    return by_identity or by_email


class KeyDesk:
    def __init__(self, issuers, members, read_key, audit, oidc=None, now=time.time):
        from .adapters.identity.oidc import OidcIdentity, issuers_from

        listed = issuers if isinstance(issuers, dict) else issuers_from(issuers)
        self.issuers = {n: s for n, s in listed.items() if s.get("keydesk_audience")}
        if not self.issuers:
            raise SystemExit("the key desk needs identity_issuers with a keydesk_audience; it does not start without them")
        self.members = members or {}
        self.read_key, self.audit, self.now = read_key, audit, now
        self.oidc = oidc or OidcIdentity(self.issuers)
        self._lock = threading.Lock()
        self._subjects = defaultdict(deque)  # (issuer, sub) -> times of retrievals
        self._clients = defaultdict(deque)   # client address -> times of requests

    def _limited(self, bucket, key, limit, seconds):
        with self._lock:
            q = bucket[key]
            while q and q[0] <= self.now() - seconds:
                q.popleft()
            if len(q) >= limit:
                return True
            q.append(self.now())
            return False

    def record(self, event, code, reason=None, keep=True, **who):
        """The log line, then (keep) the write-once object; an object that cannot be written refuses the request (503)."""
        line = {"severity": "INFO" if event == "keydesk.retrieve" else "WARNING", "message": "key desk", "event": event,
                "code": code, "reason": reason, **{k: who.get(k) for k in ("issuer", "subject", "member", "team")}}
        print(json.dumps(line), flush=True)
        if self.audit is None or not keep:
            return
        stamp = time.strftime("%Y-%m-%dT%H%M%SZ", time.gmtime(self.now()))
        try:
            self.audit("audit", f"keydesk-{stamp}-{secrets.token_hex(4)}", {"event.json": json.dumps(line, sort_keys=True).encode()})
        except Exception as e:
            print(json.dumps({"severity": "ERROR", "message": "key desk", "event": "keydesk.audit_failed",
                              "why": type(e).__name__}), flush=True)
            raise Refused(503, "the audit record could not be written; no key is returned") from None

    def retrieve(self, token, body, client):
        """(status, answer). Never raises."""
        who = {}
        try:
            if self._limited(self._clients, client, PER_CLIENT_MINUTE, 60):
                print(json.dumps({"severity": "WARNING", "message": "key desk", "event": "keydesk.refuse", "code": 429,
                                  "reason": "too many requests from this address"}), flush=True)
                return 429, {"error": "too many requests"}
            if not token:
                raise Refused(401, "no token")
            from .core.adapters import IdentityUnavailable, Unauthenticated
            from .adapters.identity.oidc import groups_allowed

            try:
                p = self.oidc.verify(token, "keydesk")
            except Unauthenticated as e:
                raise Refused(401, str(e)) from None
            except IdentityUnavailable as e:  # the provider's keys cannot be had: try later, never a pass
                raise Refused(503, str(e)) from None
            issuer = {**self.issuers[p.issuer], "name": p.issuer}
            who = {"issuer": p.issuer, "subject": p.subject}
            self.record("keydesk.login", 200, None, keep=False, **who)
            if not groups_allowed(p, issuer):
                raise Refused(403, "no allowed group", **who)
            if self._limited(self._subjects, (p.issuer, p.subject), PER_SUBJECT_HOUR, 3600):
                raise Refused(429, "too many retrievals this hour", **who)
            found = match(p, issuer, self.members)
            if not found:
                raise Refused(403, "not a member of any team on the key desk", **who)
            team = (body or {}).get("team") if isinstance(body, dict) else None
            if team is not None:
                found = [(t, m) for t, m in found if t == team]
            elif len({t for t, _ in found}) > 1:
                raise Refused(400, "a member of several teams names the team: {\"team\": ...}", **who)
            if len(found) != 1:
                raise Refused(403, "not a member of that team", **who)
            t, m = found[0]
            who.update(member=m["handle"], team=t)
            value = self.read_key(t, self.members[t].get("project"), m["handle"])
            if not value:
                raise Refused(404, "no key has been made yet: the key step makes it", **who)
            self.record("keydesk.retrieve", 200, None, **who)
            return 200, {"key": value, "team": t, "member": m["handle"]}
        except Refused as e:
            try:
                self.record("keydesk.refuse", e.code, e.reason, **(e.who or who))
            except Refused as audit:
                return audit.code, {"error": audit.reason}
            return e.code, {"error": e.reason}

    # ---- ASGI ----
    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            while True:
                m = await receive()
                if m["type"] == "lifespan.startup":
                    await send({"type": "lifespan.startup.complete"})
                elif m["type"] == "lifespan.shutdown":
                    await send({"type": "lifespan.shutdown.complete"})
                    return
        if scope["type"] != "http":
            return
        path, method = scope["path"], scope["method"]
        if path == "/healthz" and method == "GET":
            return await _answer(send, 200, {"ok": True})
        if path != ROUTE or method != "POST" or scope.get("query_string"):
            return await _answer(send, 404, {"error": "not found"})
        body = b""
        while True:
            m = await receive()
            body += m.get("body", b"")
            if len(body) > MAX_BODY:
                return await _answer(send, 413, {"error": "the body is too large"})
            if not m.get("more_body"):
                break
        try:
            data = json.loads(body) if body.strip() else {}
        except ValueError:
            return await _answer(send, 400, {"error": "the body must be JSON"})
        auth = dict(scope["headers"]).get(b"authorization", b"").decode(errors="replace")
        token = auth[7:] if auth.startswith("Bearer ") else None
        client = (scope.get("client") or ("unknown", 0))[0]
        import asyncio

        code, answer = await asyncio.to_thread(self.retrieve, token, data, client)
        return await _answer(send, code, answer)


async def _answer(send, code, body):
    data = json.dumps(body).encode()
    await send({"type": "http.response.start", "status": code,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(data)).encode()),
                            (b"cache-control", b"no-store")]})
    await send({"type": "http.response.body", "body": data})


def key_reader(name=None):
    """(team, project, handle) -> the newest key: the VM's members folder (files), or the member's secret, llm-key-<handle>
    in the team's place (Secret Manager on Google Cloud; any other installed key store, e.g. aws-secrets-manager)."""
    name = name or os.environ.get("KEY_STORE") or "secret-manager"
    if name == "files":
        from .adapters.key_store.files import Files

        store = Files(root=os.environ.get("KEY_STORE_DIR"))
        return lambda team, project, handle: store.read("members", f"{team}.{handle}")
    if name == "secret-manager":
        from .adapters.key_store.secret_manager import SecretManager

        store = SecretManager()
    else:
        from .core.adapters import load

        store = load("key_store", name)
    return lambda team, project, handle: store.read(project, f"llm-key-{handle}")


def from_environment():
    bad = [n for n in FORBIDDEN_ENV if os.environ.get(n)]
    if bad:
        raise SystemExit(f"the key desk never holds {', '.join(bad)}: remove it from its environment")
    issuers = _json_env("KEYDESK_ISSUERS") or []
    members = _json_env("KEYDESK_MEMBERS") or {}
    audit = None
    if os.environ.get("AUDIT_STORE"):
        from .core.adapters import load

        store = load("evidence_store", os.environ["AUDIT_STORE"],
                     **({"bucket": os.environ["AUDIT_BUCKET"]} if os.environ.get("AUDIT_BUCKET") else {}))
        audit = store.put
    else:
        raise SystemExit("the key desk needs AUDIT_STORE (every retrieval and refusal is kept, write-once)")
    return KeyDesk(issuers, members, key_reader(), audit)


def main():
    desk = from_environment()
    import uvicorn

    uvicorn.run(desk, host=os.environ.get("KEYDESK_HOST", "127.0.0.1"), port=int(os.environ.get("KEYDESK_PORT", "8080")),
                log_level="warning", access_log=False, server_header=False)


if __name__ == "__main__":
    sys.exit(main())
