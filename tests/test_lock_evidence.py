"""The evidence bucket's lock step (clouds/gcp/scripts/lock_evidence.sh), with a pretend gcloud: it is run by a person,
never by a workflow, and only for the retention period the bucket already has. No Google Cloud call is made."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "clouds" / "gcp" / "scripts" / "lock_evidence.sh"
BASH = shutil.which("bash")
if BASH and "system32" in BASH.lower():  # Windows' bash.exe starts WSL, not a shell for this test
    BASH = None
try:  # the script needs a terminal (gcloud's own confirmation): a pseudo-terminal stands in for a person's
    import pty
except ImportError:  # Windows
    pty = None

GCLOUD = """#!/usr/bin/env bash
# a pretend gcloud: answers the bucket's retention policy and records every call
echo "$*" >> "$FAKE_LOG"
case "$*" in
  *retentionPeriod*) echo "$FAKE_SECONDS" ;;
  *isLocked*) echo "$FAKE_LOCKED" ;;
esac
"""


@unittest.skipIf(BASH is None or pty is None, "bash and a pseudo-terminal are needed")
class LockEvidenceTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "gcloud").write_text(GCLOUD, newline="\n")
        (self.dir / "gcloud").chmod(0o755)
        self.log = self.dir / "calls.txt"

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def run_script(self, terminal=True, **env):
        base = {k: v for k, v in os.environ.items() if k not in ("GITHUB_ACTIONS", "CI")}
        base.update(PATH=str(self.dir) + os.pathsep + base.get("PATH", ""), FAKE_LOG=str(self.log),
                    FAKE_SECONDS=str(365 * 86400), FAKE_LOCKED="False", CLOUDSDK_CONFIG=str(self.dir / "gcloud-config"),
                    PROJECT="p", DAYS="365", CONFIRM="lock-p-llmgw-evidence")
        base.update(env)
        if terminal:
            person, script = pty.openpty()
            try:
                r = subprocess.run([BASH, SCRIPT.as_posix()], stdin=script, capture_output=True, text=True, env=base)
            finally:
                os.close(person)
                os.close(script)
        else:
            r = subprocess.run([BASH, SCRIPT.as_posix()], stdin=subprocess.DEVNULL, capture_output=True, text=True, env=base)
        calls = self.log.read_text() if self.log.exists() else ""
        return r.returncode, r.stdout + r.stderr, calls

    def test_it_refuses_without_a_terminal_before_anything_is_read_or_changed(self):
        # 1.1.4 (live test, 1 December 2026: gcloud's own confirmation answered no with no terminal, at the very end)
        code, out, calls = self.run_script(terminal=False)
        self.assertEqual(code, 1, out)
        self.assertIn("needs a terminal", out)
        self.assertEqual(calls, "")  # not even a describe

    def test_it_refuses_under_github_actions_or_another_ci(self):
        for env in ({"GITHUB_ACTIONS": "true"}, {"CI": "true"}):
            code, out, calls = self.run_script(**env)
            self.assertEqual(code, 1, out)
            self.assertIn("run by a person, not by a workflow", out)
            self.assertEqual(calls, "")  # not even a describe

    def test_it_refuses_a_retention_period_the_bucket_does_not_have(self):
        code, out, calls = self.run_script(DAYS="30")
        self.assertEqual(code, 1, out)
        self.assertIn("not 30 days: deploy eval_gate.days first", out)
        self.assertNotIn("--lock-retention-period", calls)

    def test_it_refuses_without_the_confirmation(self):
        code, out, calls = self.run_script(CONFIRM="yes")
        self.assertEqual(code, 1, out)
        self.assertIn("set CONFIRM=lock-p-llmgw-evidence", out)
        self.assertEqual(calls, "")

    def test_it_locks_only_with_the_period_the_bucket_has_and_the_confirmation(self):
        code, out, calls = self.run_script()
        self.assertEqual(code, 0, out)
        self.assertIn("storage buckets update gs://p-llmgw-evidence --project=p --lock-retention-period", calls)
        code, out, calls = self.run_script(FAKE_LOCKED="True")
        self.assertEqual(code, 0, out)
        self.assertIn("already locked", out)
        self.assertEqual(calls.count("--lock-retention-period"), 1)  # not locked a second time


if __name__ == "__main__":
    unittest.main()
