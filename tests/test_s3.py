"""The s3 evidence store (since 1.1.5): our SigV4 signing on AWS's published examples, and write-once against a pretend
S3 server (conditional PUT, listing in pages, reads). No network beyond 127.0.0.1."""
import base64
import hashlib
import json
import sys
import threading
import unittest
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from onedoorai.adapters.evidence_store import s3  # noqa: E402
from onedoorai.core import adapters as core  # noqa: E402


class SigV4ExamplesTest(unittest.TestCase):
    """AWS's published examples. The S3 ones: "Signature Calculations for the Authorization Header: Transferring Payload
    in a Single Chunk (AWS Signature Version 4)", Amazon S3 API reference (example credentials, 24 May 2013). The
    generic ones: the AWS Signature Version 4 test suite (get-vanilla, get-vanilla-query-order-key-case)."""

    S3_KEY, S3_SECRET = "AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
    HOST, DATE = "examplebucket.s3.amazonaws.com", "20130524T000000Z"

    def sig(self, auth):
        return auth.rsplit("Signature=", 1)[1]

    def test_get_object_with_a_range(self):
        h = {"Host": self.HOST, "Range": "bytes=0-9", "x-amz-content-sha256": s3.EMPTY, "x-amz-date": self.DATE}
        auth = s3.authorization("GET", f"https://{self.HOST}/test.txt", h, s3.EMPTY, self.S3_KEY, self.S3_SECRET, "us-east-1")
        self.assertIn("SignedHeaders=host;range;x-amz-content-sha256;x-amz-date", auth)
        self.assertIn("Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request", auth)
        self.assertEqual(self.sig(auth), "f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41")

    def test_put_object(self):
        body = b"Welcome to Amazon S3."
        digest = hashlib.sha256(body).hexdigest()
        self.assertEqual(digest, "44ce7dd67c959e0d3524ffac1771dfbba87d2b6b4b4e99e42034a8b803f8b072")
        h = {"Host": self.HOST, "Date": "Fri, 24 May 2013 00:00:00 GMT", "x-amz-date": self.DATE,
             "x-amz-storage-class": "REDUCED_REDUNDANCY", "x-amz-content-sha256": digest}
        auth = s3.authorization("PUT", f"https://{self.HOST}/test%24file.text", h, digest, self.S3_KEY, self.S3_SECRET, "us-east-1")
        self.assertIn("SignedHeaders=date;host;x-amz-content-sha256;x-amz-date;x-amz-storage-class", auth)
        self.assertEqual(self.sig(auth), "98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd")

    def test_get_bucket_lifecycle(self):
        h = {"Host": self.HOST, "x-amz-date": self.DATE, "x-amz-content-sha256": s3.EMPTY}
        auth = s3.authorization("GET", f"https://{self.HOST}/?lifecycle", h, s3.EMPTY, self.S3_KEY, self.S3_SECRET, "us-east-1")
        self.assertEqual(self.sig(auth), "fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543")

    def test_list_objects(self):
        h = {"Host": self.HOST, "x-amz-date": self.DATE, "x-amz-content-sha256": s3.EMPTY}
        auth = s3.authorization("GET", f"https://{self.HOST}/?max-keys=2&prefix=J", h, s3.EMPTY, self.S3_KEY,
                                self.S3_SECRET, "us-east-1")
        self.assertEqual(self.sig(auth), "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7")

    def test_the_generic_suites_get_vanilla_and_query_order(self):
        key, secret = "AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY"
        h = {"Host": "example.amazonaws.com", "X-Amz-Date": "20150830T123600Z"}
        auth = s3.authorization("GET", "https://example.amazonaws.com/", h, s3.EMPTY, key, secret, "us-east-1", "service")
        self.assertEqual(auth, "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, "
                               "SignedHeaders=host;x-amz-date, "
                               "Signature=5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31")
        auth = s3.authorization("GET", "https://example.amazonaws.com/?Param2=value2&Param1=value1", h, s3.EMPTY, key,
                                secret, "us-east-1", "service")
        self.assertEqual(self.sig(auth), "b97d918cfa904a5beff61c982a1b6f458b799221646efd99d3219ec94cdf2500")


