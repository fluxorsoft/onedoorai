"""The runner's script (gateways/litellm/runner/run.sh) in gate mode, with a pretend python: a gate run that does not pass
says "eval gate run failed" with its outcome, never "config run failed", so the settings run's alert stays for settings
(1.1.4; found in the 1.1.3 live test). No Google Cloud call is made."""
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "gateways" / "litellm" / "runner" / "run.sh"
SH = shutil.which("sh") or shutil.which("bash")
if SH and "system32" in SH.lower():  # Windows' bash.exe starts WSL, not a shell for this test
    SH = None

PYTHON = """#!/bin/sh
# a pretend python: the import check passes unless FAKE_NO_GATE is set; the gate exits FAKE_CODE
case "$*" in
  -c*) [ -z "$FAKE_NO_GATE" ] ;;
  *) exit "$FAKE_CODE" ;;
esac
"""


@unittest.skipIf(SH is None, "sh is not installed")
class GateLineTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "python").write_text(PYTHON, newline="\n")
        (self.dir / "python").chmod(0o755)

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def gate(self, code, **env):
        base = dict(os.environ, PATH=str(self.dir) + os.pathsep + os.environ.get("PATH", ""), MODE="gate",
                    FAKE_CODE=str(code), **env)
        r = subprocess.run([SH, str(SCRIPT)], env=base, capture_output=True, text=True, timeout=60)
        lines = [json.loads(x) for x in r.stdout.splitlines() if x.startswith("{")]
        return r.returncode, lines

    def test_a_passed_run_says_nothing(self):
        self.assertEqual(self.gate(0), (0, []))

    def test_a_failed_score_is_the_gates_own_line(self):
        code, lines = self.gate(1)
        self.assertEqual(code, 1)
        self.assertEqual([(l["message"], l["outcome"]) for l in lines], [("eval gate run failed", "failed")])

    def test_an_error_is_the_gates_own_line_never_a_settings_failure(self):
        for exit_code in (2, 3):
            code, lines = self.gate(exit_code)
            self.assertEqual(code, 1)
            self.assertEqual([(l["message"], l["outcome"], l["severity"]) for l in lines],
                             [("eval gate run failed", "error", "ERROR")])
        code, lines = self.gate(0, FAKE_NO_GATE="1")
        self.assertEqual((code, lines[0]["outcome"]), (1, "error"))
        self.assertIn("no eval gate", lines[0]["why"])
        self.assertNotIn("config run failed", json.dumps(lines))


if __name__ == "__main__":
    unittest.main()
