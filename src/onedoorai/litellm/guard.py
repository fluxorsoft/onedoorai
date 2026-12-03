"""Starts the LiteLLM proxy. On a gateway (GATEWAY_ROLE=gateway) it puts a request filter in front of it.

The filter is an ASGI middleware, so it sees the raw request before LiteLLM does:

- only the inference paths exist (no UI, no admin API, no pass-through routes);
- a request carries only the fields below, so a caller cannot choose a project, a location, a key or a base URL;
- messages are text in plain shapes, and tools are the app's own functions: a provider's tools (web search, opening an
  address, running code) would act from the provider's side, where this network's walls do not reach;
- headers are kept by name, so LiteLLM's control headers never reach it;
- the body passed on is rebuilt from the parsed one: the filter and LiteLLM can never read it differently;
- with MODEL_INFO_ON=1, the apps' door also answers GET /v1/model/info for evaluators (Inspect reads it for context
  windows and prices), cut down to the facts in MODEL_FACTS: LiteLLM's own answer never leaves.

A LiteLLM hook cannot do this: LiteLLM has already changed the body when a hook sees it. The admin service
(GATEWAY_ROLE=admin) is not filtered; Cloud Run IAM protects it.
"""
import contextvars
import json
import os
import re

# what the filter established for this request (task, agent, acting_for), in the request's own context, for the usage
# record of a call refused before LiteLLM set it up (at the key), whose logging object has no headers (since 1.1.4)
TOLD = contextvars.ContextVar("onedoor_told", default=None)

CHAT = {"model", "messages", "stream", "stream_options", "temperature", "top_p", "max_tokens",
        "max_completion_tokens", "stop", "n", "seed", "tools", "tool_choice", "parallel_tool_calls",
        "response_format", "presence_penalty", "frequency_penalty", "reasoning_effort", "user"}
EMBEDDINGS = {"model", "input", "encoding_format", "dimensions", "user"}

# (method, path): the body fields allowed, or None when there is no body
PATHS = {("POST", "/v1/chat/completions"): CHAT,
         ("POST", "/v1/embeddings"): EMBEDDINGS,
         ("GET", "/v1/models"): None,
         ("GET", "/health/readiness"): None,
         ("GET", "/health/liveliness"): None}

KEEP_HEADERS = {b"authorization", b"accept", b"host", b"user-agent", b"x-request-id", b"traceparent",
                b"x-cloud-trace-context", b"mcp-protocol-version", b"mcp-session-id"}
TASK = re.compile(r"^[A-Za-z0-9._:-]{1,64}$")  # X-Task-Id: one id across an agent's calls, kept in the usage record

# ---- the developers' door (GATEWAY_ROLE=developer): what coding tools send, recorded from Codex CLI and Gemini CLI --------
RESPONSES = {"model", "input", "instructions", "stream", "tools", "tool_choice", "parallel_tool_calls", "reasoning",
             "include", "store", "prompt_cache_key", "client_metadata", "temperature", "top_p", "max_output_tokens", "text"}
GEMINI = {"contents", "generationConfig", "systemInstruction", "tools", "toolConfig"}
DEVELOPER_PATHS = {**PATHS, ("POST", "/v1/responses"): RESPONSES,
                   ("GET", "/key/info"): None}  # a person's own key: spend and limit (LiteLLM refuses anyone else's)
GEMINI_PATH = re.compile(r"^/v1beta/models/[A-Za-z0-9.\-]{1,80}:(streamGenerateContent|generateContent)$")
DEVELOPER_HEADERS = KEEP_HEADERS | {b"x-goog-api-key"}


MCP = {"jsonrpc", "id", "method", "params"}  # tool servers: JSON-RPC, when the platform lists any (MCP_ON)

# ---- model facts for evaluators (MODEL_INFO_ON=1, the apps' door only) ------------------------------------------------
# LiteLLM answers /v1/model/info with the caller key's models only, but with everything it knows about them: providers'
# addresses, places, pretend answers, 200 other fields. The filter passes the request on and sends back only these facts.
MODEL_INFO = ("GET", "/v1/model/info")
MODEL_FACTS = {"base_model": str, "max_input_tokens": int, "max_output_tokens": int, "input_cost_per_token": float,
               "output_cost_per_token": float, "cache_read_input_token_cost": float,
               "cache_creation_input_token_cost": float, "supports_reasoning": bool, "supports_function_calling": bool,
               "supports_vision": bool, "supports_response_schema": bool, "mode": str}
