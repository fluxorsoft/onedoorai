"""A call the provider refuses (429) leaves one usage record, whole or streamed: GATEWAY=http://... python test_failed_calls.py

Needs fake_upstream.py on port 9200 and the gateway's container (GATEWAY_CONTAINER, default "gateway") to read its log.
"""
import json
import os
import subprocess
import time
import unittest
import urllib.error
import urllib.request
import uuid

GATEWAY = os.environ["GATEWAY"]
CONTAINER = os.environ.get("GATEWAY_CONTAINER", "gateway")
WAIT = float(os.environ.get("RECORD_WAIT_SECONDS", "10"))  # more than the usage record's own wait (3 s)


def call(model, stream, task, text="hello"):
    body = {"model": model, "stream": stream, "messages": [{"role": "user", "content": text}]}
    r = urllib.request.Request(GATEWAY + "/v1/chat/completions", json.dumps(body).encode(),
                               {"Authorization": "Bearer sk-test", "Content-Type": "application/json", "X-Task-Id": task})
    try:
        with urllib.request.urlopen(r, timeout=60) as a:
            return a.status, a.read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def records(task):
    log = subprocess.run(["docker", "logs", CONTAINER], capture_output=True, text=True, timeout=60)
    out = []
    for line in (log.stdout + log.stderr).splitlines():
        try:
            x = json.loads(line)
        except ValueError:
            continue
        if isinstance(x, dict) and x.get("message") == "llm usage" and (x.get("llm_usage") or {}).get("task") == task:
            out.append(x["llm_usage"])
    return out


class FailedCallsTest(unittest.TestCase):
    def test_a_429_leaves_one_record_whole_or_streamed(self):
        run = uuid.uuid4().hex[:8]
        cases = {f"{run}-{model}-{'stream' if stream else 'whole'}": (model, stream)
                 for model in ("pretend-limited-gemini", "pretend-limited-openai") for stream in (False, True)}
        for task, (model, stream) in cases.items():
            status, body = call(model, stream, task)
            with self.subTest(task):
                self.assertEqual(status, 429, body[:200])
        time.sleep(WAIT)
        for task in cases:
            with self.subTest(task):
                got = records(task)
                self.assertEqual(len(got), 1, got)
                self.assertEqual((got[0]["ok"], got[0]["name"], got[0]["key"] is None or isinstance(got[0]["key"], str)),
                                 (False, cases[task][0], True))
                self.assertEqual(got[0]["error_code"], "429", got[0])

    def test_a_refusal_is_not_recorded_twice(self):
        task = "refused-" + uuid.uuid4().hex[:8]
        for stream in (False, True):
            status, body = call("pretend", stream, task, "BLOCKWORD")
            self.assertEqual(status, 400, body[:200])
        time.sleep(WAIT)
        self.assertLessEqual(len(records(task)), 2)  # at most one each, as before; the new failure path adds none


if __name__ == "__main__":
    unittest.main(verbosity=2)
