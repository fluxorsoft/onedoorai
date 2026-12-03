"""1.1.6 (D9): live/run.py chooses checks by edition and group, says mode on every entry, and writes one results file
per release and edition (added to, never overwritten)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "live"))

import run  # noqa: E402


def fake(name, editions, group, adapter, ok):
    return (name, editions, group, adapter, "fake", lambda: ok)


CHECKS = [fake("a1", ("open",), "guardrails", ("guardrail", "rules"), True),
          fake("v1", ("open",), "model routing", ("model_provider", "vllm"), True),
          fake("v2", ("open",), "usage and cost", ("model_provider", "vllm"), False),
          fake("g1", ("google",), "authentication", ("identity", "google"), True),
          fake("iso", ("open", "google"), "team isolation", None, True)]


class ChosenTest(unittest.TestCase):
    def test_by_edition_group_and_name(self):
        self.assertEqual([c[0] for c in run.chosen("open", checks=CHECKS)], ["a1", "v1", "v2", "iso"])
        self.assertEqual([c[0] for c in run.chosen("google", checks=CHECKS)], ["g1", "iso"])
        self.assertEqual([c[0] for c in run.chosen("open", ["guardrails", "v2"], checks=CHECKS)], ["a1", "v2"])
        with self.assertRaises(ValueError):
            run.chosen("open", ["no such"], checks=CHECKS)

    def test_every_real_check_has_a_known_group_and_edition(self):
        for c in run.CHECKS:
            self.assertIn(c[2], run.GROUPS, c[0])
            self.assertTrue(set(c[1]) <= set(run.EDITIONS), c[0])
            self.assertTrue((ROOT / "live" / "checks" / f"{c[4]}.py").exists(), c[0])

    def test_the_fallback_runs_only_when_named(self):
        self.assertNotIn("vllm-fallback", [c[0] for c in run.chosen("open")])
        self.assertEqual([c[0] for c in run.chosen("open", ["vllm-fallback"])], ["vllm-fallback"])


class WriterTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.env = {"LIVE_RELEASE": "1.1.6", "LIVE_RUN": "a test run", "LIVE_REGION": "eu", "LIVE_AGAINST": "vllm-0.34.0-cpu",
                    "LIVE_RESULTS_DIR": str(self.dir)}

    def main(self, *args, checks=CHECKS, env=None):
        old, run.CHECKS = run.CHECKS, checks
        try:
            return run.main(["--edition", "open", *args], environ=env or self.env)
        finally:
            run.CHECKS = old

    def doc(self):
        return json.loads((self.dir / "1.1.6-open.json").read_text(encoding="utf-8"))

    def test_an_adapter_passes_only_when_all_its_checks_pass_and_entries_say_mode(self):
        self.assertEqual(self.main(), 1)
        doc = self.doc()
        by = {(a["kind"], a["name"]): a for a in doc["adapters"]}
        self.assertEqual(by[("guardrail", "rules")]["result"], "pass")
        self.assertEqual((by[("model_provider", "vllm")]["result"], by[("model_provider", "vllm")]["checks"]), ("fail", ["v1", "v2"]))
        self.assertEqual(by[("model_provider", "vllm")]["against"], "vllm-0.34.0-cpu")
        self.assertNotIn("against", by[("guardrail", "rules")])
        self.assertEqual({e["mode"] for e in doc["adapters"] + doc["checks"]}, {"live"})
        self.assertEqual({e["edition"] for e in doc["adapters"] + doc["checks"]}, {"open"})
        self.assertIn("iso", [c["check"] for c in doc["checks"]])  # a check of no adapter is in checks only

    def test_simulated_says_so_and_levels_refuses_it(self):
        self.main("--simulated", "guardrails")
        doc = self.doc()
        self.assertEqual({e["mode"] for e in doc["adapters"]}, {"simulated"})
        sys.path.insert(0, str(ROOT / "scripts"))
        import levels

        with self.assertRaises(ValueError):
            levels.record(doc, root=self.dir)  # refused before any level file is looked for

    def test_a_second_run_adds_to_the_file(self):
        self.main("guardrails")
        self.main("team isolation")
        self.assertEqual([c["check"] for c in self.doc()["checks"]], ["a1", "iso"])

    def test_release_run_and_against_are_required(self):
        with self.assertRaises(SystemExit):
            self.main(env={k: v for k, v in self.env.items() if k != "LIVE_RUN"})
        with self.assertRaises(SystemExit):
            self.main("model routing", env={k: v for k, v in self.env.items() if k != "LIVE_AGAINST"})


if __name__ == "__main__":
    unittest.main()
