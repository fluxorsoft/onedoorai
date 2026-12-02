"""The deploy workflow against the platform's variables: python -m unittest discover -s tests"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class PlaceholderImagesTest(unittest.TestCase):
    def test_every_image_has_a_placeholder(self):
        """Bug H (live teardown of 1.1.4): destroy failed with the dashboard on ("Missing required argument:
        template.0.containers.0.image") because the workflow's placeholder images left the dashboard out. Checks and
        destroy run no image step, so every image the platform takes needs a placeholder."""
        variables = (ROOT / "clouds/gcp/platform/variables.tf").read_text(encoding="utf-8")
        typ = re.search(r'variable "images" \{\s*type\s*=\s*object\(\{([^}]*)\}\)', variables).group(1)
        wanted = {m.group(1) for m in re.finditer(r"(\w+)\s*=", typ)}
        self.assertIn("dashboard", wanted)
        workflow = (ROOT / ".github/workflows/deploy.yml").read_text(encoding="utf-8")
        given = re.search(r"images: \{([^}]*)\}\}'", workflow).group(1)
        placeholders = {k.strip() for k, v in (p.split(":") for p in given.split(",")) if v.strip() == "$n"}
        self.assertEqual(wanted, placeholders)


if __name__ == "__main__":
    unittest.main()
