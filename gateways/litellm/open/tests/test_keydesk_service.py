"""The key desk as it runs (1.1.6, D2): the service started the way Compose starts it, against a pretend issuer over
https (a self-signed certificate for 127.0.0.1, trusted through SSL_CERT_FILE), a members folder and a files audit store.

  DOOR_IMAGE=door:test python test_keydesk_service.py     the door image, GATEWAY_ROLE=keydesk (CI)
  python test_keydesk_service.py                           the same service as a local process (PYTHONPATH=src)

Needs pyjwt and cryptography where it runs. Checks: your own key with a person's token; an agent's token (the door's
audience) 401; a stranger 403; an audit object for each; no key or token in the service's output; and, in the image,
no master key in its environment and a read-only members folder."""
import base64
import datetime
import http.server
import ipaddress
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request

import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa
from cryptography.x509.oid import NameOID

IMAGE = os.environ.get("DOOR_IMAGE")
IDP_PORT, DESK_PORT = 18443, 14004
ISS = f"https://127.0.0.1:{IDP_PORT}/realms/acme"
DESK = f"http://127.0.0.1:{DESK_PORT}"
MEMBER_KEY = "sk-member-key-for-the-test"
SIGNER = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _b64(n):
    return base64.urlsafe_b64encode(n.to_bytes((n.bit_length() + 7) // 8, "big")).rstrip(b"=").decode()


def token(**claims):
    now = int(time.time())
    body = {"iss": ISS, "aud": "onedoorai-keydesk", "iat": now, "exp": now + 600, **claims}
    return jwt.encode({k: v for k, v in body.items() if v is not None}, SIGNER, algorithm="RS256", headers={"kid": "k1"})


class _Idp(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/realms/acme/.well-known/openid-configuration":
            body = {"issuer": ISS, "jwks_uri": ISS + "/certs"}
        elif self.path == "/realms/acme/certs":
            n = SIGNER.public_key().public_numbers()
            body = {"keys": [{"kty": "RSA", "kid": "k1", "alg": "RS256", "use": "sig", "n": _b64(n.n), "e": _b64(n.e)}]}
        else:
            self.send_response(404)
            self.end_headers()
            return
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def _certificate(folder):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "pretend issuer")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
            .not_valid_after(now + datetime.timedelta(hours=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    crt, pem = os.path.join(folder, "ca.pem"), os.path.join(folder, "key.pem")
    with open(crt, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    with open(pem, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return crt, pem


def ask(tok, body=None):
    r = urllib.request.Request(DESK + "/keydesk/v1/key", json.dumps(body or {}).encode(), method="POST",
                               headers={"Authorization": "Bearer " + tok, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=30) as a:
            return a.status, json.load(a)
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


class KeyDeskServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.name == "nt":  # a TLS-inspecting antivirus re-signs even loopback https: run it on Linux (CI, a container)
            raise unittest.SkipTest("run on Linux")
        cls.dir = tempfile.mkdtemp(prefix="keydesk-")
        os.chmod(cls.dir, 0o755)
        crt, pem = _certificate(cls.dir)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(crt, pem)
        cls.idp = http.server.ThreadingHTTPServer(("127.0.0.1", IDP_PORT), _Idp)
        cls.idp.socket = ctx.wrap_socket(cls.idp.socket, server_side=True)
        threading.Thread(target=cls.idp.serve_forever, daemon=True).start()

        members = os.path.join(cls.dir, "keys", "members", "orders.dev-one")
        os.makedirs(members)
        with open(os.path.join(members, "1"), "w", encoding="utf-8") as f:
            f.write(MEMBER_KEY)
        for root, dirs, files in os.walk(os.path.join(cls.dir, "keys")):
            os.chmod(root, 0o755)
            for n in files:
                os.chmod(os.path.join(root, n), 0o644)
        cls.audit = os.path.join(cls.dir, "audit")
        os.makedirs(cls.audit)
        os.chmod(cls.audit, 0o777)
        issuers = [{"name": "acme", "issuer": ISS, "door_audience": "onedoorai-door", "keydesk_audience": "onedoorai-keydesk"}]
        members_map = {"orders": {"project": "orders", "members": [{"handle": "dev-one", "id": "",
                                                                    "identity": {"issuer": "acme", "subject": "kc-1"}}]}}
        for name, value in (("issuers.json", issuers), ("members.json", members_map)):
            with open(os.path.join(cls.dir, name), "w", encoding="utf-8") as f:
                json.dump(value, f)
            os.chmod(os.path.join(cls.dir, name), 0o644)

        if IMAGE:
            cls.where = {"settings": "/etc/onedoorai/keydesk", "keys": "/srv/keys", "audit": "/srv/audit", "ca": "/etc/onedoorai/keydesk/ca.pem"}
        else:
            cls.where = {"settings": cls.dir, "keys": os.path.join(cls.dir, "keys"), "audit": cls.audit, "ca": crt}
        env = {"GATEWAY_ROLE": "keydesk", "KEYDESK_HOST": "127.0.0.1", "KEYDESK_PORT": str(DESK_PORT),
               "KEYDESK_ISSUERS_FILE": cls.where["settings"] + "/issuers.json",
               "KEYDESK_MEMBERS_FILE": cls.where["settings"] + "/members.json",
               "KEY_STORE": "files", "KEY_STORE_DIR": cls.where["keys"], "AUDIT_STORE": "files",
               "EVIDENCE_DIR": cls.where["audit"], "SSL_CERT_FILE": cls.where["ca"]}
        cls.log = open(os.path.join(cls.dir, "desk.log"), "w+", encoding="utf-8")
        if IMAGE:
            cmd = ["docker", "run", "--rm", "--name", "keydesk-test", "--network", "host", "--read-only", "--tmpfs", "/tmp",
                   "-v", f"{cls.dir}:/etc/onedoorai/keydesk:ro", "-v", f"{cls.dir}/keys/members:/srv/keys/members:ro",
                   "-v", f"{cls.audit}:/srv/audit"]
            for k, v in env.items():
                cmd += ["-e", f"{k}={v}"]
            cls.proc = subprocess.Popen(cmd + [IMAGE], stdout=cls.log, stderr=subprocess.STDOUT)
        else:
            src = os.path.join(os.path.dirname(__file__), "..", "..", "..", "..", "src")
            cls.proc = subprocess.Popen([sys.executable, "-c", "from onedoorai.litellm.guard import main; main()"],
                                        env={**os.environ, **env, "PYTHONPATH": os.path.abspath(src)},
                                        stdout=cls.log, stderr=subprocess.STDOUT)
        for _ in range(60):
            try:
                socket.create_connection(("127.0.0.1", DESK_PORT), timeout=1).close()
                break
            except OSError:
                if cls.proc.poll() is not None:
                    break
                time.sleep(1)
        cls.log.flush()

    @classmethod
    def tearDownClass(cls):
        if IMAGE:
            subprocess.run(["docker", "rm", "-f", "keydesk-test"], capture_output=True)
        cls.proc.terminate()
        try:
            cls.proc.wait(timeout=20)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        cls.idp.shutdown()
        cls.log.close()
        shutil.rmtree(cls.dir, ignore_errors=True)

    def _output(self):
        self.log.flush()
        self.log.seek(0)
        return self.log.read()

    def test_1_a_member_gets_their_own_key(self):
        self.assertIsNone(self.proc.poll(), self._output())
        self.assertEqual(ask(token(sub="kc-1")), (200, {"key": MEMBER_KEY, "team": "orders", "member": "dev-one"}))

    def test_2_an_agents_token_and_a_stranger_are_refused(self):
        self.assertEqual(ask(token(sub="svc-1", aud="onedoorai-door"))[0], 401)
        self.assertEqual(ask(token(sub="stranger"))[0], 403)

    def test_3_every_retrieval_and_refusal_is_an_audit_object(self):
        events = []
        for root, _, files in os.walk(self.audit):
            for n in files:
                if n == "event.json":
                    with open(os.path.join(root, n), encoding="utf-8") as f:
                        events.append(json.load(f)["event"])
        self.assertIn("keydesk.retrieve", events)
        self.assertIn("keydesk.refuse", events)

    def test_4_no_key_or_token_in_its_output(self):
        tok = token(sub="kc-1")
        ask(tok)
        time.sleep(1)
        out = self._output()
        self.assertNotIn(MEMBER_KEY, out)
        self.assertNotIn(tok, out)
        self.assertIn("keydesk.retrieve", out)

    @unittest.skipUnless(IMAGE, "the container checks need DOOR_IMAGE")
    def test_5_no_master_key_and_a_read_only_members_folder(self):
        env = subprocess.run(["docker", "exec", "keydesk-test", "/app/.venv/bin/python", "-c",
                              "import os; print(sorted(os.environ))"], capture_output=True, text=True, check=True).stdout
        for name in ("LITELLM_MASTER_KEY", "DATABASE_URL", "ADMIN_PROXY"):
            self.assertNotIn(name, env)
        w = subprocess.run(["docker", "exec", "keydesk-test", "/app/.venv/bin/python", "-c",
                            "open('/srv/keys/members/orders.dev-one/2', 'w').write('x')"], capture_output=True, text=True)
        self.assertNotEqual(w.returncode, 0)
        self.assertIn("Read-only file system", w.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
