"""The Azure edition's words: the door writes them to CAPTURE_FILE, never its console (which Container Apps sends to Log
Analytics), and the shipper moves them into each team's own Blob container, at least once, never to another team's."""
import datetime
import json
import os
import sys
import tempfile
import unittest
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from onedoorai.adapters._aws import HttpError  # noqa: E402
from onedoorai.words import Shipper  # noqa: E402
from test_azure_adapters import Tokens  # noqa: E402
from test_words_router import _capture  # noqa: E402

DAY = datetime.datetime(2026, 12, 20, 9, 0, tzinfo=datetime.timezone.utc)


class PretendWords:
    """Containers words-<team> holding append blobs; a team without a container is refused as Blob Storage does."""

    def __init__(self, teams=("support",)):
        self.blobs, self.containers, self.down = {}, {f"words-{t}" for t in teams}, False

    def __call__(self, method, url, body=None, headers=None, timeout=60):
        assert headers["authorization"] == "Bearer tok-storage"
        if self.down:
            raise HttpError(503, b"<Error><Code>ServerBusy</Code></Error>")
        parts = urllib.parse.urlsplit(url)
        container, name = parts.path.lstrip("/").split("/", 1)
        if container not in self.containers:
            raise HttpError(404, b"<Error><Code>ContainerNotFound</Code></Error>")
        key = f"{container}/{urllib.parse.unquote(name)}"
        if parts.query == "comp=appendblock":
            assert key in self.blobs, "append before the blob was made"
            self.blobs[key] += body
            return 201, b""
        assert headers["x-ms-blob-type"] == "AppendBlob"
        if key in self.blobs:
            raise HttpError(409, b"<Error><Code>BlobAlreadyExists</Code></Error>")
        self.blobs[key] = b""
        return 201, b""


class DoorTest(unittest.TestCase):
    def test_with_a_capture_file_the_words_go_there_and_never_to_the_console(self):
        capture = _capture()
        path = os.path.join(tempfile.mkdtemp(), "words.jsonl")
        c = capture.Capture(path=path)
        import io
        from contextlib import redirect_stdout
        out = io.StringIO()
        with redirect_stdout(out):
            c.write("support", "call-1", "question", "my card is 4111")
            c.write("support", "call-1", "answer", "noted")
        self.assertEqual(out.getvalue(), "")
        lines = [json.loads(x) for x in open(path, encoding="utf-8")]
        self.assertEqual([(x["team"], x["direction"]) for x in lines], [("support", "question"), ("support", "answer")])

    def test_without_one_the_words_go_to_the_console_as_before(self):
        capture = _capture()
        import io
        from contextlib import redirect_stdout
        out = io.StringIO()
        with redirect_stdout(out):
            capture.Capture(path="").write("support", "c", "question", "hi")
        self.assertEqual(json.loads(out.getvalue())["message"], "llm words")


class ShipperTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "words.jsonl")
        self.store = PretendWords()
        self.s = Shipper(account="odwords", path=self.path, tokens=Tokens(), http=self.store, clock=lambda: DAY,
                         replica="door-abc", environ={})

    def write(self, *lines):
        with open(self.path, "a", encoding="utf-8") as f:
            for team, text in lines:
                f.write(json.dumps({"message": "llm words", "team": team, "text": text}) + "\n")

    def test_lines_go_to_the_teams_own_container_one_blob_per_day_and_replica(self):
        self.write(("support", "q1"), ("support", "a1"))
        self.assertEqual(self.s.once(), 2)
        blob = self.store.blobs["words-support/2026/12/20/door-abc.jsonl"]
        self.assertEqual([json.loads(x)["text"] for x in blob.decode().splitlines()], ["q1", "a1"])
        self.write(("support", "q2"))
        self.s.once()
        self.assertEqual(len(self.store.blobs["words-support/2026/12/20/door-abc.jsonl"].decode().splitlines()), 3)
        self.assertFalse(os.path.exists(self.path) or os.path.exists(self.path + ".ship"))
        self.assertEqual(self.s.once(), 0)  # nothing to send

    def test_when_storage_is_down_nothing_is_lost_and_it_is_sent_next_time(self):
        self.write(("support", "q1"))
        self.store.down = True
        with self.assertRaises(Exception):
            self.s.once()
        self.write(("support", "q2"))  # a new file meanwhile
        self.store.down = False
        self.s.once()  # the left file first
        self.s.once()
        texts = [json.loads(x)["text"] for x in self.store.blobs["words-support/2026/12/20/door-abc.jsonl"].decode().splitlines()]
        self.assertEqual(texts, ["q1", "q2"])

    def test_a_team_without_a_container_or_a_bad_line_is_dropped_never_sent_elsewhere(self):
        self.write(("research", "secret"), ("support", "q1"), ("../x", "bad"))
        with open(self.path, "a", encoding="utf-8") as f:
            f.write("not json\n")
        self.s.once()
        self.assertEqual(list(self.store.blobs), ["words-support/2026/12/20/door-abc.jsonl"])
        self.assertEqual(self.s.dropped, 3)


if __name__ == "__main__":
    unittest.main()