PROVIDER_MODEL = re.compile(r"^[A-Za-z0-9_.-]{1,40}/[A-Za-z0-9_.:@-]{1,120}$")  # "gemini/gemini-3.5-flash": no path, no place


def model_facts(body):
    """LiteLLM's /v1/model/info answer cut down to each row's alias and the facts in MODEL_FACTS, of the right type."""
    rows = []
    for row in json.loads(body).get("data") or []:
        if not isinstance(row, dict) or not isinstance(row.get("model_name"), str):
            continue
        info = row.get("model_info") if isinstance(row.get("model_info"), dict) else {}
        facts = {}
        for k, kind in MODEL_FACTS.items():
            v = info.get(k)
            if kind is bool and isinstance(v, bool) or kind is str and isinstance(v, str) and len(v) <= 200 or                     kind in (int, float) and isinstance(v, (int, float)) and not isinstance(v, bool):
                facts[k] = v
        # the provider's model id names the model (Inspect needs it when no base_model was given); only a plain
        # "<provider>/<model>" is used, never a path that could hold a project or a place
        model = (row.get("litellm_params") or {}).get("model") if isinstance(row.get("litellm_params"), dict) else None
        if "base_model" not in facts and isinstance(model, str) and PROVIDER_MODEL.match(model):
            facts["base_model"] = model
        rows.append({"model_name": row["model_name"], "model_info": facts})
    return json.dumps({"data": rows}).encode()


def facts_only(send):
    """A send that keeps LiteLLM's /v1/model/info answer and sends only model_facts() of it, or a short error."""
    start, chunks = {}, []

    async def cut(message):
        if message["type"] == "http.response.start":
            start.update(message)
            return
        chunks.append(message.get("body", b""))
        if message.get("more_body"):
            return
        status = start.get("status", 500)
        if status != 200:
            return await refuse(send, status, "model facts are not available")
        try:
            body = model_facts(b"".join(chunks))
        except Exception:  # anything unexpected: say nothing rather than pass LiteLLM's answer on
            return await refuse(send, 502, "model facts are not available")
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
    return cut


def route(role, method, path, query):
    """The fields a request may carry, None for no body, or False: not here. And why a query string is refused, if it is."""
    if os.environ.get("MCP_ON") == "1" and method == "POST" and path in ("/mcp", "/mcp/"):
        return MCP, ("query parameters are not allowed" if query else None)
    if role == "gateway" and (method, path) == MODEL_INFO and os.environ.get("MODEL_INFO_ON") == "1":
        return None, ("query parameters are not allowed" if query else None)
    if role != "developer":
        return PATHS.get((method, path), False), ("query parameters are not allowed" if query else None)
    if method == "POST" and GEMINI_PATH.match(path):
        return GEMINI, (None if query in (b"", b"alt=sse") else "only alt=sse is allowed")
    return DEVELOPER_PATHS.get((method, path), False), ("query parameters are not allowed" if query else None)
MAX_BODY = int(os.environ.get("MAX_BODY_BYTES", "10000000"))


ROLES = {"system", "developer", "user", "assistant", "tool"}


def only(value, *fields):
    return isinstance(value, dict) and not set(value) - set(fields)


def text(value):
    return isinstance(value, str) or (isinstance(value, list) and all(
        only(p, "type", "text") and p.get("type") == "text" and isinstance(p.get("text"), str) for p in value))


def function_call(c):
    return (only(c, "id", "type", "function", "index") and c.get("type", "function") == "function"
            and only(c.get("function"), "name", "arguments")
            and all(isinstance(v, str) for v in c["function"].values()))