# ---- a pretend S3 server -------------------------------------------------------------------------------------------------
class PretendS3(BaseHTTPRequestHandler):
    """Path-style S3 as far as the adapter uses it: PUT with If-None-Match: * (atomic under a lock: 412 when the key
    exists), GET object, ListObjectsV2 in pages of PAGE keys. Every request's signature is checked with the secret."""
    objects, lock, seen, PAGE, IGNORE_CONDITION = {}, threading.Lock(), [], 2, False
    # an Object Lock bucket, as AWS S3 has it (live test on AWS, 2026-12-16): a PUT without Content-MD5 or an
    # x-amz-checksum- header is refused (400 InvalidRequest), and a Content-MD5 that is not the body's too (BadDigest)
    OBJECT_LOCK = True
    SECRET = "pretend-secret"

    def _check_signature(self, body):
        auth = self.headers.get("Authorization", "")
        signed = auth.split("SignedHeaders=", 1)[1].split(",", 1)[0].split(";")
        headers = {n: self.headers.get(n) for n in signed}
        digest = self.headers.get("x-amz-content-sha256")
        assert digest == hashlib.sha256(body).hexdigest(), "the payload hash is not the body's"
        want = s3.authorization(self.command, f"http://{self.headers['host']}{self.path}", headers, digest,
                                "pretend-access", self.SECRET, "us-east-1")
        return want == auth

    def _answer(self, code, body=b"", kind="application/xml"):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_PUT(self):
        body = self.rfile.read(int(self.headers.get("content-length") or 0))
        PretendS3.seen.append(("PUT", self.path, dict(self.headers)))
        if not self._check_signature(body):
            return self._answer(403, b"<Error><Code>SignatureDoesNotMatch</Code></Error>")
        md5 = self.headers.get("Content-MD5")
        if PretendS3.OBJECT_LOCK and not md5 and not any(h.lower().startswith("x-amz-checksum-") for h in self.headers):
            return self._answer(400, b"<Error><Code>InvalidRequest</Code><Message>Content-MD5 OR x-amz-checksum- HTTP "
                                     b"header is required for Put Object requests with Object Lock parameters</Message></Error>")
        if md5 and md5 != base64.b64encode(hashlib.md5(body).digest()).decode():
            return self._answer(400, b"<Error><Code>BadDigest</Code></Error>")
        key = urllib.parse.unquote(self.path.split("?", 1)[0])
        with PretendS3.lock:
            if self.headers.get("If-None-Match") == "*" and key in PretendS3.objects and not PretendS3.IGNORE_CONDITION:
                return self._answer(412, b"<Error><Code>PreconditionFailed</Code></Error>")
            PretendS3.objects[key] = body
        self._answer(200)

    def do_GET(self):
        PretendS3.seen.append(("GET", self.path, dict(self.headers)))
        if not self._check_signature(b""):
            return self._answer(403, b"<Error><Code>SignatureDoesNotMatch</Code></Error>")
        path, _, query = self.path.partition("?")
        q = dict(urllib.parse.parse_qsl(query))
        if q.get("list-type") == "2":
            bucket = path.strip("/")
            keys = sorted(k[len(bucket) + 2:] for k in PretendS3.objects if k.startswith(f"/{bucket}/"))
            keys = [k for k in keys if k.startswith(q.get("prefix", ""))]
            start = int(q.get("continuation-token") or 0)
            page = keys[start:start + PretendS3.PAGE]
            more = start + PretendS3.PAGE < len(keys)
            xml = ('<?xml version="1.0" encoding="UTF-8"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                   + "".join(f"<Contents><Key>{escape(k)}</Key></Contents>" for k in page)
                   + f"<IsTruncated>{'true' if more else 'false'}</IsTruncated>"
                   + (f"<NextContinuationToken>{start + PretendS3.PAGE}</NextContinuationToken>" if more else "")
                   + "</ListBucketResult>")
            return self._answer(200, xml.encode())
        key = urllib.parse.unquote(path)
        if key not in PretendS3.objects:
            return self._answer(404, b"<Error><Code>NoSuchKey</Code></Error>")
        self._answer(200, PretendS3.objects[key], "application/octet-stream")

    def log_message(self, *a):
        pass


