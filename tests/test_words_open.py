"""The open edition's kept words (onedoorai.words_open): each team's own bucket on SeaweedFS, written once, deleted after
its capture.days, readable by its named readers only; nothing for a team that does not keep its words."""
import datetime
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from onedoorai.adapters._aws import HttpError  # noqa: E402
from onedoorai.words_open import S3Client, S3Shipper, access, keep, read, slug  # noqa: E402

NOW = datetime.datetime(2026, 12, 20, 9, 0, 0, 123456, tzinfo=datetime.timezone.utc)


class PretendStore:
    """Path-style S3 as SeaweedFS answers it: buckets of objects with their time, conditional PUT, ListObjectsV2."""

    def __init__(self, buckets=("words-support",)):
        self.objects = {b: {} for b in buckets}
        self.calls = []

    def __call__(self, method, url, body=None, headers=None, timeout=60):
        assert headers["Authorization"].startswith("AWS4-HMAC-SHA256 Credential=AK/")
        u = urllib.parse.urlsplit(url)
        parts = u.path.lstrip("/").split("/", 1)
        bucket, key = parts[0], urllib.parse.unquote(parts[1]) if len(parts) > 1 else ""
        self.calls.append((method, bucket, key))
        if not bucket:
            names = "".join(f"<Bucket><Name>{b}</Name></Bucket>" for b in self.objects)
            return 200, f"<ListAllMyBucketsResult><Buckets>{names}</Buckets></ListAllMyBucketsResult>".encode()
        if method == "PUT" and not key:
            self.objects.setdefault(bucket, {})
            return 200, b""
        if bucket not in self.objects:
            raise HttpError(404, b"<Error><Code>NoSuchBucket</Code></Error>")
        if method == "HEAD":
            return 200, b""
        if method == "PUT":
            assert headers["If-None-Match"] == "*" and headers["Content-MD5"]
            if key in self.objects[bucket]:
                raise HttpError(412, b"<Error><Code>PreconditionFailed</Code></Error>")
            self.objects[bucket][key] = (body, NOW)
            return 200, b""
        if method == "DELETE":
            self.objects[bucket].pop(key, None)
            return 204, b""
        if method == "GET" and key:
            return 200, self.objects[bucket][key][0]
        q = urllib.parse.parse_qs(u.query)
        prefix = q.get("prefix", [""])[0]
        items = "".join(f"<Contents><Key>{k}</Key><LastModified>{w:%Y-%m-%dT%H:%M:%S.000Z}</LastModified></Contents>"
                        for k, (_, w) in sorted(self.objects[bucket].items()) if k.startswith(prefix))
        return 200, f'<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">{items}<IsTruncated>false</IsTruncated></ListBucketResult>'.encode()


def client(store):
    return S3Client("http://seaweedfs:8333", "AK", "SK", http=store, clock=lambda: NOW)


def line(team, text):
    return json.dumps({"message": "llm words", "team": team, "call_id": "c1", "direction": "question", "text": text})


class ShipperTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "words.jsonl")
        self.store = PretendStore()
        self.shipper = S3Shipper(client=client(self.store), path=self.path, clock=lambda: NOW, replica="r1")

    def test_lines_go_to_the_teams_own_bucket_once(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(line("support", "hello") + "\n" + line("support", "again") + "\n")
        self.assertEqual(self.shipper.once(), 2)
        [(key, (body, _))] = self.store.objects["words-support"].items()
        self.assertEqual(key, "2026/12/20/r1-090000123456.jsonl")
        self.assertEqual(body.decode().count("llm words"), 2)
        self.assertFalse(os.path.exists(self.path) or os.path.exists(self.path + ".ship"))

    def test_a_team_without_a_bucket_is_dropped_never_sent_elsewhere(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(line("orders", "secret") + "\n" + line("support", "hi") + "\n")
        self.shipper.once()
        self.assertEqual(self.shipper.dropped, 1)
        self.assertEqual(set(self.store.objects), {"words-support"})
        self.assertNotIn(b"secret", b"".join(b for b, _ in self.store.objects["words-support"].values()))

    def test_a_team_the_shipper_may_not_write_to_is_dropped_and_named(self):
        # SeaweedFS answers 403 before it looks for the bucket (live test 2026-12-20): one such team must not stop
        # the others' words
        real = self.store

        def refuse_orders(method, url, body=None, headers=None, timeout=60):
            if "/words-orders/" in url:
                raise HttpError(403, b"<Error><Code>AccessDenied</Code></Error>")
            return real(method, url, body, headers, timeout)
        self.shipper.client._http = refuse_orders
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(line("orders", "x") + "\n" + line("support", "hi") + "\n")
        self.shipper.once()
        self.assertEqual((self.shipper.dropped, self.shipper.dropped_teams), (1, {"orders"}))
        self.assertEqual(len(self.store.objects["words-support"]), 1)

    def test_the_file_stays_when_the_store_is_down(self):
        with open(self.path, "w", encoding="utf-8") as f:
            f.write(line("support", "hello") + "\n")

        def down(*a, **k):
            raise HttpError(503, b"<Error><Code>ServiceUnavailable</Code></Error>")
        self.shipper.client._http = down
        with self.assertRaises(HttpError):
            self.shipper.once()
        self.assertTrue(os.path.exists(self.path + ".ship"))


class KeepTest(unittest.TestCase):
    def spec(self, teams, readers=None):
        path = os.path.join(tempfile.mkdtemp(), "words.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"teams": teams, "readers": readers or {}}, f)
        return path

    def test_makes_buckets_deletes_old_and_reports_strays(self):
        store = PretendStore(buckets=("words-support", "words-gone"))
        store.objects["words-support"] = {"old.jsonl": (b"x", NOW - datetime.timedelta(days=31)),
                                          "new.jsonl": (b"y", NOW - datetime.timedelta(days=2))}
        out = []
        keep(self.spec({"support": {"days": 30}, "orders": {"days": 7}}), client(store), apply=True, now=NOW, out=out.append)
        self.assertEqual(set(store.objects["words-support"]), {"new.jsonl"})
        self.assertIn("words-orders", store.objects)
        self.assertIn("words-gone", store.objects)  # never deleted, only reported
        got = [json.loads(o) for o in out]
        self.assertIn({"message": "words kept", "team": "support", "bucket": "words-support", "days": 30, "made": False,
                       "deleted": 1}, got)
        self.assertEqual([g["bucket"] for g in got if g["message"] == "words bucket not in the settings"], ["words-gone"])

    def test_without_apply_nothing_changes(self):
        store = PretendStore()
        store.objects["words-support"] = {"old.jsonl": (b"x", NOW - datetime.timedelta(days=31))}
        keep(self.spec({"support": {"days": 30}, "orders": {"days": 7}}), client(store), apply=False, now=NOW, out=lambda s: None)
        self.assertEqual(set(store.objects), {"words-support"})
        self.assertEqual(set(store.objects["words-support"]), {"old.jsonl"})

    def test_no_words_file_is_not_a_failure(self):
        out = []
        self.assertEqual(keep("/nowhere/words.json", client(PretendStore()), apply=True, out=out.append), 0)
        self.assertIn("no words.json", out[0])


class AccessTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.config = os.path.join(self.dir, "seaweedfs-s3.json")
        with open(self.config, "w", encoding="utf-8") as f:
            json.dump({"identities": [{"name": "evidence", "actions": ["Admin"]}, {"name": "words-reader-old", "actions": []}]}, f)
        self.spec = os.path.join(self.dir, "words.json")
        with open(self.spec, "w", encoding="utf-8") as f:
            json.dump({"teams": {"support": {"days": 30}, "orders": {"days": 7}},
                       "readers": {"user:lead@example.com": ["support"], "user:both@example.com": ["orders", "support"]}}, f)

    def ids(self):
        with open(self.config, encoding="utf-8") as f:
            return {i["name"]: i for i in json.load(f)["identities"]}

    def test_the_shipper_writes_only_and_each_reader_reads_its_teams_only(self):
        access(self.spec, self.config, self.dir, out=lambda s: None)
        ids = self.ids()
        self.assertEqual(set(ids), {"evidence", "words-shipper", "words-reader-user-lead-example-com",
                                    "words-reader-user-both-example-com"})
        self.assertEqual(ids["words-shipper"]["actions"], ["Write:words-orders", "Write:words-support"])
        self.assertEqual(ids["words-reader-user-lead-example-com"]["actions"], ["Read:words-support", "List:words-support"])
        self.assertEqual(ids["evidence"], {"name": "evidence", "actions": ["Admin"]})
        with open(os.path.join(self.dir, "words-readers", "user-lead-example-com.json"), encoding="utf-8") as f:
            k = json.load(f)
        self.assertEqual(k["teams"], ["support"])
        self.assertEqual(ids["words-reader-user-lead-example-com"]["credentials"][0]["accessKey"], k["access_key"])

    def test_keys_are_kept_and_readers_no_longer_named_are_removed(self):
        access(self.spec, self.config, self.dir, out=lambda s: None)
        before = self.ids()["words-shipper"]["credentials"]
        lead = self.ids()["words-reader-user-lead-example-com"]["credentials"]
        with open(self.spec, "w", encoding="utf-8") as f:
            json.dump({"teams": {"support": {"days": 30}}, "readers": {"user:lead@example.com": ["support"]}}, f)
        access(self.spec, self.config, self.dir, out=lambda s: None)
        ids = self.ids()
        self.assertEqual(ids["words-shipper"]["credentials"], before)
        self.assertEqual(ids["words-reader-user-lead-example-com"]["credentials"], lead)
        self.assertNotIn("words-reader-user-both-example-com", ids)
        self.assertEqual(os.listdir(os.path.join(self.dir, "words-readers")), ["user-lead-example-com.json"])

    def test_no_capture_no_words_identities(self):
        with open(self.spec, "w", encoding="utf-8") as f:
            json.dump({"teams": {}, "readers": {}}, f)
        access(self.spec, self.config, self.dir, out=lambda s: None)
        self.assertEqual(set(self.ids()), {"evidence"})

    def test_slug(self):
        self.assertEqual(slug("group:Support-Leads@example.com"), "group-support-leads-example-com")


class ReadTest(unittest.TestCase):
    def test_one_day_in_time_order(self):
        store = PretendStore()
        store.objects["words-support"] = {"2026/12/20/r2-090000000000.jsonl": (b"second\n", NOW),
                                          "2026/12/20/r1-080000000000.jsonl": (b"first\n", NOW),
                                          "2026/12/19/r1-080000000000.jsonl": (b"yesterday\n", NOW)}
        key = os.path.join(tempfile.mkdtemp(), "reader.json")
        with open(key, "w", encoding="utf-8") as f:
            json.dump({"access_key": "AK", "secret_key": "SK", "endpoint": "http://seaweedfs:8333"}, f)
        out = io.StringIO()
        read(key, "support", "2026-12-20", client=client(store), out=out)
        self.assertEqual(out.getvalue(), "first\nsecond\n")


class CaptureTeamsFileTest(unittest.TestCase):
    def test_the_file_wins_over_the_variable(self):
        try:
            from onedoorai.litellm.capture import _teams
        except ImportError:
            self.skipTest("litellm not installed")
        path = os.path.join(tempfile.mkdtemp(), "capture.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(["support"], f)
        self.assertEqual(_teams({"CAPTURE_TEAMS_FILE": path, "CAPTURE_TEAMS": '["orders"]'}), {"support"})
        self.assertEqual(_teams({"CAPTURE_TEAMS_FILE": "/nowhere.json", "CAPTURE_TEAMS": '["orders"]'}), {"orders"})
        self.assertEqual(_teams({}), set())


if __name__ == "__main__":
    unittest.main()
