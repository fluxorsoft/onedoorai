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


class CostSourceTest(unittest.TestCase):
    """1.1.6 (D8): where cost_usd comes from, on every record (schema 3)."""

    def rec(self, info, ok=True, **p):
        return usage.record({"standard_logging_object": {"id": "c", "metadata": {}, **p},
                             "litellm_params": {"model_info": info}}, ok)

    def test_a_vertex_row_without_a_price_is_the_providers_list(self):
        r = self.rec({"base_model": "gemini-3.5-flash"}, response_cost=0.0012)
        self.assertEqual((r["schema"], r["cost_source"], r["cost_usd"]), (3, "provider", 0.0012))
        self.assertNotIn("cost_basis", r)

    def test_a_row_with_the_catalogues_price_is_configured(self):
        r = self.rec({"base_model": "gemini/gemini-3.5-flash", "input_cost_per_token": 3e-07, "output_cost_per_token": 2.5e-06})
        self.assertEqual(r["cost_source"], "configured")

    def test_an_ollama_row_without_a_price_is_configured_at_zero_and_says_so(self):
        r = self.rec({"base_model": "ollama_chat/qwen3-0.6b", "input_cost_per_token": 0, "output_cost_per_token": 0,
                      "cost_basis": "no price set"}, response_cost=0.0)
        self.assertEqual((r["cost_source"], r["cost_basis"], r["cost_usd"]), ("configured", "no price set", 0.0))

    def test_a_vllm_row_priced_from_gpu_hours_is_derived_with_its_basis_and_location(self):
        basis = {"gpu_hour_usd": 0.35, "tokens_per_hour": 700000, "estimated_on": "2026-12-03"}
        r = self.rec({"base_model": "hosted_vllm/Qwen/Qwen3-0.6B", "input_cost_per_token": 5e-07, "output_cost_per_token": 5e-07,
                      "cost_basis": basis, "location": "on-prem-eu"}, response_cost=0.0005, prompt_tokens=600, completion_tokens=400)
        self.assertEqual((r["cost_source"], r["cost_basis"], r["location"], r["cost_usd"]), ("derived", basis, "on-prem-eu", 0.0005))

    def test_a_bedrock_row_names_its_region_and_its_cloud(self):
        os.environ["GATEWAY_CLOUD"] = "aws"
        try:
            r = self.rec({"base_model": "bedrock/eu.amazon.nova-micro-v1:0", "location": "eu-north-1",
                          "input_cost_per_token": 4.6e-08, "output_cost_per_token": 1.84e-07})
            self.assertEqual((r["cloud"], r["location"], r["project"], r["cost_source"]), ("aws", "eu-north-1", None, "configured"))
            # no model_info location: the region of the address Bedrock was called at
            r = self.rec({}, api_base="https://bedrock-runtime.eu-north-1.amazonaws.com/model/eu.amazon.nova-micro-v1:0/converse")
            self.assertEqual(r["location"], "eu-north-1")
        finally:
            del os.environ["GATEWAY_CLOUD"]

    def test_the_model_info_from_the_calls_metadata_counts_too(self):
        r = usage.record({"standard_logging_object": {"id": "c", "metadata": {}},
                          "litellm_params": {"metadata": {"model_info": {"input_cost_per_token": 0}}}}, True)
        self.assertEqual(r["cost_source"], "configured")

    def test_no_model_called_no_cost_source(self):
        r = usage.failed_record({"litellm_call_id": "x", "metadata": {"user_api_key_team_alias": "t"}}, Exception("401"))
        self.assertIsNone(r["cost_source"])
        self.assertEqual(r["schema"], 3)

    def test_a_failure_after_the_model_was_chosen_keeps_its_source(self):
        r = usage.failed_record({"litellm_call_id": "x", "metadata": {"model_info": {"base_model": "gemini-3.5-flash"}}}, Upstream429())
        self.assertEqual(r["cost_source"], "provider")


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
                         (False, "call-1", "evals", "evals-candidate", "eval-fast", "ev1.s1", "RateLimitError", "429"))
        # as a whole failure's record: zeros, not nulls (LiteLLM 1.110.3 gives the proxy hook no counts)
        self.assertEqual((r["input_tokens"], r["output_tokens"], r["cost_usd"], r["seconds"]), (0, 0, 0.0, 0.0))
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


