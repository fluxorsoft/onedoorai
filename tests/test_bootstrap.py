"""The bootstrap's identity provider (clouds/gcp/scripts/bootstrap.sh), with a pretend gcloud: made with a condition that
trusts one repository, left as it is when it already does, and moved to the new repository when GITHUB_REPO changes, never
wider (1.1.4; found in the 1.1.3 live test). No Google Cloud call is made."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "clouds" / "gcp" / "scripts" / "bootstrap.sh"
BASH = shutil.which("bash")
if BASH and "system32" in BASH.lower():  # Windows' bash.exe starts WSL, not a shell for this test
    BASH = None

GCLOUD = """#!/usr/bin/env bash
# a pretend gcloud: records every call; the provider exists when FAKE_CONDITION is set, with that condition
echo "$*" >> "$FAKE_LOG"
case "$*" in
  *"providers describe"*) [ -n "${FAKE_CONDITION:-}" ] || exit 1; echo "$FAKE_CONDITION" ;;
  *"projects describe"*) echo 123456789012 ;;
esac
exit 0
"""


@unittest.skipIf(BASH is None, "bash is not installed")
class ProviderTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        (self.dir / "gcloud").write_text(GCLOUD, newline="\n")
        (self.dir / "gcloud").chmod(0o755)
        self.log = self.dir / "calls.txt"

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def bootstrap(self, **env):
        self.log.unlink(missing_ok=True)
        base = dict(os.environ, PATH=str(self.dir) + os.pathsep + os.environ.get("PATH", ""), FAKE_LOG=str(self.log),
                    PROJECT="your-project-id", TEAM_PROJECTS="team-a", GITHUB_REPO="example-org/onboarding",
                    CLOUDSDK_CONFIG=str(self.dir / "gcloud-config"))
        base.pop("GITHUB_ENVIRONMENT", None)
        base.update(env)
        r = subprocess.run([BASH, SCRIPT.as_posix()], capture_output=True, text=True, env=base, stdin=subprocess.DEVNULL)
        calls = self.log.read_text() if self.log.exists() else ""
        return r.returncode, r.stdout + r.stderr, [c for c in calls.splitlines() if "providers" in c]

    WANT = "assertion.repository == 'example-org/onboarding' && assertion.environment == 'gateway'"

    def test_a_new_provider_trusts_one_repository_and_its_environment(self):
        code, out, calls = self.bootstrap()
        self.assertEqual(code, 0, out)
        [made] = [c for c in calls if "create-oidc" in c]
        self.assertIn(f"--attribute-condition={self.WANT}", made)

    def test_an_existing_provider_already_right_is_left_as_it_is(self):
        code, out, calls = self.bootstrap(FAKE_CONDITION=self.WANT)
        self.assertEqual(code, 0, out)
        self.assertFalse([c for c in calls if "update-oidc" in c or "create-oidc" in c])

    def test_a_new_repository_replaces_the_condition_never_wider(self):
        old = "assertion.repository == 'example-org/old-onboarding' && assertion.environment == 'gateway'"
        code, out, calls = self.bootstrap(FAKE_CONDITION=old)
        self.assertEqual(code, 0, out)
        [moved] = [c for c in calls if "update-oidc" in c]
        self.assertTrue(moved.endswith(f"--attribute-condition={self.WANT} --format=none"), moved)
        self.assertIn("It now trusts only", out)
        self.assertNotIn("old-onboarding", moved)
        # without an environment: the repository's main branch only
        code, out, calls = self.bootstrap(FAKE_CONDITION=old, GITHUB_ENVIRONMENT="")
        [moved] = [c for c in calls if "update-oidc" in c]
        self.assertIn("--attribute-condition=assertion.repository == 'example-org/onboarding' && assertion.ref == 'refs/heads/main'", moved)


if __name__ == "__main__":
    unittest.main()
