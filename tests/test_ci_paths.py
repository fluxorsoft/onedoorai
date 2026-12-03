"""1.1.6 (D11): every file the classifier images are built from is in .github/classifier-paths.txt, the list CI's
classifier-images job reads, so a dependency change cannot skip the build."""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")


def listed(root=ROOT):
    with open(os.path.join(root, ".github", "classifier-paths.txt"), encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip() and not line.startswith("#")]


def inputs(dockerfile):
    """Files the Dockerfile reads from the build context: COPY sources (not --from) and pip/uv -r/-c/--constraint files."""
    found = set()
    for line in re.sub(r"\\n", " ", dockerfile).splitlines():
        words = line.split()
        if words and words[0].upper() in ("COPY", "ADD") and not any(w.startswith("--from") for w in words):
            found.update(w for w in words[1:-1] if not w.startswith("--"))
        for m in re.finditer(r"(?:pip install|pip sync)[^&;]*?(?:\s(?:-r|-c|--requirement|--constraint)\s+)(\S+)", line):
            if not m.group(1).startswith("/"):
                found.add(m.group(1))
    return found


def covered(path, paths):
    return any(path == p or (p.endswith("/") and (path + "/").startswith(p)) for p in paths)


class CiPathsTest(unittest.TestCase):
    def test_every_input_of_the_classifier_images_is_listed(self):
        with open(os.path.join(ROOT, "gateways", "litellm", "open", "Dockerfile"), encoding="utf-8") as f:
            found = inputs(f.read())
        self.assertIn("src/onedoorai", found)  # the parser still sees the COPY lines
        paths = listed()
        for need in ["gateways/litellm/open/Dockerfile", "gateways/litellm/LITELLM_IMAGE", "pyproject.toml"] + sorted(found):
            with self.subTest(path=need):
                self.assertTrue(covered(need, paths), f"{need} is not in .github/classifier-paths.txt")

    def test_a_new_requirements_file_not_listed_fails(self):
        found = inputs("RUN uv pip install -r gateways/litellm/open/classifier-requirements.txt \\n && true\n")
        self.assertEqual(found, {"gateways/litellm/open/classifier-requirements.txt"})
        self.assertFalse(covered("gateways/litellm/open/classifier-requirements.txt", listed()))

    def test_the_ci_job_reads_the_list(self):
        with open(os.path.join(ROOT, ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
            ci = f.read()
        self.assertIn("classifier-images:", ci)
        self.assertIn(".github/classifier-paths.txt", ci)
        self.assertIn("refs/heads/release-*", ci)


if __name__ == "__main__":
    unittest.main()
