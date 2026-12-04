"""The admin record, without LiteLLM or Google Cloud: python -m unittest discover -s tests"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from onedoorai.audit import record, scrub  # noqa: E402


class AuditTest(unittest.TestCase):
    def test_no_secret_is_written(self):
        got = scrub({"models": [{"litellm_params": {"api_key": "sk-x", "model": "m"}}], "token": "abc", "key": None})
        self.assertEqual(got, {"key": None, "models": [{"litellm_params": {"api_key": "(hidden)", "model": "m"}}], "token": "(hidden)"})

    def test_each_record_carries_the_one_before(self):
        a = record({"teams": [1]}, None, "d1")
        b = record({"teams": [1]}, a["digest"], "d2")
        c = record({"teams": [2]}, a["digest"], "d2")
        self.assertEqual(b["previous"], a["digest"])
        self.assertNotEqual(b["digest"], a["digest"])  # the same settings still chain
        self.assertNotEqual(b["digest"], c["digest"])  # another history gives another fingerprint


class AuditToAStoreTest(unittest.TestCase):
    """1.1.5, the open edition: the record in an evidence store adapter, chained, write-once."""

    class Admin:
        def __init__(self, teams):
            self.t = teams

        def call(self, method, path, body=None):
            return {"data": [{"model_name": "orders-local", "litellm_params": {"api_key": "sk-x"}}]} if path == "/model/info" else self.t

        def keys(self, team_id):
            return {"orders-1": {"key_alias": "orders-1", "token": "hash", "models": ["orders-local"]}}

    def test_records_chain_in_the_store_and_are_never_replaced(self):
        import json
        import shutil
        import tempfile

        from onedoorai.adapters.evidence_store.files import Files
        from onedoorai.audit import to_store
        from onedoorai.core.adapters import EvidenceExists

        d = Path(tempfile.mkdtemp())
        try:
            store = Files(root=str(d / "evidence"))
            first = to_store(store, self.Admin([{"team_alias": "orders", "team_id": "id"}]), now="2026-12-02T100000Z")
            second = to_store(store, self.Admin([{"team_alias": "orders", "team_id": "id"}]), now="2026-12-03T100000Z")
            self.assertEqual((first["previous"], first["changed"]), (None, True))
            self.assertEqual((second["previous"], second["changed"]), (first["digest"], False))
            saved = json.loads(store.get(store.uri("audit", "2026-12-03T100000Z", "record.json")))
            self.assertEqual(saved["digest"], second["digest"])
            self.assertNotIn("sk-x", json.dumps(saved))
            with self.assertRaises(EvidenceExists):
                to_store(store, self.Admin([]), now="2026-12-03T100000Z")
            # 1.1.7 (F8): the key desk writes its events beside the records; "keydesk-..." sorts after every date,
            # and the next record must still chain to the last record, not to an event
            store.put("audit", "keydesk-20261203T110000Z-ab12cd34", {"event.json": b'{"message": "keydesk"}'})
            third = to_store(store, self.Admin([{"team_alias": "orders", "team_id": "id"}]), now="2026-12-04T100000Z")
            self.assertEqual(third["previous"], second["digest"])
        finally:
            for p in d.rglob("*"):
                try:
                    p.chmod(0o755 if p.is_dir() else 0o644)
                except OSError:
                    pass
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
