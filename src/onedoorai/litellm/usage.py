"""One structured log line per call: who, which model, where, how many tokens, what it cost. Never the prompt or the
answer. Cloud Logging keeps it, and a log sink copies it to BigQuery for chargeback.

The fields are the contract (docs/CONTRACT.md). Version 2 adds cloud,
gateway, door and task; version 1 readers ignore them.

A failed call is recorded once. LiteLLM 1.110 reports a whole failure to async_log_failure_event, but a streamed call
that fails upstream (a 429 from the provider, say) reaches only the proxy's async_post_call_failure_hook; both are
handled, and the call id keeps a call that reaches both from being recorded twice. A streamed answer the guardrail
refuses reaches no hook at all; FullArmor (armor.py) hands it to Usage.refused_stream() below.

A streamed failure's record has the same shape as a whole one's: the provider model, zeros where nothing is known, and
LiteLLM's name for the error (RateLimitError, not the provider's own VertexAIError).

Since 1.1.4: a refused streamed answer's record carries its tokens and cost when they can be known: the provider's own
counts when its chunks carry them (usage_from "provider"), else counted offline from the held words with LiteLLM's own
local tokenizer, after the refusal has gone (usage_from "tokenizer": an estimate); usage_known is false, with zeros, only
when neither works. A call refused at the key (before LiteLLM set the call up, so its headers are not in the logging
object) still has its task id: the request filter's values are read from the request's context (guard.TOLD).

Since 1.1.4, off by default: COST_SINK=<a cost sink adapter other than bigquery> (for example postgres, with its
COST_SINK_DSN or COST_SINK_DSN_FILE) also gives each record to that adapter. The line on stdout is written as before
(it is what the BigQuery sink reads through Cloud Logging); the adapter is written on a background thread through
onedoorai.core.adapters.write_cost, so a slow or absent database never holds up or fails a call, and its failures are
counted and logged ("llm cost sink failed"). When the queue is full a record is dropped from that sink only (stdout
keeps it), counted, and logged as "llm cost sink dropped records" (at once, then at most once a minute, with the running
total).
"""
import asyncio
import json
import os
import queue
import re
import sys
import threading
from collections import OrderedDict

from litellm.integrations.custom_logger import CustomLogger


def told(kwargs):
    """What the request filter told the usage record: its x-onedoor-* headers (callers cannot set them). A call refused
    before LiteLLM set it up (at the key: 401, 403) has no headers in its logging object; then the filter's own values
    for this request (guard.TOLD, in the request's context) are used, so its record keeps its task id."""
    headers = ((kwargs.get("litellm_params") or {}).get("proxy_server_request") or {}).get("headers") or {}
    found = {k[len("x-onedoor-"):].replace("-", "_"): v for k, v in headers.items() if k.lower().startswith("x-onedoor-")}
    if found:
        return found
    try:
        from .guard import TOLD

        return {k: str(v) for k, v in (TOLD.get() or {}).items()}
    except Exception:
        return {}


# Records the cost sink's queue had no room for: not written to that sink (stdout, and so the BigQuery copy, still has
# each one). Counted for the life of the process and logged as "llm cost sink dropped records": the first drop at once,
# then at most one line a minute while drops go on, each with the drops since the last line and the running total.
DROPPED = {"count": 0, "logged": 0, "at": 0.0}
DROPPED_EVERY = 60.0  # seconds between two "dropped" lines


class OtherSink:
    """The cost sink named by COST_SINK, written on its own thread from a bounded queue (10,000 records)."""

    def __init__(self, sink, size=10000):
        from ..core.adapters import write_cost

        self.sink, self.write_cost, self.size = sink, write_cost, size
        self.queue = queue.Queue(maxsize=size)
        self.lock = threading.Lock()
        threading.Thread(target=self._run, name="onedoorai-cost-sink", daemon=True).start()

    def _run(self):
        while True:
            record = self.queue.get()
            self.write_cost(self.sink, record)
            self.queue.task_done()

    def put(self, record):
        try:
            self.queue.put_nowait(dict(record))
        except queue.Full:  # the database is far behind: this record is not written there (stdout still has it)
            self.dropped()

    def dropped(self, now=None):
        import time

        now = time.monotonic() if now is None else now
        with self.lock:
            DROPPED["count"] += 1
            if DROPPED["logged"] and now - DROPPED["at"] < DROPPED_EVERY:
                return
            since = DROPPED["count"] - DROPPED["logged"]
            DROPPED["logged"], DROPPED["at"] = DROPPED["count"], now
        print(json.dumps({"message": "llm cost sink dropped records", "severity": "ERROR", "sink": self.sink.name,
                          "error": "QueueFull", "dropped": since, "dropped_total": DROPPED["count"],
                          "queue": self.size, "why": "the cost sink is behind: these records are on stdout only"}),
              file=sys.stderr, flush=True)


