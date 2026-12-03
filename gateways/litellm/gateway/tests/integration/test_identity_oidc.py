"""1.1.6 D1: agents by OIDC through the filter, inside the gateway and open door images (LiteLLM's own PyJWT and
cryptography), with real signatures from a pretend issuer. LiteLLM's side (the key's models, a blocked key) is measured
in the live test, where the door has its database."""
import asyncio
import json
import time
import unittest

import jwt
from cryptography.hazmat.primitives.asymmetric import ec

from onedoorai.adapters.identity.oidc import OidcIdentity
from onedoorai.litellm import guard, identity

ISS = "https://idp.example.com/realms/acme"
KEY = ec.generate_private_key(ec.SECP256R1())
JWK = {**json.loads(jwt.get_algorithm_by_name("ES256").to_jwk(KEY.public_key())), "kid": "e1", "alg": "ES256"}
ISSUERS = [{"name": "acme", "issuer": ISS, "door_audience": "onedoorai-door", "keydesk_audience": "onedoorai-keydesk"}]
MAP = {"oidc|acme|svc-1": {"key": "sk-agent", "team": "orders", "agent": "billing"},
       "sorter@team-project.iam.gserviceaccount.com": {"key": "sk-google", "team": "orders", "agent": "sorter"}}


def token(sub="svc-1", aud="onedoorai-door", lifetime=300, **extra):
    t = int(time.time())
    return jwt.encode({"iss": ISS, "aud": aud, "sub": sub, "iat": t, "exp": t + lifetime, **extra}, KEY, algorithm="ES256",
                      headers={"kid": "e1"})


def ids():
    oidc = OidcIdentity(ISSUERS, jwks_source=lambda s: {"keys": [JWK]})
    return identity.Identities(None, "platform/agents", read_map=lambda: json.dumps(MAP), oidc=oidc)


async def call(headers):
    seen, sent = {}, []

    async def app(scope, receive, send):
        seen["auth"] = dict(scope["headers"]).get(b"authorization")
        seen["told"] = {k: v for k, v in scope["headers"] if k.startswith(b"x-onedoor-")}
        await receive()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})
    scope = {"type": "http", "method": "POST", "path": "/v1/chat/completions", "query_string": b"", "headers": headers}
    body = json.dumps({"model": "m", "messages": [{"role": "user", "content": "hi"}]}).encode()

    async def receive():
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(m):
        sent.append(m)
    await guard.Filter(app)(scope, receive, send)
    return sent[0]["status"], seen


class OidcAgentsThroughTheFilterTest(unittest.TestCase):
    def setUp(self):
        identity._identities = ids()

    def tearDown(self):
        identity._identities = None

    def test_a_known_agent_gets_its_own_key_and_is_named_in_the_record(self):
        status, seen = asyncio.run(call([(b"authorization", ("Bearer " + token()).encode())]))
        self.assertEqual(status, 200)
        self.assertEqual(seen["auth"], b"Bearer sk-agent")
        self.assertEqual(seen["told"].get(b"x-onedoor-agent"), b"billing")

    def test_everything_else_is_401(self):
        for name, t in {"unknown subject": token(sub="svc-9"), "key desk audience": token(aud="onedoorai-keydesk"),
                        "two hours": token(lifetime=7200), "tampered": token()[:-6] + "AAAAAA",
                        "email of a google agent": token(sub="x", email="sorter@team-project.iam.gserviceaccount.com",
                                                         email_verified=True)}.items():
            with self.subTest(name):
                self.assertEqual(asyncio.run(call([(b"authorization", ("Bearer " + t).encode())]))[0], 401)


if __name__ == "__main__":
    unittest.main()