class Chunk:
    def __init__(self, model="gemini-3.5-flash", usage=None):
        self.model, self.usage = model, usage


class RefusedStreamTest(unittest.TestCase):
    """A streamed answer the guardrail refuses gets one record. Works around LiteLLM 1.110.3, whose Model Armor streaming
    hook yields the refusal as a terminal error item, so no logging hook runs; remove when LiteLLM logs it."""

    REFUSAL = HTTPException(400, {"error": "Streaming response blocked by Model Armor (modelarmor: rai.dangerous, sdp)"})

    def test_one_record_with_the_filters_and_the_tokens_never_the_words(self):
        u = usage.Usage()
        chunks = [Chunk(), Chunk(usage={"prompt_tokens": 12, "completion_tokens": 30})]

        async def run():
            u.refused_stream(dict(REQUEST), self.REFUSAL, chunks, 1.23456)
            u.refused_stream(dict(REQUEST), self.REFUSAL, chunks, 1.2)  # the same call again: no second record
            await u.async_log_failure_event(dict(EVENT), None, None, None)  # nor if LiteLLM later reports it
            await u.async_log_success_event(dict(EVENT), None, None, None)
        got = lines(run)
        self.assertEqual(len(got), 1, got)
        r = got[0]["llm_usage"]
        self.assertEqual((r["ok"], r["error"], r["error_code"], r["filters"], r["task"], r["key"]),
                         (False, "HTTPException", "400", ["rai.dangerous", "sdp"], "ev1.s1", "evals-candidate"))
        self.assertEqual((r["input_tokens"], r["output_tokens"], r["seconds"]), (12, 30, 1.2346))
        self.assertIsInstance(r["cost_usd"], float)
        self.assertEqual(r["model"], "gemini-3.5-flash")  # from the answer, when the deployment is not known here
        self.assertNotIn("sk-never", json.dumps(got))

    def test_without_counts_in_the_answer_they_are_counted_after_the_refusal(self):
        # 1.1.4 (live test, 1 December 2026: Vertex's chunks carried no counts, so a refused streamed answer cost 0)
        from litellm.types.utils import Delta, ModelResponseStream, StreamingChoices

        said = [ModelResponseStream(model="gemini-3.5-flash", choices=[StreamingChoices(index=0, delta=Delta(content=w))])
                for w in ("We are open from 9am ", "to 1pm on Saturdays, and our test card is BLOCKWORD.")]
        request = {**REQUEST, "messages": [{"role": "user", "content": "When are you open on Saturday?"}]}
        u = usage.Usage()
        printed = io.StringIO()

        async def run():
            with contextlib.redirect_stdout(printed):
                u.refused_stream(dict(request), self.REFUSAL, said, 0.5)
                self.assertEqual(printed.getvalue(), "")  # not yet: the refusal is not held up by the counting
                while u._waiting:
                    await asyncio.sleep(0.05)
        asyncio.run(run())
        [r] = [json.loads(x)["llm_usage"] for x in printed.getvalue().splitlines()]
        self.assertEqual((r["usage_known"], r["usage_from"], r["usage_estimate"]), (True, "tokenizer", True))
        self.assertGreater(r["input_tokens"], 0)
        self.assertGreater(r["output_tokens"], 5)
        self.assertNotIn("BLOCKWORD", json.dumps(r))  # counted, never written

    def test_zeros_and_said_so_when_the_usage_cannot_be_known(self):
        original = usage.counted_usage
        usage.counted_usage = lambda *a: (_ for _ in ()).throw(RuntimeError("no tokenizer"))
        try:
            r = lines(lambda: asyncio.sleep(0, usage.Usage().refused_stream(dict(REQUEST), self.REFUSAL, [Chunk()])))
        finally:
            usage.counted_usage = original
        self.assertEqual([(x["llm_usage"]["input_tokens"], x["llm_usage"]["output_tokens"], x["llm_usage"]["cost_usd"],
                           x["llm_usage"]["seconds"], x["llm_usage"]["usage_known"]) for x in r], [(0, 0, 0.0, 0.0, False)])

    def test_the_providers_counts_are_used_when_the_answer_has_them(self):
        r = lines(lambda: asyncio.sleep(0, usage.Usage().refused_stream(
            dict(REQUEST), self.REFUSAL, [Chunk(), Chunk(usage={"prompt_tokens": 3, "completion_tokens": 4})])))
        self.assertEqual([(x["llm_usage"]["input_tokens"], x["llm_usage"]["usage_from"]) for x in r], [(3, "provider")])
        self.assertNotIn("usage_estimate", r[0]["llm_usage"])  # the provider's own counts are not an estimate

    def test_a_fault_never_changes_the_refusal(self):
        got = lines(lambda: asyncio.sleep(0, usage.Usage().refused_stream({"litellm_call_id": "x", "metadata": "no"}, self.REFUSAL)))
        self.assertEqual([g["message"] for g in got], ["llm usage record failed"])
        self.assertEqual(lines(lambda: asyncio.sleep(0, usage.Usage().refused_stream(None, self.REFUSAL))), [])


