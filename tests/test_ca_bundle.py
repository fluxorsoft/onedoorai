"""1.1.6 (G2): a custom CA bundle (corporate TLS inspection) reaches every client OneDoorAI's calls go through.

An HTTPS server on 127.0.0.1 with a certificate from a test CA made here (never a real one). Each client runs in its own
process: with SSL_CERT_FILE (and REQUESTS_CA_BUNDLE) naming a bundle that holds the test CA it connects; without, it
refuses the certificate. Clients: urllib (s3, JWKS and discovery, the key reads), httpx (LiteLLM's and Inspect's
transport), LiteLLM's own HTTP handler (the vLLM, Gemini and Vertex calls) and the OpenAI client (Inspect's models).

Skipped where a client is not installed, and on Windows, where antivirus TLS scanning re-signs even loopback HTTPS; CI
runs it in the gateway image and the Inspect environment and fails on a skip.
"""
import datetime
import json
import os
import ssl
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID
except ImportError:
    x509 = None

CLIENTS = {
    "urllib": "import urllib.request as u; u.urlopen(URL, timeout=10).read()",
    "httpx": "import httpx; httpx.get(URL, timeout=10).raise_for_status()",
    "litellm": "from litellm.llms.custom_httpx.http_handler import HTTPHandler; HTTPHandler().get(URL).raise_for_status()",
    "openai": "import openai; openai.OpenAI(base_url=URL + '/v1', api_key='x', max_retries=0).models.list()",
}


def installed(module):
    return subprocess.run([sys.executable, "-c", f"import {module}"], capture_output=True).returncode == 0


def make_ca_and_server(folder):
    """(bundle path, server cert path, server key path) under folder: a test CA, and a certificate for 127.0.0.1."""
    import ipaddress

    now = datetime.datetime.now(datetime.timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "OneDoorAI test CA (tests only)")])
    ca = (x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name).public_key(ca_key.public_key())
          .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(minutes=5))
          .not_valid_after(now + datetime.timedelta(days=1))
          .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
          .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                       key_encipherment=False, data_encipherment=False, key_agreement=False,
                                       encipher_only=False, decipher_only=False), critical=True)
          .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
          .sign(ca_key, hashes.SHA256()))
    key = ec.generate_private_key(ec.SECP256R1())
    cert = (x509.CertificateBuilder().subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")]))
            .issuer_name(ca_name).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    bundle, crt, pem = Path(folder, "bundle.pem"), Path(folder, "server.pem"), Path(folder, "server.key")
    bundle.write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    crt.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    return bundle, crt, pem


class Answer(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"object": "list", "data": []}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@unittest.skipIf(os.name == "nt", "antivirus TLS scanning on Windows re-signs loopback HTTPS; run in Linux (CI)")
@unittest.skipIf(x509 is None, "cryptography is not installed")
class CaBundleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp()
        cls.bundle, crt, key = make_ca_and_server(cls.dir)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(crt, key)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Answer)
        cls.server.socket = ctx.wrap_socket(cls.server.socket, server_side=True)
        cls.url = f"https://127.0.0.1:{cls.server.server_address[1]}"
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def connects(self, client, bundle):
        env = {k: v for k, v in os.environ.items() if k not in ("SSL_CERT_FILE", "REQUESTS_CA_BUNDLE", "SSL_CERT_DIR")}
        env.update(NO_PROXY="127.0.0.1", no_proxy="127.0.0.1")
        if bundle:
            env.update(SSL_CERT_FILE=str(self.bundle), REQUESTS_CA_BUNDLE=str(self.bundle))
        code = f"URL = {self.url!r}\n" + CLIENTS[client]
        r = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=120)
        return r.returncode == 0, r.stderr[-400:]

    def check(self, client, module):
        if not installed(module):
            self.skipTest(f"{module} is not installed here")
        ok, why = self.connects(client, bundle=True)
        self.assertTrue(ok, why)
        refused, _ = self.connects(client, bundle=False)
        self.assertFalse(refused, f"{client} connected without the bundle: the test CA must not be trusted by default")

    def test_urllib(self):
        self.check("urllib", "urllib")

    def test_httpx(self):
        self.check("httpx", "httpx")

    def test_litellm(self):
        self.check("litellm", "litellm")

    def test_openai_as_inspect_calls_models(self):
        self.check("openai", "openai")


if __name__ == "__main__":
    unittest.main()