def developer_shape(data):
    """The developers' door: the Responses API and the Gemini API, text and the tool's own functions only."""
    tools = data.get("tools")
    if "input" in data and "contents" not in data or "instructions" in data:  # the Responses API
        given = data.get("input")
        if given is not None and not isinstance(given, str):
            if not isinstance(given, list):
                return "input is text or a list of items"
            for item in given:
                kind = item.get("type", "message") if isinstance(item, dict) else None
                if kind not in ("message", "function_call", "function_call_output", "reasoning"):
                    return "input items are messages, function calls and their outputs"
                if kind == "message" and not (isinstance(item.get("content"), str) or all(
                        isinstance(p, dict) and p.get("type") in ("input_text", "output_text") for p in item.get("content") or [])):
                    return "a message's content is text"
        if tools is not None and not (isinstance(tools, list) and all(
                isinstance(t, dict) and (t.get("type") == "function" or (
                    t.get("type") == "namespace" and all(isinstance(x, dict) and x.get("type") == "function" for x in t.get("tools") or [])))
                for t in tools)):
            return "tools are the tool's own functions (turn the provider's web search off)"
        return None
    for c in data.get("contents") or []:  # the Gemini API
        for p in (c.get("parts") or []) if isinstance(c, dict) else [None]:
            if not (isinstance(p, dict) and set(p) <= {"text", "functionCall", "functionResponse", "thought", "thoughtSignature"}):
                return "parts are text, function calls and their responses"
    if tools is not None and not (isinstance(tools, list) and all(isinstance(t, dict) and set(t) == {"functionDeclarations"} for t in tools)):
        return "tools are the tool's own functions"
    return None


# provider tools act outside the network: refused, unless the platform allows one to some team (PROVIDER_TOOLS); then the
# guardrail, which knows the caller's team, refuses it for every other team
PROVIDER_FORMS = {"googleSearch": "google_search", "google_search": "google_search", "urlContext": "url_context",
                  "url_context": "url_context", "codeExecution": "code_execution", "code_execution": "code_execution"}


def provider_tool(t):
    """The provider tool's name for a tools entry like {"googleSearch": {}}, or None."""
    return PROVIDER_FORMS[next(iter(t))] if isinstance(t, dict) and len(t) == 1 and next(iter(t)) in PROVIDER_FORMS else None


def shape(data):
    """What is wrong with the values of a request whose fields are allowed, or None."""
    messages = data.get("messages")
    if messages is not None:
        if not isinstance(messages, list) or not messages:
            return "messages must be a list"
        for m in messages:
            if not only(m, "role", "content", "name", "tool_calls", "tool_call_id"):
                return "a message has only role, content, name, tool_calls and tool_call_id"
            if m.get("role") not in ROLES:
                return "a message's role is one of " + ", ".join(sorted(ROLES))
            if not (m.get("content") is None or text(m["content"])):
                return "a message's content is text"
            calls = m.get("tool_calls")
            if calls is not None and not (isinstance(calls, list) and all(function_call(c) for c in calls)):
                return "tool_calls are function calls"
    tools = data.get("tools")
    allowed = set().union(*json.loads(os.environ.get("PROVIDER_TOOLS") or "{}").values()) if os.environ.get("PROVIDER_TOOLS") else set()
    if tools is not None and not (isinstance(tools, list) and all(
            (only(t, "type", "function") and t.get("type") == "function"
             and only(t.get("function"), "name", "description", "parameters", "strict")
             and isinstance(t["function"].get("name"), str)) or provider_tool(t) in allowed for t in tools)):
        return "tools are the app's own functions"
    choice = data.get("tool_choice")
    if not (choice in (None, "none", "auto", "required") if not isinstance(choice, dict) else
            only(choice, "type", "function") and choice.get("type") == "function" and only(choice.get("function"), "name")):
        return "tool_choice is none, auto, required or one of the app's functions"
    given = data.get("input")
    if given is not None and not (isinstance(given, str) or (isinstance(given, list) and given and all(
            isinstance(t, str) for t in given))):
        return "input is text"
    return None


def master_key_given(given, environ=os.environ):
    """True when the caller's key (Authorization: Bearer, or x-goog-api-key) is the proxy's master key."""
    import hmac

    master = (environ.get("LITELLM_MASTER_KEY") or "").encode()
    if not master:
        return False
    auth = given.get(b"authorization", b"")
    offered = [auth[7:] if auth.startswith(b"Bearer ") else auth, given.get(b"x-goog-api-key", b"")]
    return any(o and hmac.compare_digest(o.strip(), master) for o in offered)


