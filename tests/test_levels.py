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
        init = self.root / "src" / "onedoorai" / "__init__.py"  # no package version: checks follow the records
        init.write_text("".join(l for l in init.read_text(encoding="utf-8").splitlines(True) if not l.startswith("__version__")), encoding="utf-8")
        for p in levels.files(self.root):  # a fresh copy: no live records yet, whatever this repository has recorded
            levels.write(p, {"level": "community", "records": []})

    def results(self, result="pass", **extra):
        return {"live": True, "release": "1.1.3", "date": "2026-12-15", "region": "europe-west1", "run": "https://example.com/run/1",
                "adapters": [{"kind": "guardrail", "name": "model-armor", "test": "live/test_model_armor.py", "result": result}], **extra}

    def level(self):
        return levels.read(self.root / "adapters" / "guardrail" / "model-armor" / "level.yaml")

    def test_the_files_here_are_consistent(self):
        self.assertEqual(levels.check(root=ROOT), [])

    def test_the_plain_check_reads_the_package_version(self):
        # 1.1.7: without --release, levels are checked for the package's own version, as the publish workflow checks them
        levels.record(self.results(), root=self.root)                       # a pass for 1.1.3: Certified
        init = self.root / "src" / "onedoorai" / "__init__.py"
        init.write_text(init.read_text(encoding="utf-8") + '__version__ = "1.1.4"' + chr(10), encoding="utf-8")
        self.assertTrue(any("says 'certified', its records show 'tested' for 1.1.4" in p for p in levels.check(root=self.root)))
        self.assertEqual([p for p in levels.check(root=self.root) if "model-armor" in p],
                         [p for p in levels.check(release="v1.1.4", root=self.root) if "model-armor" in p])

    def test_a_live_pass_certifies_that_release_only(self):
        levels.record(self.results(), root=self.root)
        self.assertEqual(self.level()["level"], "certified")
        self.assertEqual(levels.check(root=self.root), [])
        self.assertEqual(levels.check("1.1.3", root=self.root), [])
        self.assertTrue(levels.check("1.1.4", root=self.root))  # the next release has no live pass yet: not Certified

    def test_an_unchanged_adapter_is_carried_forward_and_a_changed_one_is_not(self):
        levels.record(self.results(), root=self.root)                        # model-armor: a live pass for 1.1.3
        src = levels.source(self.root / "adapters" / "guardrail" / "model-armor" / "level.yaml", self.root)
        same = src.read_bytes()
        done, kept = levels.carry("1.1.3", "1.1.4", root=self.root, show=lambda rel, release: same, today="2026-12-17")
        self.assertEqual([p.parent.name for p in done], ["model-armor"])
        self.assertEqual(self.level()["level"], "certified")
        self.assertEqual(levels.check("1.1.4", root=self.root), [])
        self.assertIn("| guardrail | `model-armor` | Certified | 1.1.4 |", levels.table(self.root))  # level and release
        src.write_bytes(same + b"# changed" + bytes([10]))                  # the adapter changes after it was carried
        problems = levels.check("1.1.4", root=self.root)
        self.assertTrue(any("changed after it was carried forward" in p for p in problems))
        self.assertTrue(any("records show 'tested' for 1.1.4" in p for p in problems))

    def test_a_changed_adapter_needs_a_live_pass_for_the_new_release_only(self):
        # 1.1.9: a carry for an older release stays true when the code changes later; a live pass replaces the carry
        levels.record(self.results(), root=self.root)                        # a live pass for 1.1.3
        src = levels.source(self.root / "adapters" / "guardrail" / "model-armor" / "level.yaml", self.root)
        same = src.read_bytes()
        levels.carry("1.1.3", "1.1.4", root=self.root, show=lambda rel, release: same, today="2026-12-17")
        levels.carry("1.1.3", "1.1.5", root=self.root, show=lambda rel, release: same, today="2026-12-18")
        src.write_bytes(same + b"# changed" + bytes([10]))                  # changed after both carries
        self.assertTrue(any("changed after it was carried forward" in p for p in levels.check("1.1.5", root=self.root)))
        levels.record(self.results(release="1.1.5"), root=self.root)        # the new code passes live for 1.1.5
        records = self.level()["records"]
        self.assertEqual([r["release"] for r in records if r.get("carried_from")], ["1.1.4"])
        self.assertEqual([p for p in levels.check("1.1.5", root=self.root) if "model-armor" in p], [])

    def test_without_from_each_adapter_is_carried_from_its_own_last_live_pass(self):
        levels.record(self.results(), root=self.root)                        # last live pass 1.1.3
        asked = []
        done, _ = levels.carry(None, "1.1.5", root=self.root, show=lambda rel, release: asked.append(release) or
                               levels.source(self.root / "adapters" / "guardrail" / "model-armor" / "level.yaml", self.root).read_bytes(),
                               today="2026-12-17")
        self.assertEqual(asked, ["1.1.3"])                                   # compared with v1.1.3, its own release
        self.assertEqual(self.level()["records"][-1]["carried_from"], "1.1.3")
        self.assertEqual(levels.check("1.1.5", root=self.root), [])

    def test_an_adapter_changed_since_the_tag_is_not_carried(self):
        levels.record(self.results(), root=self.root)
        done, kept = levels.carry("1.1.3", "1.1.4", root=self.root, show=lambda rel, release: b"older code", today="2026-12-17")
        self.assertEqual(done, [])
        self.assertEqual([p.parent.name for p in kept], ["model-armor"])
        self.assertTrue(levels.check("1.1.4", root=self.root))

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
        self.assertIn("| guardrail | `model-armor` | Certified | 1.1.3 |", readme.read_text(encoding="utf-8"))

    def test_a_hand_written_certified_is_caught(self):
        path = self.root / "adapters" / "guardrail" / "model-armor" / "level.yaml"
        path.write_text(path.read_text().replace("level: community", "level: certified"))
        self.assertIn("says 'certified'", levels.check(root=self.root)[0])


    # ---- 1.1.6 (D9, requirement B) ------------------------------------------------------------------------------------
    def results116(self, **adapter):
        a = {"kind": "identity", "name": "oidc", "test": "live/checks/oidc.py", "result": "pass", "mode": "live",
             "edition": "open", "against": "keycloak-26.4", **adapter}
        return {"live": True, "release": "1.1.6", "date": "2026-12-20", "region": "europe-west2", "run": "live 1.1.6",
                "adapters": [a]}

    def oidc(self):
        return levels.read(self.root / "adapters" / "identity" / "oidc" / "level.yaml")

    def test_a_simulated_entry_is_refused_and_nothing_is_written(self):
        mixed = self.results116()
        mixed["adapters"] = [dict(mixed["adapters"][0], kind="guardrail", name="model-armor", against=None),
                             dict(mixed["adapters"][0], mode="simulated")]
        with self.assertRaises(ValueError) as e:
            levels.record(mixed, root=self.root)
        self.assertIn("simulated", str(e.exception))
        self.assertEqual((self.level()["records"], self.oidc()["records"]), ([], []))  # the live entry was not written either

    def test_from_1_1_6_an_entry_without_mode_is_refused_and_older_files_record_as_before(self):
        with self.assertRaises(ValueError):
            levels.record(self.results116(mode=None), root=self.root)
        levels.record(self.results(), root=self.root)  # 1.1.3, no mode: as before
        self.assertEqual(self.level()["level"], "certified")

    def test_oidc_and_vllm_need_against(self):
        for kind, name in (("identity", "oidc"), ("model_provider", "vllm")):
            with self.subTest(name), self.assertRaises(ValueError):
                levels.record(self.results116(kind=kind, name=name, against=""), root=self.root)

    def test_oidc_passed_against_keycloak_is_certified_and_its_record_says_against_what(self):
        levels.record(self.results116(), root=self.root)
        self.assertEqual(self.oidc()["level"], "certified")
        self.assertEqual(self.oidc()["records"][-1]["against"], "keycloak-26.4")
        self.assertIn("| identity | `oidc` | Certified | 1.1.6 |", levels.table(self.root))  # `against` stays in the record

    def test_release_1_1_6_needs_oidc_certified(self):
        problems = levels.check("v1.1.6", root=self.root)
        self.assertTrue(any("relies on identity/oidc" in p for p in problems), problems)
        self.assertFalse(any("relies on" in p for p in levels.check("v1.1.5", root=self.root)))
        levels.record(self.results116(), root=self.root)
        self.assertFalse(any("relies on" in p for p in levels.check("v1.1.6", root=self.root)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