_OTHER = {"made": False, "sink": None}
_OTHER_LOCK = threading.Lock()


def other_sink():
    """The OtherSink for COST_SINK, made once; None when COST_SINK is unset or bigquery (the stdout line is enough)."""
    if _OTHER["made"]:
        return _OTHER["sink"]
    with _OTHER_LOCK:
        if not _OTHER["made"]:
            name = (os.environ.get("COST_SINK") or "").strip()
            if name and name != "bigquery":
                try:
                    from ..core.adapters import load

                    settings = {"dsn_file": os.environ["COST_SINK_DSN_FILE"]} if os.environ.get("COST_SINK_DSN_FILE") else {}
                    _OTHER["sink"] = OtherSink(load("cost_sink", name, **settings))
                except Exception as e:  # the calls go on; the records stay on stdout only
                    print(json.dumps({"message": "llm cost sink failed", "severity": "ERROR", "sink": name,
                                      "error": type(e).__name__, "why": "the cost sink could not be loaded"}),
                          file=sys.stderr, flush=True)
            _OTHER["made"] = True
    return _OTHER["sink"]


def emit(line):
    """Writes one usage line on stdout, and gives its record to COST_SINK's adapter when one is set."""
    print(json.dumps(line), flush=True)
    record = line.get("llm_usage") if isinstance(line, dict) else None
    if record is not None:
        try:
            sink = other_sink()
            if sink is not None:
                sink.put(record)
        except Exception:  # never fails a call
            pass


# LiteLLM's names for an error, by HTTP status: what a whole call's record says (LiteLLM maps its exceptions this way).
# Used for a streamed failure whose exception LiteLLM 1.110.3 has not mapped (a VertexAIError, say).
ERROR_NAMES = {400: "BadRequestError", 401: "AuthenticationError", 403: "PermissionDeniedError", 404: "NotFoundError",
               408: "Timeout", 422: "UnprocessableEntityError", 429: "RateLimitError", 500: "InternalServerError",
               502: "APIConnectionError", 503: "ServiceUnavailableError", 504: "Timeout"}
# A refusal names the guardrail and what matched, at the end of its message: "... (modelarmor: sdp, pi_and_jailbreak)"
# (the open edition's layers since 1.1.5: "(presidio: CREDIT_CARD)", "(rules: card_number)", "(classifier: prompt_injection)";
# the AWS edition's "(bedrock-guardrails: content.violence, pii.email)"; the Azure edition's
# "(azure-content-safety: prompt_attack, pii.email)"). Every built-in guardrail adapter is named here.
NAMED = re.compile(r"\((modelarmor|model-armor|rules|presidio|classifier|bedrock-guardrails|azure-content-safety): ([A-Za-z0-9_., -]+)\)")
UNAVAILABLE = "guardrail_unavailable"  # the guardrail could not be asked (503): no filter matched


def filters(message):
    """The filters a refusal's message names, or None when it names none. Never any other part of the message. A
    refusal because the guardrail could not be asked names no filter."""
    found = NAMED.findall(str(message or ""))
    names = [f.strip() for f in found[-1][1].split(",") if f.strip()] if found else []
    return names if names and names != [UNAVAILABLE] else None


def error_name(exception):
    """LiteLLM's name for the error, as a whole call's record has it."""
    try:
        import litellm

        if isinstance(exception, tuple(litellm.LITELLM_EXCEPTION_TYPES)):
            return type(exception).__name__
    except Exception:
        pass
    try:
        return ERROR_NAMES.get(int(getattr(exception, "status_code", None)), type(exception).__name__)
    except (TypeError, ValueError):
        return type(exception).__name__


def provider_model(group):
    """The provider model behind one of the gateway's model names, when every deployment of it has the same one (each
    place of a OneDoorAI model does). LiteLLM 1.110.3 keeps the chosen deployment out of the proxy's request data."""
    try:
        from litellm.proxy.proxy_server import llm_router

        found = {(d.get("litellm_params") or {}).get("model") for d in llm_router.get_model_list(model_name=group) or []}
        return found.pop() if len(found) == 1 else None
    except Exception:
        return None


def model_info(kwargs, p=None):
    """The chosen deployment's model_info: LiteLLM 1.110.3 puts it in litellm_params and in the call's metadata."""
    lp = kwargs.get("litellm_params") or {}
    for where in (lp.get("model_info"), (lp.get("metadata") or {}).get("model_info"), ((p or {}).get("metadata") or {}).get("model_info")):
        if isinstance(where, dict) and where:
            return where
    return {}


