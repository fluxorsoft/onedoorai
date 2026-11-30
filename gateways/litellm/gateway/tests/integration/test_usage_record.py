"""The usage record, inside the gateway image (LiteLLM installed):
docker run --rm -e PYTHONPATH=/w/src -v $PWD:/w --entrypoint /app/.venv/bin/python gateway:test \
  /w/gateways/litellm/gateway/tests/integration/test_usage_record.py"""
import asyncio
import contextlib
import io
import json
import os
import unittest

from fastapi import HTTPException
from litellm.proxy._types import ProxyException

from onedoorai.litellm import usage


class RecordTest(unittest.TestCase):
    def test_a_tool_call_names_the_tool_and_its_server(self):
        p = {"id": "c1", "model": "MCP: files-read", "metadata": {"user_api_key_team_alias": "orders", "user_api_key_alias": "orders-5",
             "mcp_tool_call_metadata": {"name": "read", "mcp_server_name": "files", "arguments": {"path": "x"}}}}
        r = usage.record({"standard_logging_object": p}, True)
        self.assertEqual((r["tool"], r["tool_server"], r["team"]), ("read", "files", "orders"))
        self.assertNotIn("path", str(r))  # never the arguments

    def test_a_model_call_has_no_tool(self):
        r = usage.record({"standard_logging_object": {"id": "c2", "metadata": {}}}, True)
        self.assertEqual((r["tool"], r["tool_server"]), (None, None))


class CloudTest(unittest.TestCase):
    def tearDown(self):
        os.environ.pop("GATEWAY_CLOUD", None)

    def test_gcp_unless_the_deployment_says_otherwise(self):
        os.environ.pop("GATEWAY_CLOUD", None)
        self.assertEqual(usage.record({}, True)["cloud"], "gcp")
        os.environ["GATEWAY_CLOUD"] = ""
        self.assertEqual(usage.record({}, True)["cloud"], "gcp")
        os.environ["GATEWAY_CLOUD"] = "local"
        self.assertEqual(usage.record({}, True)["cloud"], "local")


def lines(run):
    """The usage records a coroutine printed."""
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        asyncio.run(run())
    return [json.loads(x) for x in out.getvalue().splitlines() if x.strip()]


class Upstream429(Exception):
    status_code = 429


REQUEST = {"litellm_call_id": "call-1", "model": "eval-fast",
           "metadata": {"user_api_key_team_alias": "evals", "user_api_key_alias": "evals-candidate", "model_group": "eval-fast"},
           "proxy_server_request": {"headers": {"x-onedoor-task": "ev1.s1", "authorization": "Bearer sk-never"}}}
EVENT = {"litellm_call_id": "call-1", "standard_logging_object": {
    "id": "call-1", "model_group": "eval-fast", "model": "gemini/gemini-3.5-flash-lite",
    "metadata": {"user_api_key_team_alias": "evals", "user_api_key_alias": "evals-candidate"},
    "error_information": {"error_class": "RateLimitError", "error_code": 429}},
    "litellm_params": {"proxy_server_request": {"headers": {"x-onedoor-task": "ev1.s1"}}}}


class FailedCallTest(unittest.TestCase):
    """A failed call is recorded once, whichever of LiteLLM's two failure paths reach it, in whatever order."""

    def setUp(self):
        self.wait, usage.FAILURE_WAIT = usage.FAILURE_WAIT, 0.05

    def tearDown(self):
        usage.FAILURE_WAIT = self.wait

    async def settle(self, u):
        while u._waiting:
            await asyncio.sleep(0.01)

    def test_a_streamed_upstream_failure_reaches_only_the_proxy_hook_and_is_recorded(self):
        u = usage.Usage()

        async def run():
            await u.async_post_call_failure_hook(dict(REQUEST), Upstream429("rate limited"), None)
            await self.settle(u)
        got = lines(run)
        self.assertEqual(len(got), 1, got)
        r = got[0]["llm_usage"]
        self.assertEqual((r["ok"], r["call_id"], r["team"], r["key"], r["name"], r["task"], r["error"], r["error_code"]),
                         (False, "call-1", "evals", "evals-candidate", "eval-fast", "ev1.s1", "Upstream429", "429"))
        self.assertEqual(got[0]["severity"], "ERROR")
        self.assertNotIn("sk-never", json.dumps(got))

    def test_the_error_answer_is_not_held_up(self):
        u = usage.Usage()
        usage.FAILURE_WAIT = 5

        async def run():
            loop = asyncio.get_running_loop()
            t = loop.time()
            await u.async_post_call_failure_hook(dict(REQUEST), Upstream429(), None)
            self.assertLess(loop.time() - t, 0.5)
            for task in list(u._waiting):
                task.cancel()
        lines(run)

    def test_a_whole_failure_reaches_both_and_is_recorded_once(self):
        u = usage.Usage()

        async def hook_then_event():
            await u.async_post_call_failure_hook(dict(REQUEST), Upstream429(), None)
            await u.async_log_failure_event(dict(EVENT), None, None, None)
            await self.settle(u)
        got = lines(hook_then_event)
        self.assertEqual(len(got), 1, got)
        self.assertEqual(got[0]["llm_usage"]["error"], "RateLimitError")  # the event's own, fuller record

        u = usage.Usage()

        async def event_late():  # the event after the hook has written: not a second record
            await u.async_post_call_failure_hook(dict(REQUEST), Upstream429(), None)
            await self.settle(u)
            await u.async_log_failure_event(dict(EVENT), None, None, None)
        self.assertEqual(len(lines(event_late)), 1)

    def test_refusals_are_left_as_before(self):
        u = usage.Usage()

        async def run():
            for e in (HTTPException(400, {"error": "Content blocked by Model Armor"}),
                      ProxyException(message="budget", type="budget_exceeded", param=None, code=400)):
                await u.async_post_call_failure_hook(dict(REQUEST), e, None)
            await self.settle(u)
        self.assertEqual(lines(run), [])

    def test_every_failure_event_is_still_written(self):
        u = usage.Usage()

        async def run():
            await u.async_log_failure_event(dict(EVENT), None, None, None)
            await u.async_log_failure_event({**EVENT, "litellm_call_id": "call-2"}, None, None, None)
        self.assertEqual(len(lines(run)), 2)

    def test_a_fault_in_the_record_never_fails_the_call(self):
        u = usage.Usage()

        async def run():
            await u.async_post_call_failure_hook({"litellm_call_id": "c", "metadata": "not a dict"}, Upstream429(), None)
            await u.async_post_call_failure_hook(None, Upstream429(), None)
            await self.settle(u)
        got = lines(run)
        self.assertEqual([g["message"] for g in got], ["llm usage record failed"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
