"""open/setup.sh and open/compose.yaml: the dashboard gets its own evidence key, which may only read and list.
python -m unittest discover -s tests (runs setup.sh with sh; skipped on Windows)"""
import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

OPEN = Path(__file__).resolve().parents[1] / "open"


@unittest.skipIf(os.name == "nt" or not shutil.which("sh"), "needs a POSIX sh")
class SetupScript(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        shutil.copy(OPEN / "setup.sh", self.dir / "setup.sh")
        self.addCleanup(shutil.rmtree, self.dir, True)

    def run_setup(self):
        env = {**os.environ, "SUDO_UID": str(os.getuid()), "SUDO_GID": str(os.getgid())}
        subprocess.run(["sh", str(self.dir / "setup.sh")], env=env, check=True, capture_output=True)

    def read(self, name):
        return (self.dir / "secrets" / name).read_text()

    def test_two_identities_the_dashboard_reads_and_lists_only(self):
        self.run_setup()
        ids = {i["name"]: i for i in json.loads(self.read("seaweedfs-s3.json"))["identities"]}
        self.assertEqual(set(ids), {"evidence", "dashboard", "keydesk"})  # 1.1.6: the key desk may only write its events
        self.assertEqual(ids["keydesk"]["actions"], ["Write:evidence/evidence/audit/keydesk-*"])
        self.assertEqual(ids["evidence"]["actions"], ["Read", "Write", "List", "Admin"])
        self.assertEqual(ids["dashboard"]["actions"], ["Read", "List"])
        self.assertEqual(ids["evidence"]["credentials"], [{"accessKey": self.read("evidence-access-key"),
                                                           "secretKey": self.read("evidence-secret-key")}])
        self.assertEqual(ids["dashboard"]["credentials"], [{"accessKey": self.read("dashboard-evidence-access-key"),
                                                            "secretKey": self.read("dashboard-evidence-secret-key")}])
        keys = [self.read(n) for n in ("evidence-access-key", "evidence-secret-key", "dashboard-evidence-access-key",
                                       "dashboard-evidence-secret-key")]
        self.assertEqual(len(set(keys)), 4)
        self.assertTrue(all(len(k) == 64 for k in keys))
        self.assertEqual(stat.S_IMODE((self.dir / "secrets").stat().st_mode), 0o700)
        for name in ("dashboard-evidence-access-key", "dashboard-evidence-secret-key", "evidence-access-key"):
            self.assertEqual(stat.S_IMODE((self.dir / "secrets" / name).stat().st_mode), 0o644)

    def test_a_second_run_keeps_every_key(self):
        self.run_setup()
        before = {p.name: p.read_bytes() for p in (self.dir / "secrets").iterdir()}
        before[".env"] = (self.dir / ".env").read_bytes()
        self.run_setup()
        after = {p.name: p.read_bytes() for p in (self.dir / "secrets").iterdir()}
        after[".env"] = (self.dir / ".env").read_bytes()
        self.assertEqual(before, after)


class ComposeFile(unittest.TestCase):
    def test_the_dashboard_uses_the_read_only_key_and_the_runner_the_writer(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("pyyaml is not installed")
        compose = yaml.safe_load((OPEN / "compose.yaml").read_text(encoding="utf-8"))
        dash, runner = compose["services"]["dashboard"], compose["services"]["runner"]
        self.assertEqual(dash["environment"]["EVIDENCE_S3_ACCESS_KEY_FILE"], "/run/secrets/dashboard-evidence-access-key")
        self.assertEqual(dash["environment"]["EVIDENCE_S3_SECRET_KEY_FILE"], "/run/secrets/dashboard-evidence-secret-key")
        self.assertNotIn("evidence-access-key", dash["secrets"])
        self.assertNotIn("evidence-secret-key", dash["secrets"])
        self.assertEqual(runner["environment"]["EVIDENCE_S3_ACCESS_KEY_FILE"], "/run/secrets/evidence-access-key")
        for name in ("dashboard-evidence-access-key", "dashboard-evidence-secret-key"):
            self.assertEqual(compose["secrets"][name], {"file": f"./secrets/{name}"})


if __name__ == "__main__":
    unittest.main()
