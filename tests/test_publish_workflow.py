"""The release workflow's image lookups: python -m unittest discover -s tests"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ImageLookupTest(unittest.TestCase):
    def test_no_dotted_jq_lookup_of_an_image_name(self):
        """v1.1.5's first publish run: `jq -r ".$i"` read `.door-classifier` as `.door - classifier` (a jq compile
        error), so the image checks and the signing stopped. A name with a hyphen must be looked up as `.[$i]` or
        `.["name"]`."""
        workflow = (ROOT / ".github/workflows/publish.yml").read_text(encoding="utf-8")
        self.assertNotRegex(workflow, r'jq -r "\.\$\w+"')
        self.assertNotRegex(workflow, r"jq -r '\.[a-z]+-[a-z-]+'")
        names = set(re.findall(r"for i in ([a-z -]+); do", workflow)[0].split())
        self.assertIn("door-classifier", names)


if __name__ == "__main__":
    unittest.main()