class Filter:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            return await self.app(scope, receive, send)
        if scope["type"] != "http":  # no websockets
            return await send({"type": "websocket.close", "code": 1008})
        role = os.environ.get("GATEWAY_ROLE", "gateway")
        fields, query_refused = route(role, scope["method"], scope["path"], scope.get("query_string") or b"")
        if fields is False:
            return await refuse(send, 404, "not found")
        if query_refused:
            return await refuse(send, 400, query_refused)
        if any(k == b"content-encoding" for k, _ in scope["headers"]):
            return await refuse(send, 415, "compressed bodies are not allowed")
        keep = DEVELOPER_HEADERS if role == "developer" else KEEP_HEADERS
        headers = [(k, v) for k, v in scope["headers"] if k in keep]
        given = dict(scope["headers"])
        if role == "developer" and master_key_given(given):  # 1.1.6 (O2): a person's key only, never the master key
            return await refuse(send, 403, "the master key is not a caller's key here: use your own key")
        extra = {}  # what the filter itself tells LiteLLM, for the usage record
        capped = None

        # an agent's Google identity in place of a key (onedoorai.litellm.identity)
        auth = given.get(b"authorization", b"").decode(errors="replace")
        from .identity import Unavailable, identities, looks_like_jwt
        ids = identities()
        if auth.startswith("Bearer ") and looks_like_jwt(auth[7:]):
            if ids is None:
                return await refuse(send, 401, "identity tokens are not accepted here")
            try:
                import asyncio

                key, who = await asyncio.to_thread(ids.key_for, auth[7:])
            except Unavailable:  # the issuer's keys cannot be had: try again later (never a pass)
                return await refuse(send, 503, "identity_unavailable")
            except ValueError as e:
                return await refuse(send, 401, str(e))
            headers = [(k, v) for k, v in headers if k != b"authorization"] + [(b"authorization", ("Bearer " + key).encode())]
            extra["agent"] = who["agent"]
            capped = who if who.get("calls_per_task") else None  # counted once the body says what the call is
            # acting for a person: only from a signed token of that person
            acting = given.get(b"x-acting-for", b"").decode(errors="replace")
            if acting:
                try:
                    extra["acting_for"] = (await asyncio.to_thread(ids.verify, acting))["email"]
                except ValueError as e:
                    return await refuse(send, 401, "x-acting-for: " + str(e))
        task = given.get(b"x-task-id", b"").decode(errors="replace")
        if task:
            if not TASK.match(task):
                return await refuse(send, 400, "not allowed: X-Task-Id is 1 to 64 letters, digits and . _ : -")
            extra["task"] = task

        body = b""
        added_usage = False
        if fields is not None:
            while True:
                message = await receive()
                if message["type"] == "http.disconnect":
                    return
                body += message.get("body", b"")
                if len(body) > MAX_BODY:
                    return await refuse(send, 413, "the body is too large")
                if not message.get("more_body"):
                    break
            try:
                data = json.loads(body)
            except ValueError:
                data = None
            if not isinstance(data, dict):
                return await refuse(send, 400, "the body must be a JSON object")
            bad = sorted(set(data) - fields)
            if bad:
                return await refuse(send, 400, "fields not allowed: " + ", ".join(bad)[:300])
            wrong = (None if fields is MCP else developer_shape(data) if role == "developer" and fields is not CHAT
                     and fields is not EMBEDDINGS else shape(data))
            if wrong:
                return await refuse(send, 400, "not allowed: " + wrong)
            added_usage = usage_asked(data, fields)
            body = json.dumps(data).encode()
            headers += [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]

        # calls_per_task counts what costs or acts: model calls and tool calls, not a tool session's set-up (initialize,
        # tools/list, notifications). An agent with a cap must say which task each of those belongs to.
        if capped and fields is not None and (fields is not MCP or data.get("method") == "tools/call"):
            import asyncio

            task_id = given.get(b"x-task-id", b"").decode(errors="replace")
            if not TASK.match(task_id):
                return await refuse(send, 400, "not allowed: this agent must send X-Task-Id (1 to 64 letters, digits and . _ : -)")
            from .tooltraffic import counter

            cap = capped["calls_per_task"]
            n = await asyncio.to_thread(counter().add, f"{capped['team']}~{capped['agent']}:{task_id}")
            if n > cap:
                return await refuse(send, 429, f"this task has made its {cap} calls (calls_per_task)")

        # check_tool_traffic: a tool call's words before it goes on, and its answer before it comes back
        if fields is MCP and data.get("method") == "tools/call" and os.environ.get("CHECK_TOOL_TRAFFIC") == "1":
            import asyncio

            from . import tooltraffic

            why = await asyncio.to_thread(tooltraffic.check, tooltraffic.call_text(data))
            if why:
                return await rpc_refuse(send, data.get("id"), "the tool call: " + why)
            send = held(send, data.get("id"))

        # what the filter itself knows, for the usage record, as headers only it can set (callers' own are dropped above),
        # so every path carries them and no body is changed
        headers += [(b"x-onedoor-" + k.replace("_", "-").encode(), str(v).encode()) for k, v in extra.items()]
        # TASK_IN_SPEND_LOGS=1: the task id in LiteLLM's own spend logs too (metadata.spend_logs_metadata.task), from a
        # header only the filter sets (a caller's x-litellm-* headers were dropped above); never as a tag, which makes a
        # daily tag-spend row per task
        if extra.get("task") and os.environ.get("TASK_IN_SPEND_LOGS") == "1":
            headers.append((b"x-litellm-spend-logs-metadata", json.dumps({"task": extra["task"]}).encode()))
        if (scope["method"], scope["path"]) == MODEL_INFO:
            send = facts_only(send)
        if (scope["method"], scope["path"]) in VERSIONED:
            send = with_version(send)
        if added_usage:  # the door asked for the usage chunk, not the caller: the caller never sees it
            send = without_usage(send)

        sent = False

        async def again():
            nonlocal sent
            if not sent:
                sent = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        token = TOLD.set(dict(extra))
        try:
            await self.app({**scope, "headers": headers}, again, send)
        finally:
            try:
                TOLD.reset(token)
            except ValueError:  # reset from another context: nothing of this request's is left in it
                pass


