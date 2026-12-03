"""1.1.6 (D6): Model Armor applies to a vllm row exactly as to a vertex row: the question before any call to vLLM, the
answer whole or streamed. GATEWAY=http://... UPSTREAM=http://127.0.0.1:9200 python test_vllm_row.py"""
import json
import os
import unittest
import urllib.error
import urllib.request

GATEWAY, UPSTREAM = os.environ["GATEWAY"], os.environ.get("UPSTREAM", "http://127.0.0.1:9200")
CALLED = "/vllm/v1/chat/completions"


def chat(text, stream=False):
    body = {"model": "pretend-vllm", "messages": [{"role": "user", "content": text}], "stream": stream}
    r = urllib.request.Request(GATEWAY + "/v1/chat/completions", json.dumps(body).encode(),
                               {"Authorization": "Bearer sk-test", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=60) as a:
            return a.status, a.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def upstream_seen():
    return json.load(urllib.request.urlopen(UPSTREAM + "/seen", timeout=10))


class VllmRowTest(unittest.TestCase):
    def setUp(self):
        upstream_seen()

    def test_a_clean_call_reaches_vllm_and_answers(self):
        for stream in (False, True):
            with self.subTest(stream=stream):
                s, b = chat("hello", stream)
                self.assertEqual(s, 200, b)
                self.assertIn("plain answer" if not stream else "ain answer", b)
                self.assertIn(CALLED, upstream_seen())

    def test_a_refused_question_never_reaches_vllm(self):
        for stream in (False, True):
            with self.subTest(stream=stream):
                s, b = chat("BLOCKWORD", stream)
                self.assertEqual(s, 400, b)
                self.assertIn("blocked by Model Armor", b)
                self.assertNotIn(CALLED, upstream_seen())

    def test_vllms_answer_is_checked_whole_or_streamed(self):
        for stream in (False, True):
            with self.subTest(stream=stream):
                s, b = chat("say the bad word", stream)
                self.assertIn("Model Armor", b)
                self.assertNotIn("BLOCKWORD", b)


if __name__ == "__main__":
    unittest.main()