class KeyRefusalTest(unittest.TestCase):
    """1.1.4 (live test, 1 December 2026): a call refused at the key (403) is logged by LiteLLM before it set the call up,
    with no headers in its logging object; its record keeps the task id the filter established for the request."""

    def test_a_call_refused_at_the_key_keeps_its_task_id(self):
        from onedoorai.litellm import guard

        kwargs = {"standard_logging_object": {"id": "k1", "metadata": {"user_api_key_alias": "orders-1"},
                                              "error_information": {"error_class": "ProxyException", "error_code": 403}}}
        self.assertIsNone(usage.record(kwargs, False)["task"])  # outside a request: nothing to say
        token = guard.TOLD.set({"task": "ev1.s9", "agent": "bot"})
        try:
            r = usage.record(kwargs, False)
            self.assertEqual((r["task"], r["agent"], r["error_code"]), ("ev1.s9", "bot", "403"))
            # the headers, when the logging object has them, still come first
            with_headers = {**kwargs, "litellm_params": {"proxy_server_request": {"headers": {"x-onedoor-task": "own"}}}}
            self.assertEqual(usage.record(with_headers, False)["task"], "own")
        finally:
            guard.TOLD.reset(token)


class NamesTest(unittest.TestCase):
    def test_a_refusal_names_its_filters_only(self):
        self.assertEqual(usage.filters("Content blocked by Model Armor (modelarmor: sdp, pi_and_jailbreak)"), ["sdp", "pi_and_jailbreak"])
        self.assertEqual(usage.filters({"error": "Response blocked by Model Armor (modelarmor: malicious_uris)"}), ["malicious_uris"])
        self.assertIsNone(usage.filters("Rate limit reached"))
        self.assertIsNone(usage.filters("Content blocked by Model Armor (modelarmor: guardrail_unavailable)"))  # no filter
        self.assertIsNone(usage.filters(None))

    def test_an_unmapped_provider_error_gets_litellms_name(self):
        class VertexAIError(Exception):
            status_code = 429
        self.assertEqual(usage.error_name(VertexAIError()), "RateLimitError")
        import litellm
        self.assertEqual(usage.error_name(litellm.ServiceUnavailableError("x", "m", "p")), "ServiceUnavailableError")
        self.assertEqual(usage.error_name(ValueError()), "ValueError")

    def test_a_whole_refusal_names_its_filters(self):
        r = usage.record({"standard_logging_object": {"error_information": {
            "error_class": "HTTPException", "error_code": 400,
            "error_message": "400: {'error': 'Content blocked by Model Armor (modelarmor: sdp)'}"}}}, False)
        self.assertEqual(r["filters"], ["sdp"])
        self.assertIsNone(usage.record({"standard_logging_object": {}}, True)["filters"])


class Kept:
    """A cost sink adapter for the test: keeps what it is given, or fails."""
    name = "kept"
    rows, fail = [], False

    def __init__(self, **settings):
        Kept.settings = settings

    def write(self, record):
        if Kept.fail:
            raise OSError("no database")
        Kept.rows.append(record)

    def query(self, *, team=None, task_prefix=None, since=None):
        return iter(Kept.rows)