def usage_asked(data, fields):
    """A streamed chat request asks the provider for its usage at the end of the stream (stream_options include_usage),
    so a streamed answer the guardrail holds and refuses is recorded with the provider's own counts, thinking tokens
    included (live test 1.1.4: counted from the held words, a thinking model's refused answer was under-counted about
    15 times). The caller's own stream_options are kept. True when the door added it (the caller did not ask)."""
    if fields is not CHAT or data.get("stream") is not True:
        return False
    asked = data.get("stream_options")
    if isinstance(asked, dict) and asked.get("include_usage") is True:
        return False
    data["stream_options"] = {**(asked if isinstance(asked, dict) else {}), "include_usage": True}
    return True


def _without_usage_event(event):
    """One server-sent event, without the usage the caller did not ask for: a chunk that carries only usage is dropped
    (None), and the usage field is taken out of any other."""
    out, changed = [], False
    for line in event.split(b"\n"):
        if line.startswith(b"data:") and line[5:].strip() not in (b"", b"[DONE]"):
            try:
                chunk = json.loads(line[5:].strip())
            except ValueError:
                chunk = None
            if isinstance(chunk, dict) and "usage" in chunk:
                changed = True
                if not chunk.get("choices"):
                    return None
                chunk.pop("usage")
                line = b"data: " + json.dumps(chunk, separators=(",", ":")).encode()
        out.append(line)
    return b"\n".join(out) if changed else event


