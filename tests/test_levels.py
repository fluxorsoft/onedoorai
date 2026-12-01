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
        for p in levels.files(self.root):  # a fresh copy: no live records yet, whatever this repository has recorded
            levels.write(p, {"level": "community", "records": []})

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

    def test_recording_the_same_results_again_adds_nothing(self):
        levels.record(self.results(), root=self.root)
        grown = self.results()
        grown["adapters"] = grown["adapters"] + [{"kind": "model_provider", "name": "vertex", "test": "live/test_vertex.py",
                                                  "result": "pass", "run": "a later run", "region": "eu"}]
        done = levels.record(grown, root=self.root)
        self.assertEqual([p.parent.name for p in done], ["vertex"])
        self.assertEqual(len(self.level()["records"]), 1)
        vertex = levels.read(self.root / "adapters" / "model_provider" / "vertex" / "level.yaml")["records"][-1]
        self.assertEqual((vertex["run"], vertex["region"]), ("a later run", "eu"))

    def test_the_readme_table_follows_the_level_files(self):
        readme = self.root / "README.md"
        readme.write_text(f"# x\n\n{levels.START}\n{levels.END}\n", encoding="utf-8")
        self.assertIn("README.md", levels.check(root=self.root)[0])  # an empty table is out of date
        readme.write_text(levels.readme_with_table(readme.read_text(encoding="utf-8"), self.root), encoding="utf-8")
        self.assertEqual(levels.check(root=self.root), [])
        self.assertIn("| model_provider | `vertex` |", readme.read_text(encoding="utf-8"))
        levels.record(self.results(), root=self.root)
        self.assertIn("README.md", levels.check(root=self.root)[0])  # a new record: the table must be written again
        readme.write_text(levels.readme_with_table(readme.read_text(encoding="utf-8"), self.root), encoding="utf-8")
        self.assertEqual(levels.check(root=self.root), [])
        self.assertIn("| guardrail | `model-armor` | Certified | 1.1.3 (2026-12-15) |", readme.read_text(encoding="utf-8"))

    def test_a_hand_written_certified_is_caught(self):
        path = self.root / "adapters" / "guardrail" / "model-armor" / "level.yaml"
        path.write_text(path.read_text().replace("level: community", "level: certified"))
        self.assertIn("says 'certified'", levels.check(root=self.root)[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