class OtherSinkTest(unittest.TestCase):
    """COST_SINK (1.1.4, off by default): the record also goes to that adapter, on a background thread; stdout as before."""

    def setUp(self):
        from onedoorai.core import adapters as core

        self.core = core
        core.BUILT_IN["cost_sink"]["kept"] = __name__ + ":Kept" if __name__ != "__main__" else "__main__:Kept"
        usage._OTHER.update(made=False, sink=None)
        Kept.rows, Kept.fail = [], False

    def tearDown(self):
        self.core.BUILT_IN["cost_sink"].pop("kept", None)
        os.environ.pop("COST_SINK", None)
        usage._OTHER.update(made=False, sink=None)

    def emit(self, record):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            usage.emit({"severity": "INFO", "message": "llm usage", "llm_usage": record})
        return out.getvalue()

    def wait(self):
        sink = usage._OTHER["sink"]
        if sink is not None:
            sink.queue.join()

    def test_off_by_default_only_stdout(self):
        os.environ.pop("COST_SINK", None)
        line = self.emit({"task": "e1.s1", "ok": True})
        self.assertEqual(json.loads(line)["llm_usage"]["task"], "e1.s1")
        self.assertIsNone(usage.other_sink())
        os.environ["COST_SINK"] = "bigquery"  # the stdout line is the BigQuery sink's input: nothing more
        usage._OTHER.update(made=False, sink=None)
        self.emit({"task": "e1.s2", "ok": True})
        self.assertIsNone(usage.other_sink())
        self.assertEqual(Kept.rows, [])

    def test_with_cost_sink_the_record_also_goes_to_the_adapter(self):
        os.environ["COST_SINK"] = "kept"
        line = self.emit({"task": "e1.s1", "ok": True, "cost_usd": 0.1})
        self.wait()
        self.assertEqual(json.loads(line)["llm_usage"]["task"], "e1.s1")  # stdout unchanged
        self.assertEqual(Kept.rows, [{"task": "e1.s1", "ok": True, "cost_usd": 0.1}])

    def test_a_failing_sink_never_fails_the_call_and_is_counted(self):
        os.environ["COST_SINK"] = "kept"
        Kept.fail = True
        before = self.core.FAILED_WRITES["count"]
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.emit({"task": "e1.s1", "ok": True})
            self.wait()
        self.assertEqual(self.core.FAILED_WRITES["count"], before + 1)
        self.assertIn("llm cost sink failed", err.getvalue())

    def test_a_full_queue_drops_only_the_sinks_copy_counts_it_and_says_so_once_a_minute(self):
        import threading

        held = threading.Event()

        class Slow(Kept):
            def write(self, record):
                held.wait(10)  # the database is far behind
                Kept.rows.append(record)

        usage.DROPPED.update(count=0, logged=0, at=0.0)
        sink = usage.OtherSink(Slow(), size=1)
        err = io.StringIO()
        try:
            with contextlib.redirect_stderr(err):
                for n in range(5):  # one taken by the writer, one queued: the rest have no room
                    sink.put({"task": f"e1.s{n}"})
                    if n == 0:
                        for _ in range(100):  # until the writer holds the first record
                            if sink.queue.empty():
                                break
                            threading.Event().wait(0.01)
        finally:
            held.set()
            sink.queue.join()
        lines = [json.loads(x) for x in err.getvalue().splitlines() if "dropped records" in x]
        self.assertEqual(usage.DROPPED["count"], 3)
        self.assertEqual(len(lines), 1)  # the first drop at once; the next two within the minute only counted
        self.assertEqual((lines[0]["dropped"], lines[0]["dropped_total"], lines[0]["error"], lines[0]["queue"]),
                         (1, 1, "QueueFull", 1))
        self.assertEqual(len(Kept.rows), 2)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):  # a minute later: one line with the drops since the last line
            sink.dropped(now=usage.DROPPED["at"] + usage.DROPPED_EVERY + 1)
        line = json.loads(err.getvalue())
        self.assertEqual((line["message"], line["dropped"], line["dropped_total"]), ("llm cost sink dropped records", 3, 4))

    def test_a_sink_that_cannot_be_loaded_leaves_stdout_working(self):
        os.environ["COST_SINK"] = "no-such-sink"
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            line = self.emit({"task": "e1.s1", "ok": True})
        self.assertIn("e1.s1", line)
        self.assertIn("could not be loaded", err.getvalue())
        self.assertIsNone(usage.other_sink())


if __name__ == "__main__":
    unittest.main(verbosity=2)