def without_usage(send):
    """A send that takes the provider's usage chunk out of a streamed answer (server-sent events) when the door, not
    the caller, asked for it. Events are cut at their blank line, so a chunk split across messages is whole when read.
    Anything that is not an event stream (an error answer) goes out unchanged."""
    state = {"sse": False, "rest": b""}

    async def strip(message):
        if message["type"] == "http.response.start":
            kind = dict(message.get("headers") or []).get(b"content-type", b"")
            state["sse"] = kind.startswith(b"text/event-stream")
            if state["sse"]:
                message = {**message, "headers": [(k, v) for k, v in message.get("headers") or [] if k.lower() != b"content-length"]}
            return await send(message)
        if message["type"] != "http.response.body" or not state["sse"]:
            return await send(message)
        more = message.get("more_body", False)
        events = (state["rest"] + message.get("body", b"")).split(b"\n\n")
        tail = events.pop()  # the part after the last blank line: not yet a whole event
        state["rest"] = tail if more else b""
        body = b"".join(e + b"\n\n" for e in (_without_usage_event(x) for x in events) if e is not None)
        if not more and tail:
            last = _without_usage_event(tail)
            body += last if last is not None else b""
        if body or not more:
            await send({"type": "http.response.body", "body": body, "more_body": more})

    return strip


READINESS = ("GET", "/health/readiness")
# the answers that name LiteLLM's version (X-LiteLLM-Version): readiness, and the model list, which is the path the Google
# edition's load balancer lets through (it answers only the inference paths; live test 1.1.4)
VERSIONED = {READINESS, ("GET", "/v1/models")}


def litellm_version():
    """The LiteLLM version installed beside the filter, or None."""
    try:
        from importlib.metadata import version

        return version("litellm")
    except Exception:
        return None


def with_version(send):
    """Adds X-LiteLLM-Version to the readiness and model-list answers (also a refusal without a key). LiteLLM 1.110 names
    its version only in the detailed readiness answer (an admin's), not in the public one; the eval gate records the
    door's version in its evidence (since 1.1.4). LiteLLM already sends the same header with every model answer, so
    nothing new is told."""
    value = litellm_version()

    async def add(message):
        if message["type"] == "http.response.start" and value:
            headers = [(k, v) for k, v in message.get("headers") or [] if k.lower() != b"x-litellm-version"]
            message = {**message, "headers": headers + [(b"x-litellm-version", value.encode())]}
        await send(message)

    return add


def held(send, request_id):
    """A send that keeps a tool's answer until Model Armor has read it, then lets it go, or sends a refusal instead."""
    start, chunks = {}, []

    async def hold(message):
        if message["type"] == "http.response.start":
            start.update(message)
            return
        chunks.append(message.get("body", b""))
        if message.get("more_body"):
            return
        import asyncio

        from . import tooltraffic

        body = b"".join(chunks)
        kind = dict(start.get("headers") or []).get(b"content-type", b"").decode()
        why = await asyncio.to_thread(tooltraffic.check, tooltraffic.answer_text(body, kind), True) if start.get("status") == 200 else None
        if why:
            return await rpc_refuse(send, request_id, "the tool's answer: " + why)
        headers = [(k, v) for k, v in start.get("headers") or [] if k != b"content-length"] + [(b"content-length", str(len(body)).encode())]
        await send({**start, "headers": headers})
        await send({"type": "http.response.body", "body": body})
    return hold