def cost_source(info, called):
    """(cost_source, cost_basis), 1.1.6 (D8). derived: the row's model_info has a cost_basis from GPU hours (vllm only; an
    estimate, never a bill); configured: the row has its own token price (the catalogue's price; an Ollama or vLLM row
    without one is configured at 0 with cost_basis "no price set"); provider: LiteLLM's price list for the provider's
    reported tokens. None where no model was called."""
    if not called:
        return None, None
    basis = info.get("cost_basis")
    if isinstance(basis, dict):
        return "derived", basis
    if "input_cost_per_token" in info:
        return "configured", basis
    return "provider", None


def record(kwargs, ok):
    p = kwargs.get("standard_logging_object") or {}
    filt = told(kwargs)
    meta, hidden = p.get("metadata") or {}, p.get("hidden_params") or {}
    base = str(p.get("api_base") or hidden.get("api_base") or "")
    where = re.search(r"/projects/([^/]+)/locations/([^/]+)/", base)
    region = re.search(r"bedrock-runtime(?:-fips)?\.([a-z0-9-]+)\.amazonaws\.com", base)  # the AWS edition: Bedrock's region
    error = p.get("error_information") or {}
    # a tool call (MCP): LiteLLM 1.110 keeps it in the logging object's metadata
    tool = meta.get("mcp_tool_call_metadata") or p.get("mcp_tool_call_metadata") or kwargs.get("mcp_tool_call_metadata") or {}
    info = model_info(kwargs, p)
    called = bool(ok or info or base or p.get("prompt_tokens") or p.get("completion_tokens"))
    source, basis = cost_source(info, called)
    return {
        "schema": 3,  # 3 since 1.1.6 (cost_source, cost_basis); every schema 2 field unchanged
        "cloud": os.environ.get("GATEWAY_CLOUD") or "gcp",  # where it runs, set by the deployment (local in Compose)
        "gateway": "litellm",
        "door": os.environ.get("GATEWAY_DOOR", "apps"),
        "task": filt.get("task"),
        "agent": filt.get("agent"),
        "acting_for": filt.get("acting_for"),
        "tool": tool.get("name"),
        "tool_server": tool.get("mcp_server_name"),
        "call_id": p.get("id"),
        "ok": ok,
        "team": meta.get("user_api_key_team_alias"),
        "key": meta.get("user_api_key_alias"),
        "name": p.get("model_group"),
        "model": p.get("model"),
        "project": where.group(1) if where else None,
        # a vLLM row's residency label, or a Bedrock row's region (its model_info, else the address it called)
        "location": where.group(2) if where else info.get("location") or (region.group(1) if region else None),
        "input_tokens": p.get("prompt_tokens"),
        "output_tokens": p.get("completion_tokens"),
        "cost_usd": p.get("response_cost"),
        "cost_source": source,
        **({"cost_basis": basis} if basis is not None else {}),
        "seconds": p.get("response_time"),
        "error": error.get("error_class"),
        "error_code": str(error.get("error_code") or "") or None,
        "filters": None if ok else filters(error.get("error_message")),  # a refusal's matched filters, by name only
        **prompt_injection(),
    }


def prompt_injection():
    """The open edition's door (since 1.1.5): {"prompt_injection": "off" | the classifier's model}, so every record says
    whether the caller's words were checked for prompt injection. Nothing on a door without the open guardrail."""
    from . import text

    return {} if text.PROMPT_INJECTION is None else {"prompt_injection": text.PROMPT_INJECTION}


def failed_record(request_data, exception):
    """The record of a call that failed upstream, from what the proxy hands its failure hook. LiteLLM has taken its
    logging object out of request_data by then, and lifted the standard logging object into it, when it had one."""
    meta = request_data.get("metadata") or request_data.get("litellm_metadata") or {}
    kwargs = {"standard_logging_object": request_data.get("standard_logging_object") or {},
              "litellm_params": {"proxy_server_request": request_data.get("proxy_server_request") or {},
                                 "metadata": {"model_info": meta.get("model_info")} if meta.get("model_info") else {}}}
    line = record(kwargs, False)
    name = line["name"] or meta.get("model_group") or request_data.get("model")
    line.update({  # what the standard logging object did not have, from the proxy's own request data
        "call_id": line["call_id"] or request_data.get("litellm_call_id"),
        "team": line["team"] or meta.get("user_api_key_team_alias"),
        "key": line["key"] or meta.get("user_api_key_alias"),
        "name": name,
        "model": line["model"] or meta.get("deployment") or provider_model(name),
        "error": line["error"] or error_name(exception),
        "error_code": line["error_code"] or str(getattr(exception, "status_code", "") or "") or None,
        "filters": line["filters"] or filters(getattr(exception, "detail", None)),
    })
    # as a whole failure's record has them: 0, not null, when nothing was counted
    line["input_tokens"], line["output_tokens"] = line["input_tokens"] or 0, line["output_tokens"] or 0
    line["cost_usd"], line["seconds"] = line["cost_usd"] or 0.0, line["seconds"] or 0.0
    return line


