"""1.1.6 G3: the gate checks the run id first. A run id already in the evidence store stops the gate with exit 2 before
any suite runs (no call to the door); the store's write-once put stays the guard behind it."""
import json
import unittest

from test_gate import KEYS, DoorCase, Door, inspect_ai, settings_folder, yaml


@unittest.skipIf(inspect_ai is None or yaml is None, "inspect_ai is not installed (pip install onedoorai[inspect])")
class RunIdFirstTest(DoorCase):
    def test_a_reused_run_id_stops_before_any_suite(self):
        Door.allowed = {KEYS["candidate"]: {"evals-next"}, KEYS["judge"]: {"evals-judge"}}
        self.assertEqual(self.gate(settings_folder()), 0)
        before = dict(self.gcs.objects)
        Door.calls = []
        self.assertEqual(self.gate(settings_folder()), 2)
        self.assertEqual(Door.calls, [])  # no suite ran
        self.assertEqual(self.gcs.objects, before)  # nothing written

    def test_a_new_run_id_runs(self):
        Door.allowed = {KEYS["candidate"]: {"evals-next"}, KEYS["judge"]: {"evals-judge"}}
        self.assertEqual(self.gate(settings_folder()), 0)
        self.assertEqual(self.gate(settings_folder(), run_id="r2"), 0)
        self.assertTrue(any("/r2/" in n for n in self.gcs.objects))


if __name__ == "__main__":
    unittest.main()