async def rpc_refuse(send, request_id, why):
    print(json.dumps({"severity": "WARNING", "message": "gateway refused", "refused": {"code": 200, "why": why, "tool": True}}), flush=True)
    from .tooltraffic import rpc_error

    body = rpc_error(request_id, why)
    await send({"type": "http.response.start", "status": 200,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


async def refuse(send, code, why):
    print(json.dumps({"severity": "WARNING", "message": "gateway refused", "refused": {"code": code, "why": why}}),
          flush=True)
    body = json.dumps({"error": {"message": why, "type": "gateway_refused", "code": str(code)}}).encode()
    await send({"type": "http.response.start", "status": code,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


def merged(base, extra):
    """base with extra laid over it, key by key; extra's values win."""
    out = dict(base)
    for k, v in extra.items():
        out[k] = merged(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def settings_from_environment(argv, environ=os.environ, folder="/tmp"):
    """The platform's switches reach LiteLLM's config without a new image: GATEWAY_SETTINGS (JSON) is laid over the config
    named by --config, and a working copy is used instead. Without GATEWAY_SETTINGS nothing changes."""
    extra = environ.get("GATEWAY_SETTINGS")
    developer = environ.get("GATEWAY_ROLE") == "developer"
    if not (extra or developer) or "--config" not in argv:
        return argv
    import yaml

    i = argv.index("--config") + 1
    with open(argv[i]) as f:
        config = yaml.safe_load(f) or {}
    copy = os.path.join(folder, "gateway-config.yaml")
    with open(copy, "w") as f:
        config = merged(config, json.loads(extra or "{}"))
        if developer:  # coding tools need words as they come: questions are checked, answers are not held
            for g in config.get("guardrails") or []:
                g.setdefault("litellm_params", {})["mode"] = ["pre_call"]
        yaml.safe_dump(config, f, sort_keys=False)
    # LiteLLM loads custom code (armor.FullArmor, usage.usage) from the config's folder: keep it findable
    import sys

    if os.path.dirname(argv[i]) not in sys.path:
        sys.path.insert(0, os.path.dirname(argv[i]))
    return argv[:i] + [copy] + argv[i + 1:]


# provider keys a door may read at start (since 1.1.5, the open edition), so the value is never in the Compose file or the
# container's settings: <NAME>_FILE names a file, or <NAME>_SECRET names "<place>/<secret>" in the files key store
# (KEY_STORE_DIR; its newest version)
FILE_KEYS = ("GEMINI_API_KEY",)


def keys_needed(argv):
    """The provider key names the config's rows refer to (`os.environ/<NAME>`), or None when there is no --config to read
    (then every named key is read, as in 1.1.5). Since 1.1.6 (G1) a door reads only the keys its rows need: an
    Ollama-only door starts with no Gemini key stored."""
    if "--config" not in argv:
        return None
    import re

    with open(argv[argv.index("--config") + 1], encoding="utf-8") as f:
        return set(re.findall(r"os\.environ/([A-Z][A-Z0-9_]*)", f.read()))


def keys_from_files(environ=os.environ, needed=None):
    """For each FILE_KEYS name not set (and, given `needed`, named by a row): the value from <NAME>_FILE or <NAME>_SECRET,
    in the environment. One that is needed and named but cannot be read stops the door (no key, no calls). Returns the
    names set."""
    done = []
    # 1.1.6: a vLLM endpoint's key, by the name its catalogue row gives (key_env: VLLM_API_KEY or VLLM_API_KEY_<NAME>)
    names = list(FILE_KEYS) + sorted(n for n in (needed or ()) if re.match(r"^VLLM_API_KEY(_[A-Z0-9]+)?$", n))
    for name in names:
        if environ.get(name) or (needed is not None and name not in needed):
            continue
        value = None
        if environ.get(name + "_FILE"):
            with open(environ[name + "_FILE"], encoding="utf-8") as f:
                value = f.read()
        elif environ.get(name + "_SECRET"):
            from ..adapters.key_store.files import Files

            where, _, secret = environ[name + "_SECRET"].partition("/")
            value = Files(root=environ.get("KEY_STORE_DIR")).read(where, secret)
        else:
            continue
        if not (value or "").strip():
            raise SystemExit(f"{name}: the key named by {name}_FILE or {name}_SECRET is empty or not stored")
        environ[name] = value.strip()
        done.append(name)
    return done


def main():
    import sys

    if os.environ.get("GATEWAY_ROLE") == "keydesk":  # 1.1.6 (D2): the key desk, from the door image; no LiteLLM
        from ..keydesk import main as keydesk

        return keydesk()
    sys.argv = settings_from_environment(sys.argv)
    keys_from_files(needed=keys_needed(sys.argv))
    role = os.environ.get("GATEWAY_ROLE", "gateway")
    if role not in ("gateway", "developer", "admin"):
        raise SystemExit(f"GATEWAY_ROLE is {role!r}: use gateway, developer, admin or keydesk")
    from litellm.proxy.proxy_server import app
    from .fixes import apply

    print(json.dumps({"severity": "INFO", "message": "gateway fixes applied", "fixes": apply()}), flush=True)

    if role in ("gateway", "developer"):
        app.add_middleware(Filter)
    from litellm import run_server

    run_server()


if __name__ == "__main__":
    main()
