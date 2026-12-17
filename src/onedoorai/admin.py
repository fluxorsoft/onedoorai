"""A local door to the admin service: adds the Google identity Cloud Run asks for, and passes everything else through.

  onedoorai admin --url https://...        (or ADMIN_URL=https://...)   then open http://127.0.0.1:9000/ui/

On a laptop the identity is the signed-in gcloud user's; in the runner it is the runner's service account. The identity
goes in X-Serverless-Authorization, so LiteLLM's own Authorization header is untouched. Listens on 127.0.0.1 only.

The AWS edition (ADMIN_IDENTITY=none): no identity is added. The admin service there answers only the runner's network
(its security group allows the runner's alone), and is reached at a private address, http:// inside the VPC or https://
with the platform's own certificate authority (CA_BUNDLE).
"""
import http.client
import json
import os
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ADMIN, HOST, PORT, CONTEXT = "", "", 9000, None  # set by main()
HOP = {"connection", "keep-alive", "transfer-encoding", "te", "upgrade", "proxy-authorization", "host",
       "x-serverless-authorization", "content-length"}
METADATA = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/identity?audience="
lock, cache = threading.Lock(), {"until": 0, "token": ""}


def identity():
    if (os.environ.get("ADMIN_IDENTITY") or "google") == "none":  # the AWS edition: the network is the gate
        return None
    with lock:
        if time.time() > cache["until"]:
            if os.environ.get("CLOUD_RUN_JOB"):
                r = urllib.request.Request(METADATA + ADMIN, headers={"Metadata-Flavor": "Google"})
                cache["token"] = urllib.request.urlopen(r, timeout=10).read().decode()
            else:
                gcloud = shutil.which("gcloud.cmd") or shutil.which("gcloud")
                cache["token"] = subprocess.run([gcloud, "auth", "print-identity-token"], check=True,
                                                capture_output=True, text=True).stdout.strip()
            cache["until"] = time.time() + 1800
        return cache["token"]


def model_info_moved(body):
    """1.1.6 (D6): the Terraform provider sends no free model_info, so a vllm row carries its own (licence, location,
    cost_basis, its price) as litellm_params.onedoorai_model_info; it is moved into model_info here, on the way to
    LiteLLM, so it never reaches the model. Any other body is returned unchanged, byte for byte."""
    if b"onedoorai_model_info" not in (body or b""):
        return body
    try:
        doc = json.loads(body)
    except ValueError:
        return body
    params = doc.get("litellm_params") if isinstance(doc, dict) else None
    if not isinstance(params, dict) or "onedoorai_model_info" not in params:
        return body
    extra = params.pop("onedoorai_model_info")
    if isinstance(extra, str):
        extra = json.loads(extra)
    doc["model_info"] = {**(doc.get("model_info") or {}), **extra}
    return json.dumps(doc).encode()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1" # keeps connections open: a browser opens fewer

    def forward(self):
        body = self.rfile.read(int(self.headers.get("content-length") or 0))
        if self.command in ("POST", "PUT", "PATCH"):
            body = model_info_moved(body)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        token = identity()
        if token:
            headers["X-Serverless-Authorization"] = "Bearer " + token
        headers["Accept-Encoding"] = "identity"
        conn = (http.client.HTTPConnection(HOST, timeout=120) if ADMIN.startswith("http://")
                else http.client.HTTPSConnection(HOST, timeout=120, context=CONTEXT))
        try:
            conn.request(self.command, self.path, body or None, headers)
            answer = conn.getresponse()
            data = answer.read()
        except (OSError, http.client.HTTPException) as e:
            data = json.dumps({"error": f"the admin service did not answer: {e}"}).encode()
            self.send_response(502)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        finally:
            conn.close()
        self.send_response(answer.status)
        for k, v in answer.getheaders():
            if k.lower() not in HOP:
                self.send_header(k, v.replace(ADMIN, f"http://127.0.0.1:{PORT}") if k.lower() == "location" else v)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = forward

    def log_message(self, *args):
        pass


class Server(ThreadingHTTPServer):
    request_queue_size = 128 # the UI opens many connections at once
    daemon_threads = True


def main(url=None, port=None):
    global ADMIN, HOST, PORT, CONTEXT
    ADMIN = (url or os.environ.get("ADMIN_URL") or "").rstrip("/")
    if not ADMIN:
        raise SystemExit("the admin service's address is needed: --url, or ADMIN_URL")
    HOST = urllib.parse.urlsplit(ADMIN).netloc
    PORT = int(port or os.environ.get("ADMIN_PROXY_PORT", "9000"))
    CONTEXT = ssl.create_default_context(cafile=os.environ.get("CA_BUNDLE") or None)
    identity()
    print(f"admin service on http://127.0.0.1:{PORT}", file=sys.stderr, flush=True)
    Server(("127.0.0.1", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
