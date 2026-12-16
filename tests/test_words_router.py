"""The AWS edition's words router (gateways/litellm/aws/words): its rule must match every line capture writes, take the
team from it, and match nothing else the door writes, or words would reach CloudWatch Logs or be lost."""
import json
import pathlib
import re
import sys
import types
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]


def _capture():
    # capture.py needs LiteLLM only for its base class: a stand-in keeps this test free of LiteLLM
    stub = types.ModuleType("litellm.integrations.custom_logger")
    stub.CustomLogger = object
    saved = {k: sys.modules.get(k) for k in ("litellm", "litellm.integrations", "litellm.integrations.custom_logger")}
    sys.modules.update({"litellm": types.ModuleType("litellm"), "litellm.integrations": types.ModuleType("litellm.integrations"),
                        "litellm.integrations.custom_logger": stub})
    try:
        sys.modules.pop("onedoorai.litellm.capture", None)
        import onedoorai.litellm.capture as capture
        return capture
    finally:
        for k, v in saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v


def _rule():
    text = (ROOT / "gateways/litellm/aws/words/words-filter.conf").read_text(encoding="utf-8")
    rule = next(l.split(None, 1)[1] for l in text.splitlines() if l.strip().startswith("Rule"))
    key, regex, tag, keep = rule.split()
    return key, re.compile(regex), tag, keep


class WordsRouterTest(unittest.TestCase):
    def test_every_words_line_is_taken_out_and_tagged_with_its_team(self):
        capture = _capture()
        key, regex, tag, keep = _rule()
        self.assertEqual((key, tag, keep), ("$log", "words.$1", "false"))  # never kept in the door's log stream
        for team in ("support", "eng-2", "a"):
            for direction, text in (("question", 'say "hi"\n{"message": "llm words"}'), ("answer", "x" * 200_000)):
                m = regex.search(json.dumps(capture.line(team, "call-1", direction, text)))
                self.assertIsNotNone(m, (team, direction))
                self.assertEqual(m.group(1), team)

    def test_nothing_else_the_door_writes_matches(self):
        _, regex, _, _ = _rule()
        for other in ({"message": "llm usage", "team": "support"}, {"message": "llm budget", "team": "support"},
                      {"message": "llm usage", "text": '"message": "llm words"'}, "plain text llm words"):
            self.assertIsNone(regex.search(other if isinstance(other, str) else json.dumps(other)), other)

    def test_the_router_image_is_pinned_and_sends_words_to_s3_and_the_rest_to_cloudwatch(self):
        words = ROOT / "gateways/litellm/aws/words"
        self.assertRegex((words / "Dockerfile").read_text(encoding="utf-8"), r"aws-for-fluent-bit:[\d.]+@sha256:[0-9a-f]{64}")
        conf = (words / "words.conf").read_text(encoding="utf-8")
        outputs = [dict(l.split(None, 1) for l in block.strip().splitlines() if l.strip() and not l.startswith("#"))
                   for block in conf.split("[OUTPUT]")[1:]]
        self.assertEqual([(o["Name"], o["Match"]) for o in outputs], [("s3", "words.*"), ("cloudwatch_logs", "door-firelens*")])
        self.assertTrue(all(o["log_key"] == "log" for o in outputs))


if __name__ == "__main__":
    unittest.main()
