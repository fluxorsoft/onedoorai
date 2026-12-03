"""The filter, without LiteLLM: python -m unittest discover -s gateways/litellm/gateway/tests"""
import asyncio
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "src"))
from onedoorai.litellm.guard import Filter, merged, settings_from_environment  # noqa: E402

OK = {"model": "m", "messages": [{"role": "user", "content": "hello"}]}


async def app(scope, receive, send):
    body = (await receive()).get("body", b"") if scope["type"] == "http" else b""
    seen = json.dumps({"headers": [k.decode() for k, _ in scope["headers"]], "body": body.decode()}).encode()
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": seen})


def call(body=None, path="/v1/chat/completions", method="POST", headers=(), query=b"", chunks=None):
    raw = body if isinstance(body, bytes) else json.dumps(OK if body is None else body).encode()
    parts = chunks or [raw]
    queue = [{"type": "http.request", "body": p, "more_body": i < len(parts) - 1} for i, p in enumerate(parts)]
    out = []

    async def receive():
        return queue.pop(0)

    async def send(m):
        out.append(m)

    scope = {"type": "http", "method": method, "path": path, "query_string": query, "headers": list(headers)}
    asyncio.run(Filter(app)(scope, receive, send))
    return out[0]["status"], json.loads(out[1]["body"])


class ReadinessVersionTest(unittest.TestCase):
    """1.1.4: the readiness answer names LiteLLM's version in a header (its public body has only status and db)."""

    def answer(self, path):
        out = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(m):
            out.append(m)

        scope = {"type": "http", "method": "GET", "path": path, "query_string": b"", "headers": []}
        asyncio.run(Filter(app)(scope, receive, send))
        return dict(out[0]["headers"])

    def test_readiness_carries_the_version_and_other_paths_do_not(self):
        from unittest import mock

        from onedoorai.litellm import guard

        with mock.patch.object(guard, "litellm_version", return_value="1.110.3"):
            self.assertEqual(self.answer("/health/readiness").get(b"x-litellm-version"), b"1.110.3")
            self.assertEqual(self.answer("/v1/models").get(b"x-litellm-version"), b"1.110.3")
            self.assertNotIn(b"x-litellm-version", self.answer("/health/liveliness"))
        with mock.patch.object(guard, "litellm_version", return_value=None):  # not known: no header
            self.assertNotIn(b"x-litellm-version", self.answer("/health/readiness"))