def priced(model, tokens):
    """The cost in USD of (input, output) tokens, from LiteLLM's local price list; 0.0 for a model with no price."""
    try:
        import litellm

        return float(sum(litellm.cost_per_token(model=model, prompt_tokens=tokens[0], completion_tokens=tokens[1])))
    except Exception:
        return 0.0


def answer_usage(chunks, model):
    """(input tokens, output tokens, cost in USD) of a streamed answer that was held and refused, from what the chunks
    carry (a provider sends its counts with the last chunk), or None when they carry none."""
    used = next((u for u in (getattr(c, "usage", None) for c in reversed(list(chunks))) if u), None)
    if used is None:
        return None
    get = used.get if isinstance(used, dict) else lambda k, d=None: getattr(used, k, d)
    tokens = int(get("prompt_tokens", 0) or 0), int(get("completion_tokens", 0) or 0)
    return tokens[0], tokens[1], priced(model, tokens)


def held_text(chunks):
    """The words of a held streamed answer (its text, reasoning and tool call arguments), for counting only."""
    out = []
    for c in chunks:
        for choice in getattr(c, "choices", None) or []:
            delta = getattr(choice, "delta", None)
            if delta is None:
                continue
            out += [getattr(delta, "content", None) or "", getattr(delta, "reasoning_content", None) or ""]
            for call in getattr(delta, "tool_calls", None) or []:
                fn = call.get("function") if isinstance(call, dict) else getattr(call, "function", None)
                out.append((fn.get("arguments") if isinstance(fn, dict) else getattr(fn, "arguments", None)) or "")
    return "".join(out)


def counted_usage(request_data, chunks, model):
    """(input tokens, output tokens, cost) counted offline with LiteLLM's own local tokenizer (bundled with it: no
    network), an estimate for a provider whose chunks carried no counts. Raises when it cannot count."""
    import litellm

    messages = request_data.get("messages") if isinstance(request_data.get("messages"), list) else None
    tokens = (int(litellm.token_counter(model=model or "", messages=messages)) if messages else 0,
              int(litellm.token_counter(model=model or "", text=held_text(chunks))))
    return tokens[0], tokens[1], priced(model, tokens)


# How long a failure seen by the proxy hook waits for LiteLLM's own failure event of the same call, which writes the
# record when it comes. The caller's error answer is not held up: the wait runs on its own.
FAILURE_WAIT = float(os.environ.get("USAGE_FAILURE_WAIT_SECONDS") or "3")


