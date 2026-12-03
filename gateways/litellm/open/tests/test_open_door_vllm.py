"""1.1.6 (D7, D8): the open door with a pretend vLLM (the gateway tests' fake_upstream.py on port 9200): an answer
passes, a streamed answer with a card number is held and refused, and the usage record has the tokens, cost_source
"derived", its cost_basis and the location label. DOOR=http://... DOOR_CONTAINER=door python test_open_door_vllm.py"""
import json
import os
import subprocess
import time
import unittest
import urllib.error
import urllib.request

DOOR = os.environ["DOOR"]


def chat(text, stream=False):
    body = {"model": "pretend-vllm", "messages": [{"role": "user", "content": text}], "stream": stream}
    r = urllib.request.Request(DOOR + "/v1/chat/completions", json.dumps(body).encode(),
                               {"Authorization": "Bearer sk-test", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=60) as a:
            return a.status, a.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def records():
    out = subprocess.run(["docker", "logs", os.environ.get("DOOR_CONTAINER", "door")], capture_output=True, text=True)
    lines = []
    for line in (out.stdout + out.stderr).splitlines():
        try:
            doc = json.loads(line)
        except ValueError:
            continue
        record = doc.get("llm_usage") if isinstance(doc, dict) else None  # {"message": "llm usage", "llm_usage": {...}}
        if isinstance(record, dict) and record.get("name") == "pretend-vllm":
            lines.append(record)
    return lines


class OpenDoorVllmTest(unittest.TestCase):
    def test_an_answer_passes_and_its_record_says_derived(self):
        s, b = chat("hello")
        self.assertEqual(s, 200, b)
        self.assertIn("a plain answer", b)
        for _ in range(20):
            got = [r for r in records() if r.get("ok") is not False]
            if got:
                break
            time.sleep(1)
        r = got[-1]
        self.assertEqual((r["schema"], r["cost_source"], r["location"]), (3, "derived", "on-prem-eu"), r)
        self.assertEqual(r["cost_basis"], {"gpu_hour_usd": 0.35, "tokens_per_hour": 700000, "estimated_on": "2026-12-03"})
        self.assertGreater(r.get("input_tokens") or 0, 0, r)
        self.assertGreater(r.get("output_tokens") or 0, 0, r)

    def test_a_streamed_card_is_held_and_refused(self):
        s, b = chat("what is my card number?", stream=True)
        self.assertIn("card_number", b)
        self.assertNotIn("4111 1111 1111 1111", b)


if __name__ == "__main__":
    unittest.main()