class S3StoreTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), PretendS3)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.endpoint = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()

    def setUp(self):
        PretendS3.objects.clear()
        PretendS3.seen.clear()
        PretendS3.IGNORE_CONDITION = False
        self.env = {"AWS_ACCESS_KEY_ID": "pretend-access", "AWS_SECRET_ACCESS_KEY": PretendS3.SECRET}
        self.store = core.load("evidence_store", "s3", bucket="evidence-bucket", endpoint=self.endpoint, environ=self.env)

    def test_every_put_carries_the_bodys_md5_for_an_object_lock_bucket(self):
        self.store.put("m", "r1", {"evidence.json": "{}", "a.eval": b"\x00\x01"})
        puts = [h for method, _, h in PretendS3.seen if method == "PUT"]
        self.assertEqual(len(puts), 2)
        self.assertTrue(all("content-md5" in {k.lower() for k in h} for h in puts))  # urllib sends "Content-md5"
        self.assertIs(self.store.write_once_check(), True)  # the probe's PUTs too

    def test_it_meets_the_interface(self):
        self.assertIsInstance(self.store, core.EvidenceStore)
        self.assertEqual((self.store.name, self.store.cloud), ("s3", None))

    def test_put_list_get(self):
        ref = self.store.put("gemini-3.5-flash", "20261202T100000Z-abc", {"evidence.json": json.dumps({"ok": 1}), "a.eval": b"\x00\x01"})
        self.assertEqual(ref.uri, "s3://evidence-bucket/evidence/gemini-3.5-flash/20261202T100000Z-abc/")
        self.store.put("teams~support", "r2", {"evidence.json": "{}"})
        self.store.put("gemini-3.5-flash", "r3", {"evidence.json": "{}"})
        got = list(self.store.list())  # three pages of two keys
        self.assertEqual({(r.alias, r.run_id) for r in got},
                         {("gemini-3.5-flash", "20261202T100000Z-abc"), ("gemini-3.5-flash", "r3"), ("teams~support", "r2")})
        self.assertEqual([r.run_id for r in self.store.list("teams~support")], ["r2"])
        self.assertEqual(self.store.get(ref.uri + "a.eval"), b"\x00\x01")
        put = [h for m, _, h in PretendS3.seen if m == "PUT"][0]
        self.assertEqual(put["If-None-Match"], "*")
        self.assertTrue(put["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=pretend-access/"))
        self.assertNotIn(PretendS3.SECRET, json.dumps(PretendS3.seen))

    def test_evidence_is_never_overwritten(self):
        self.store.put("m", "r1", {"evidence.json": "{\"first\": true}"})
        with self.assertRaises(core.EvidenceExists):
            self.store.put("m", "r1", {"evidence.json": "{\"second\": true}"})
        self.assertEqual(json.loads(self.store.get("s3://evidence-bucket/evidence/m/r1/evidence.json")), {"first": True})

    def test_two_racing_writers_one_stores_the_other_is_refused(self):
        results = []

        def write(n):
            try:
                self.store.put("m", "race", {"evidence.json": json.dumps({"writer": n})})
                results.append("stored")
            except core.EvidenceExists:
                results.append("refused")

        threads = [threading.Thread(target=write, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(sorted(results), ["refused"] * 7 + ["stored"])

    def test_a_write_in_progress_elsewhere_is_refused_not_stored(self):
        def busy(method, url, body=None, headers=None, timeout=60):
            raise s3.HttpError(409, b"<Error><Code>ConditionalRequestConflict</Code></Error>")

        store = s3.S3(bucket="b", endpoint=self.endpoint, environ=self.env, http=busy)
        with self.assertRaisesRegex(core.AdapterError, "409"):
            store.put("m", "r", {"evidence.json": "{}"})

    def test_logs_are_written_locally_first_and_names_stay_in_the_bucket(self):
        self.assertTrue(Path(self.store.log_dir("m", "r1")).is_dir())
        for bad in ("s3://other-bucket/evidence/m/r1/evidence.json", "gs://evidence-bucket/evidence/x",
                    "s3://evidence-bucket/elsewhere/x", "s3://evidence-bucket/evidence/../x"):
            with self.subTest(bad), self.assertRaises(ValueError):
                self.store.get(bad)
        for alias, run in (("a/b", "r"), ("..", "r"), ("m", "")):
            with self.subTest((alias, run)), self.assertRaises(ValueError):
                self.store.put(alias, run, {"evidence.json": "{}"})

    def test_settings_name_references_never_secret_values(self):
        with self.assertRaisesRegex(ValueError, "EVIDENCE_S3_ENDPOINT"):
            s3.S3(bucket="b", environ=self.env)
        with self.assertRaisesRegex(ValueError, "credentials"):
            s3.S3(bucket="b", endpoint=self.endpoint, environ={})
        with self.assertRaisesRegex(ValueError, "EVIDENCE_BUCKET"):
            s3.S3(endpoint=self.endpoint, environ=self.env)
        import tempfile

        d = Path(tempfile.mkdtemp())
        (d / "a").write_text("from-file-access\n")
        (d / "s").write_text(PretendS3.SECRET + "\n")
        store = s3.S3(bucket="evidence-bucket", endpoint=self.endpoint, region="auto",
                      environ={"EVIDENCE_S3_ACCESS_KEY_FILE": str(d / "a"), "EVIDENCE_S3_SECRET_KEY_FILE": str(d / "s")},
                      clock=lambda: datetime(2026, 12, 2, 10, 0, tzinfo=timezone.utc))
        self.assertEqual(store._access, "from-file-access")

        seen = []
        store._http = lambda m, u, b=None, h=None, timeout=60: seen.append(h) or (200, b"")
        store.put("m", "r", {"evidence.json": "{}"})
        self.assertIn("Credential=from-file-access/20261202/auto/s3/aws4_request", seen[0]["Authorization"])
        self.assertEqual(seen[0]["x-amz-date"], "20261202T100000Z")

    def test_the_write_once_check_tells_a_store_that_ignores_the_condition(self):
        """docs/EVIDENCE-S3.md: a store that ignores If-None-Match answers 200 twice (it would replace evidence)."""
        self.assertTrue(self.store.write_once_check())
        PretendS3.IGNORE_CONDITION = True
        self.assertFalse(self.store.write_once_check())
        self.assertTrue(all(k.startswith("/evidence-bucket/evidence/.write-once-check/") for k in PretendS3.objects))
        self.assertEqual([r for r in self.store.list()], [])  # the probes are not runs


if __name__ == "__main__":
    unittest.main()