class StreamUsageTest(unittest.TestCase):
    """1.1.4: a streamed chat asks the provider for its usage (include_usage), so a refused streamed answer is recorded
    with the provider's counts; the usage chunk reaches only a caller who asked for it."""

    USAGE = {"prompt_tokens": 7, "completion_tokens": 263, "total_tokens": 270}

    def run_stream(self, body, pieces):
        """The filter in front of a pretend LiteLLM that answers with these SSE body pieces: (what LiteLLM got, the
        caller's bytes)."""
        seen, out = {}, []

        async def sse_app(scope, receive, send):
            seen["body"] = json.loads((await receive()).get("body", b""))
            await send({"type": "http.response.start", "status": 200,
                        "headers": [(b"content-type", b"text/event-stream; charset=utf-8")]})
            for i, p in enumerate(pieces):
                await send({"type": "http.response.body", "body": p, "more_body": i < len(pieces) - 1})

        raw = json.dumps(body).encode()

        async def receive():
            return {"type": "http.request", "body": raw, "more_body": False}

        async def send(m):
            out.append(m)

        scope = {"type": "http", "method": "POST", "path": "/v1/chat/completions", "query_string": b"", "headers": []}
        asyncio.run(Filter(sse_app)(scope, receive, send))
        return seen["body"], b"".join(m.get("body", b"") for m in out[1:])

    def events(self):
        a = json.dumps({"id": "c", "choices": [{"index": 0, "delta": {"content": "hel"}}]}).encode()
        b = json.dumps({"id": "c", "choices": [{"index": 0, "delta": {"content": "lo"}, "finish_reason": "stop"}]}).encode()
        u = json.dumps({"id": "c", "choices": [], "usage": self.USAGE}).encode()
        whole = b"data: " + a + b"\n\ndata: " + b + b"\n\ndata: " + u + b"\n\ndata: [DONE]\n\n"
        return [whole[:13], whole[13:70], whole[70:]]  # cut inside events, as a network does

    def test_the_door_asks_for_usage_and_the_caller_never_sees_it(self):
        sent, got = self.run_stream({**OK, "stream": True}, self.events())
        self.assertEqual(sent["stream_options"], {"include_usage": True})
        self.assertNotIn(b'"usage"', got)
        self.assertIn(b'"hel"', got)
        self.assertIn(b'"lo"', got)
        self.assertTrue(got.endswith(b"data: [DONE]\n\n"), got[-40:])

    def test_the_callers_own_stream_options_are_kept(self):
        sent, got = self.run_stream({**OK, "stream": True, "stream_options": {"include_obfuscation": False}}, self.events())
        self.assertEqual(sent["stream_options"], {"include_obfuscation": False, "include_usage": True})
        self.assertNotIn(b'"usage"', got)

    def test_a_caller_who_asked_gets_the_usage(self):
        sent, got = self.run_stream({**OK, "stream": True, "stream_options": {"include_usage": True}}, self.events())
        self.assertEqual(sent["stream_options"], {"include_usage": True})
        self.assertIn(b'"completion_tokens": 263', got)

    def test_usage_on_a_chunk_with_words_is_taken_off_and_the_words_kept(self):
        c = json.dumps({"id": "c", "choices": [{"index": 0, "delta": {"content": "x"}}], "usage": self.USAGE}).encode()
        _, got = self.run_stream({**OK, "stream": True}, [b"data: " + c + b"\n\n", b"data: [DONE]\n\n"])
        self.assertNotIn(b"usage", got)
        self.assertIn(b'"x"', got)

    def test_a_whole_call_is_unchanged(self):
        status, seen = call()
        self.assertNotIn("stream_options", json.loads(seen["body"]))