class Usage(CustomLogger):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._by_event = OrderedDict()  # call ids of failures written by async_log_failure_event (the newest 10,000)
        self._by_hook = OrderedDict()  # call ids of failures written by async_post_call_failure_hook
        self._waiting = set()  # background writes in flight, kept so they are not collected early

    def write(self, kwargs, ok):
        try:
            line = {"severity": "INFO" if ok else "ERROR", "message": "llm usage", "llm_usage": record(kwargs, ok)}
        except Exception as e:  # a logging fault must not fail a call
            line = {"severity": "ERROR", "message": "llm usage record failed", "why": type(e).__name__}
        emit(line)

    @staticmethod
    def remember(ids, call_id):
        if call_id:
            ids[call_id] = True
            while len(ids) > 10000:
                ids.popitem(last=False)

    async def async_log_success_event(self, kwargs, response_obj, start_time, end_time):
        call_id = kwargs.get("litellm_call_id")
        if call_id and call_id in self._by_hook:
            return  # a streamed answer refused after the model answered: recorded already, as a failure
        self.write(kwargs, True)

    async def async_log_failure_event(self, kwargs, response_obj, start_time, end_time):
        call_id = kwargs.get("litellm_call_id")
        if call_id and call_id in self._by_hook:
            return  # the proxy hook has written it already
        self.remember(self._by_event, call_id)
        self.write(kwargs, False)

    async def async_post_call_failure_hook(self, request_data, original_exception, user_api_key_dict, traceback_str=None):
        """A streamed call that fails upstream comes only here. Refusals (a guardrail's, the proxy's own: budget, key,
        limits) are HTTPException or ProxyException and are left as before."""
        try:
            from fastapi import HTTPException
            from litellm.proxy._types import ProxyException

            if isinstance(original_exception, (HTTPException, ProxyException)) or not isinstance(request_data, dict):
                return None
            task = asyncio.get_running_loop().create_task(self._failed_later(dict(request_data), original_exception))
            self._waiting.add(task)
            task.add_done_callback(self._waiting.discard)
        except Exception as e:  # a logging fault must not fail a call, or change its error
            print(json.dumps({"severity": "ERROR", "message": "llm usage record failed", "why": type(e).__name__}), flush=True)
        return None

    async def _failed_later(self, request_data, exception):
        await asyncio.sleep(FAILURE_WAIT)
        try:
            call_id = request_data.get("litellm_call_id")
            if call_id and call_id in self._by_event:
                return  # async_log_failure_event has written it
            self.remember(self._by_hook, call_id)
            line = {"severity": "ERROR", "message": "llm usage", "llm_usage": failed_record(request_data, exception)}
        except Exception as e:
            line = {"severity": "ERROR", "message": "llm usage record failed", "why": type(e).__name__}
        emit(line)

    def refused_stream(self, request_data, exception, chunks=(), seconds=None):
        """Writes the record of a streamed answer that the guardrail held and refused, once per call id.

        Works around LiteLLM 1.110.3: its Model Armor streaming hook (proxy/guardrails/guardrail_hooks/model_armor/
        model_armor.py, _moderated_stream) yields such a refusal as a terminal error item instead of raising it, so the
        proxy answers 400 without calling async_log_failure_event, async_post_call_failure_hook or
        async_log_success_event: the call, whose tokens were spent, had no record (and no row in LiteLLM's own spend
        logs). Remove when LiteLLM logs it. Never the answer's words: only counts, names and the refusal's filters."""
        try:
            if not isinstance(request_data, dict):
                return
            call_id = request_data.get("litellm_call_id")
            if call_id and (call_id in self._by_hook or call_id in self._by_event):
                return
            self.remember(self._by_hook, call_id)
            line = failed_record(request_data, exception)
            line["error"] = type(exception).__name__  # as a whole refusal's record names it (HTTPException)
            line["seconds"] = round(float(seconds), 4) if seconds else 0.0
            if not line["model"]:  # the provider model as the answer names it, when the deployment was not found
                line["model"] = next((getattr(c, "model", None) for c in chunks if getattr(c, "model", None)), None)
            got = answer_usage(chunks, line["model"])
            if got is not None:
                line["input_tokens"], line["output_tokens"], line["cost_usd"] = got
                line["usage_known"], line["usage_from"] = True, "provider"
            else:  # counted from the held words, after the refusal has gone: never slows it
                chunks = list(chunks)
                try:
                    loop = asyncio.get_running_loop()
                except RuntimeError:
                    loop = None
                if loop is not None:
                    task = loop.create_task(self._counted_later(dict(request_data), chunks, line))
                    self._waiting.add(task)
                    task.add_done_callback(self._waiting.discard)
                    return
                self._count(request_data, chunks, line)
            out = {"severity": "ERROR", "message": "llm usage", "llm_usage": line}
        except Exception as e:  # a logging fault must not change the refusal
            out = {"severity": "ERROR", "message": "llm usage record failed", "why": type(e).__name__}
        emit(out)

    @staticmethod
    def _count(request_data, chunks, line):
        try:
            line["input_tokens"], line["output_tokens"], line["cost_usd"] = counted_usage(request_data, chunks, line["model"])
            # a fallback only (the door asks the provider for its counts): the held words, so an estimate that leaves
            # out what never reached the stream as words (a thinking model's thinking)
            line["usage_known"], line["usage_from"], line["usage_estimate"] = True, "tokenizer", True
        except Exception:  # not knowable: zeros, and the record says so
            line["usage_known"], line["usage_from"] = False, None

    async def _counted_later(self, request_data, chunks, line):
        try:
            await asyncio.to_thread(self._count, request_data, chunks, line)
            out = {"severity": "ERROR", "message": "llm usage", "llm_usage": line}
        except Exception as e:
            out = {"severity": "ERROR", "message": "llm usage record failed", "why": type(e).__name__}
        emit(out)


def registered():
    """The usage record LiteLLM runs (config.yaml's callbacks), or None when this gateway writes none."""
    try:
        import litellm

        return next((cb for cb in list(getattr(litellm, "callbacks", None) or []) if isinstance(cb, Usage)), None)
    except Exception:
        return None


usage = Usage()
