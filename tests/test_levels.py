"""Adapter levels (scripts/levels.py): only a live run's results add a record; nothing is Certified without a pass for
that release."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
try:
    import yaml  # noqa: F401
    import levels
except ImportError:
    levels = None


@unittest.skipIf(levels is None, "pyyaml is not installed")
class LevelsTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        shutil.copytree(ROOT / "adapters", self.root / "adapters")
        shutil.copytree(ROOT / "src", self.root / "src")

    def results(self, result="pass", **extra):
        return {"live": True, "release": "1.1.3", "date": "2026-12-15", "region": "europe-west1", "run": "https://example.com/run/1",
                "adapters": [{"kind": "guardrail", "name": "model-armor", "test": "live/test_model_armor.py", "result": result}], **extra}

    def level(self):
        return levels.read(self.root / "adapters" / "guardrail" / "model-armor" / "level.yaml")

    def test_the_files_here_are_consistent(self):
        self.assertEqual(levels.check(root=ROOT), [])

    def test_a_live_pass_certifies_that_release_only(self):
        levels.record(self.results(), root=self.root)
        self.assertEqual(self.level()["level"], "certified")
        self.assertEqual(levels.check(root=self.root), [])
        self.assertEqual(levels.check("1.1.3", root=self.root), [])
        self.assertTrue(levels.check("1.1.4", root=self.root))  # the next release has no live pass yet: not Certified

    def test_a_failed_live_test_removes_the_mark_for_that_release(self):
        levels.record(self.results(), root=self.root)
        levels.record(self.results("fail"), root=self.root)
        self.assertEqual(self.level()["level"], "tested")

    def test_only_a_live_runs_results_are_recorded(self):
        for bad in ({**self.results(), "live": False}, {**self.results(), "run": ""}, self.results("maybe")):
            with self.assertRaises(ValueError):
                levels.record(bad, root=self.root)
        self.assertEqual(self.level()["records"], [])

    def test_a_hand_written_certified_is_caught(self):
        path = self.root / "adapters" / "guardrail" / "model-armor" / "level.yaml"
        path.write_text(path.read_text().replace("level: community", "level: certified"))
        self.assertIn("says 'certified'", levels.check(root=self.root)[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