class GuardTest(unittest.TestCase):
    def test_a_normal_call_passes(self):
        status, seen = call()
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(seen["body"]), OK)

    def test_overrides_are_refused(self):
        for field in ("vertex_project", "vertex_location", "vertex_ai_project", "vertex_ai_location",
                      "vertex_credentials", "api_key", "api_base", "base_url", "extra_body", "extra_headers",
                      "litellm_params", "litellm_metadata", "metadata", "fallbacks", "mock_response", "num_retries",
                      "timeout", "guardrails", "cache", "no-log", "tags"):
            status, _ = call({**OK, field: "x"})
            self.assertEqual(status, 400, field)

    def test_only_the_apps_own_functions_are_tools(self):
        fn = {"type": "function", "function": {"name": "f", "description": "d", "parameters": {"type": "object"}}}
        self.assertEqual(call({**OK, "tools": [fn], "tool_choice": "auto"})[0], 200)
        self.assertEqual(call({**OK, "tools": [fn], "tool_choice": {"type": "function", "function": {"name": "f"}}})[0], 200)
        for tool in ({"google_search": {}}, {"googleSearch": {}}, {"type": "web_search"}, {"url_context": {}}, {"codeExecution": {}},
                     {"type": "computer_use"}, {"googleMaps": {}}, {"enterpriseWebSearch": {}}, {"type": "mcp", "server_url": "x"},
                     {**fn, "google_search": {}}, {"retrieval": {"vertex_rag_store": {}}}, {"type": "function"}, "x"):
            self.assertEqual(call({**OK, "tools": [tool]})[0], 400, tool)
        self.assertEqual(call({**OK, "tool_choice": {"type": "web_search"}})[0], 400)

    def test_messages_are_text_in_plain_shapes(self):
        good = [{"role": "system", "content": "s"}, {"role": "user", "content": [{"type": "text", "text": "u"}]},
                {"role": "assistant", "content": None, "tool_calls": [
                    {"id": "1", "type": "function", "function": {"name": "f", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "1", "content": "r"}]
        self.assertEqual(call({**OK, "messages": good})[0], 200)
        for m in ({"role": "user", "content": [{"type": "image_url", "image_url": {"url": "http://x"}}]},
                  {"role": "user", "content": [{"type": "file", "file": {"file_data": "x"}}]},
                  {"role": "user", "content": [{"type": "text", "text": "x", "cache_control": {}}]},
                  {"role": "user", "content": "x", "thinking_blocks": []}, {"role": "user", "content": "x", "images": []},
                  {"role": "model", "content": "x"}, {"role": "user", "content": {"text": "x"}}, "x",
                  {"role": "assistant", "tool_calls": [{"id": "1", "type": "function", "function": {"name": "f", "arguments": {}}}]}):
            self.assertEqual(call({**OK, "messages": [m]})[0], 400, m)
        for messages in ([], {}, "x"):
            self.assertEqual(call({**OK, "messages": messages})[0], 400, messages)

    def test_embeddings_input_is_text(self):
        e = lambda i: call({"model": "m", "input": i}, path="/v1/embeddings")[0]  # noqa: E731
        self.assertEqual((e("x"), e(["x", "y"])), (200, 200))
        self.assertEqual((e([1, 2]), e([[1]]), e([]), e({"a": 1})), (400, 400, 400, 400))

    def test_duplicate_and_escaped_names_are_refused(self):
        self.assertEqual(call(b'{"vertex_project":"a","model":"m","vertex_project":"b"}')[0], 400)
        self.assertEqual(call(b'{"vertex' + bytes([92]) + b'u005fproject":"a","model":"m"}')[0], 400)

    def test_other_bodies_are_refused(self):
        self.assertEqual(call(b"[1]")[0], 400)
        self.assertEqual(call(b"model=m&vertex_project=x")[0], 400)
        self.assertEqual(call(b"x" * 11_000_000)[0], 413)
        self.assertEqual(call(headers=[(b"content-encoding", b"gzip")])[0], 415)

    def test_only_the_inference_paths_exist(self):
        for path in ("/", "/ui", "/ui/", "/key/generate", "/key/list", "/model/info", "/v1/responses", "/v1/messages",
                     "/chat/completions", "/v1/chat/completions/", "/V1/chat/completions", "//v1/chat/completions",
                     "/vertex_ai/v1/projects/p", "/v1beta/models/m:generateContent", "/metrics", "/openapi.json"):
            for method in ("GET", "POST", "PUT", "DELETE"):
                self.assertEqual(call(path=path, method=method)[0], 404, (method, path))
        self.assertEqual(call(method="GET")[0], 404)

    def test_query_parameters_are_refused(self):
        self.assertEqual(call(query=b"vertex_project=x")[0], 400)

    def test_control_headers_are_dropped(self):
        _, seen = call(headers=[(b"authorization", b"Bearer k"), (b"x-litellm-api-key", b"k"),
                                (b"x-litellm-tags", b"t"), (b"x-litellm-timeout", b"1"), (b"api-key", b"k"),
                                (b"x-goog-api-key", b"k"), (b"content-length", b"9999")])
        self.assertEqual(sorted(seen["headers"]), ["authorization", "content-length", "content-type"])

    def test_a_body_in_pieces_is_read_whole(self):
        raw = json.dumps({**OK, "vertex_project": "x"}).encode()
        self.assertEqual(call(chunks=[raw[:20], raw[20:]])[0], 400)


class TaskInSpendLogsTest(unittest.TestCase):
    TASK = [(b"authorization", b"Bearer k"), (b"x-task-id", b"ev1.s1")]

    def headers(self, extra=()):
        _, seen = call(headers=self.TASK + list(extra))
        return seen["headers"]

    def test_off_by_default_the_task_reaches_the_usage_record_only(self):
        import os
        os.environ.pop("TASK_IN_SPEND_LOGS", None)
        self.assertEqual(sorted(self.headers()), ["authorization", "content-length", "content-type", "x-onedoor-task"])

    def test_on_the_filter_sets_the_spend_logs_metadata_itself(self):
        import os
        os.environ["TASK_IN_SPEND_LOGS"] = "1"
        try:
            out = []

            async def app(scope, receive, send):
                out.append(dict(scope["headers"]))
                await receive()
                await send({"type": "http.response.start", "status": 200, "headers": []})
                await send({"type": "http.response.body", "body": b"{}"})

            async def receive():
                return {"type": "http.request", "body": json.dumps(OK).encode(), "more_body": False}

            async def send(m):
                pass

            forged = [(b"x-litellm-spend-logs-metadata", b'{"task": "someone-else"}'), (b"x-litellm-tags", b"task:x")]
            scope = {"type": "http", "method": "POST", "path": "/v1/chat/completions", "query_string": b"",
                     "headers": self.TASK + forged}
            asyncio.run(Filter(app)(scope, receive, send))
            got = out[0]
            self.assertEqual(json.loads(got[b"x-litellm-spend-logs-metadata"]), {"task": "ev1.s1"})
            self.assertNotIn(b"x-litellm-tags", got)
            self.assertEqual(json.loads(call(body=OK)[1]["body"]), OK)  # the body is never changed
            # no task id, no header
            _, seen = call(headers=[(b"authorization", b"Bearer k")] + forged)
            self.assertNotIn("x-litellm-spend-logs-metadata", seen["headers"])
        finally:
            os.environ.pop("TASK_IN_SPEND_LOGS")


LITELLM_INFO = {"data": [
    {"model_name": "eval-fast", "litellm_params": {"model": "gemini/gemini-3.5-flash-lite", "api_key": "sk-secret-1",
                                                   "api_base": "https://secret-upstream.example.com/v1"},
     "model_info": {"id": "abc", "max_input_tokens": 1048576, "max_output_tokens": 65536, "input_cost_per_token": 3e-07,
                    "output_cost_per_token": 2.5e-06, "supports_reasoning": True, "mode": "chat", "team_id": "t1",
                    "description": "runs in europe-west2 for your-project-id", "litellm_provider": "gemini"}},
    {"model_name": "pretend", "litellm_params": {"model": "openai/p", "mock_response": "a pretend answer"},
     "model_info": {"input_cost_per_token": "0.1", "supports_vision": "yes"}},
    {"model_name": "tuned", "litellm_params": {"model": "vertex_ai/projects/your-project-id/locations/europe-west2/endpoints/1"},
     "model_info": {}}]}


def info_app(status=200, body=None):
    async def app(scope, receive, send):
        raw = json.dumps(LITELLM_INFO if body is None else body).encode() if not isinstance(body, bytes) else body
        await send({"type": "http.response.start", "status": status, "headers": [(b"x-litellm-version", b"1")]})
        await send({"type": "http.response.body", "body": raw[:50], "more_body": True})
        await send({"type": "http.response.body", "body": raw[50:]})
    return app


def info(app=None, query=b"", role="gateway"):
    import os
    out = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(m):
        out.append(m)

    os.environ["GATEWAY_ROLE"] = role
    try:
        scope = {"type": "http", "method": "GET", "path": "/v1/model/info", "query_string": query,
                 "headers": [(b"authorization", b"Bearer k")]}
        asyncio.run(Filter(app or info_app())(scope, receive, send))
    finally:
        os.environ.pop("GATEWAY_ROLE")
    return out[0]["status"], out[0].get("headers"), b"".join(m.get("body", b"") for m in out[1:])


class ToldInContextTest(unittest.TestCase):
    """1.1.4: what the filter established (the task id) is also in the request's context, for the usage record of a
    call refused at the key, whose logging object has no headers; it never outlives the request."""

    def test_the_task_is_in_the_requests_context_only(self):
        from onedoorai.litellm import guard

        seen = {}

        async def inner(scope, receive, send):
            seen.update(guard.TOLD.get() or {})
            await app(scope, receive, send)

        out = []

        async def receive():
            return {"type": "http.request", "body": json.dumps(OK).encode(), "more_body": False}

        async def send(m):
            out.append(m)

        scope = {"type": "http", "method": "POST", "path": "/v1/chat/completions", "query_string": b"",
                 "headers": [(b"x-task-id", b"ev1.s1")]}

        async def run():
            await Filter(inner)(scope, receive, send)
            return guard.TOLD.get()
        self.assertIsNone(asyncio.run(run()))
        self.assertEqual((out[0]["status"], seen), (200, {"task": "ev1.s1"}))


class ModelInfoTest(unittest.TestCase):
    def setUp(self):
        import os
        os.environ["MODEL_INFO_ON"] = "1"

    def tearDown(self):
        import os
        os.environ.pop("MODEL_INFO_ON", None)

    def test_off_by_default(self):
        import os
        os.environ.pop("MODEL_INFO_ON")
        self.assertEqual(info()[0], 404)

    def test_only_the_allowed_facts_leave(self):
        status, headers, body = info()
        self.assertEqual(status, 200)
        self.assertEqual(headers, [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())])
        rows = {r["model_name"]: r["model_info"] for r in json.loads(body)["data"]}
        self.assertEqual(rows["eval-fast"], {"base_model": "gemini/gemini-3.5-flash-lite", "max_input_tokens": 1048576,
                                             "max_output_tokens": 65536, "input_cost_per_token": 3e-07,
                                             "output_cost_per_token": 2.5e-06, "supports_reasoning": True, "mode": "chat"})
        self.assertEqual(rows["pretend"], {"base_model": "openai/p"})  # wrong types are dropped
        self.assertEqual(rows["tuned"], {})  # a provider path with a project and a place is never named
        for secret in ("sk-secret", "api_key", "api_base", "secret-upstream", "europe-west", "your-project-id",
                       "litellm_params", "pretend answer", "mock_response", '"id"', "team_id", "description", "abc"):
            self.assertNotIn(secret, body.decode(), secret)

    def test_litellm_errors_are_not_passed_on(self):
        status, _, body = info(info_app(401, {"error": {"message": "key sk-secret-1 is not valid"}}))
        self.assertEqual(status, 401)
        self.assertEqual(json.loads(body)["error"]["message"], "model facts are not available")
        status, _, body = info(info_app(200, b"not json sk-secret-1"))
        self.assertEqual(status, 502)
        self.assertNotIn(b"sk-secret", body)

    def test_query_strings_are_refused_and_other_doors_do_not_have_it(self):
        self.assertEqual(info(query=b"litellm_model_id=abc")[0], 400)
        self.assertEqual(info(role="developer")[0], 404)
        for path in ("/model/info", "/v2/model/info", "/model_group/info", "/key/info", "/team/info"):
            self.assertEqual(call(path=path, method="GET")[0], 404, path)


class SettingsFromEnvironmentTest(unittest.TestCase):
    def test_without_settings_nothing_changes(self):
        argv = ["guard", "--config", "/etc/litellm/config.yaml"]
        self.assertEqual(settings_from_environment(argv, environ={}), argv)

    def test_settings_are_laid_over_a_working_copy(self):
        import tempfile
        import yaml
        d = tempfile.mkdtemp()
        with open(f"{d}/config.yaml", "w") as f:
            yaml.safe_dump({"general_settings": {"master_key": "m", "keep": 1}, "litellm_settings": {"a": 1}}, f)
        extra = {"general_settings": {"maximum_spend_logs_retention_period": "30d"}}
        argv = settings_from_environment(["guard", "--config", f"{d}/config.yaml", "--port", "8080"],
                                         environ={"GATEWAY_SETTINGS": json.dumps(extra)}, folder=d)
        self.assertEqual(argv[2], f"{d}/gateway-config.yaml")
        self.assertEqual(argv[3:], ["--port", "8080"])
        got = yaml.safe_load(open(argv[2]))
        self.assertEqual(got["general_settings"], {"master_key": "m", "keep": 1, "maximum_spend_logs_retention_period": "30d"})
        self.assertEqual(got["litellm_settings"], {"a": 1})
        self.assertIn(d, sys.path)

    def test_merge_goes_key_by_key(self):
        self.assertEqual(merged({"a": {"b": 1, "c": 2}, "d": 3}, {"a": {"c": 9}}), {"a": {"b": 1, "c": 9}, "d": 3})


class ProviderToolsTest(unittest.TestCase):
    def test_refused_unless_some_team_may_use_one(self):
        import os
        from onedoorai.litellm.guard import shape
        body = {"model": "m", "messages": [{"role": "user", "content": "x"}], "tools": [{"googleSearch": {}}]}
        os.environ.pop("PROVIDER_TOOLS", None)
        self.assertIsNotNone(shape(body))
        os.environ["PROVIDER_TOOLS"] = '{"eng": ["google_search"]}'
        try:
            self.assertIsNone(shape(body))
            self.assertIsNotNone(shape({**body, "tools": [{"codeExecution": {}}]}))
        finally:
            os.environ.pop("PROVIDER_TOOLS")


if __name__ == "__main__":
    unittest.main()


class KeysFromFilesTest(unittest.TestCase):
    """1.1.5: GEMINI_API_KEY_FILE fills GEMINI_API_KEY (the open edition's key store file); never printed."""

    def test_a_named_file_fills_the_key_and_a_set_key_wins(self):
        import tempfile

        from onedoorai.litellm.guard import keys_from_files

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "gemini-api-key"
            p.write_text("pretend-gemini-key\n")
            env = {"GEMINI_API_KEY_FILE": str(p)}
            self.assertEqual(keys_from_files(env), ["GEMINI_API_KEY"])
            self.assertEqual(env["GEMINI_API_KEY"], "pretend-gemini-key")
            env = {"GEMINI_API_KEY_FILE": str(p), "GEMINI_API_KEY": "given"}
            self.assertEqual((keys_from_files(env), env["GEMINI_API_KEY"]), ([], "given"))
            self.assertEqual(keys_from_files({}), [])
            (Path(d) / "empty").write_text("")
            with self.assertRaises(SystemExit):
                keys_from_files({"GEMINI_API_KEY_FILE": str(Path(d) / "empty")})
            with self.assertRaises(OSError):
                keys_from_files({"GEMINI_API_KEY_FILE": str(Path(d) / "missing")})

    def test_a_key_store_reference_reads_its_newest_version(self):
        import tempfile

        from onedoorai.adapters.key_store.files import Files
        from onedoorai.litellm.guard import keys_from_files

        with tempfile.TemporaryDirectory() as d:
            store = Files(root=d)
            store.write("platform", "pretend-old", "gemini-api-key")
            store.write("platform", "pretend-new", "gemini-api-key")
            env = {"GEMINI_API_KEY_SECRET": "platform/gemini-api-key", "KEY_STORE_DIR": d}
            self.assertEqual(keys_from_files(env), ["GEMINI_API_KEY"])
            self.assertEqual(env["GEMINI_API_KEY"], "pretend-new")
            with self.assertRaises(SystemExit):
                keys_from_files({"GEMINI_API_KEY_SECRET": "platform/missing", "KEY_STORE_DIR": d})


class MasterKeyAtTheDevelopersDoorTest(unittest.TestCase):
    """1.1.6 (O2): developer tools get a person's key only; the master key as a caller's key is refused (403)."""

    def setUp(self):
        import os
        from unittest import mock

        self.env = mock.patch.dict(os.environ, {"GATEWAY_ROLE": "developer", "LITELLM_MASTER_KEY": "sk-master-test"})
        self.env.start()

    def tearDown(self):
        self.env.stop()

    def responses(self, **headers):
        body = {"model": "m", "input": "hello"}
        return call(body, path="/v1/responses", headers=[(k.encode(), v.encode()) for k, v in headers.items()])[0]

    def test_the_master_key_is_refused_both_ways(self):
        self.assertEqual(self.responses(authorization="Bearer sk-master-test"), 403)
        self.assertEqual(self.responses(**{"x-goog-api-key": "sk-master-test"}), 403)

    def test_a_persons_key_passes(self):
        self.assertEqual(self.responses(authorization="Bearer sk-person"), 200)

    def test_the_apps_door_is_unchanged(self):
        import os

        os.environ["GATEWAY_ROLE"] = "gateway"
        self.assertEqual(call(headers=[(b"authorization", b"Bearer sk-master-test")])[0], 200)
