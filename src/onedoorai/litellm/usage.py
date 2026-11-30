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
"""
import asyncio
import json
import os
import re
from collections import OrderedDict

from litellm.integrations.custom_logger import CustomLogger


def told(kwargs):
    """What the request filter told the usage record: its x-onedoor-* headers (callers cannot set them)."""
    headers = ((kwargs.get("litellm_params") or {}).get("proxy_server_request") or {}).get("headers") or {}
    return {k[len("x-onedoor-"):].replace("-", "_"): v for k, v in headers.items() if k.lower().startswith("x-onedoor-")}


# LiteLLM's names for an error, by HTTP status: what a whole call's record says (LiteLLM maps its exceptions this way).
# Used for a streamed failure whose exception LiteLLM 1.110.3 has not mapped (a VertexAIError, say).
ERROR_NAMES = {400: "BadRequestError", 401: "AuthenticationError", 403: "PermissionDeniedError", 404: "NotFoundError",
               408: "Timeout", 422: "UnprocessableEntityError", 429: "RateLimitError", 500: "InternalServerError",
               502: "APIConnectionError", 503: "ServiceUnavailableError", 504: "Timeout"}
# A refusal names the guardrail and what matched, at the end of its message: "... (modelarmor: sdp, pi_and_jailbreak)"
NAMED = re.compile(r"\((modelarmor): ([A-Za-z0-9_., -]+)\)")


def filters(message):
    """The filters a refusal's message names, or None when it names none. Never any other part of the message."""
    found = NAMED.findall(str(message or ""))
    return [f.strip() for f in found[-1][1].split(",") if f.strip()] if found else None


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


def record(kwargs, ok):
    p = kwargs.get("standard_logging_object") or {}
    filt = told(kwargs)
    meta, hidden = p.get("metadata") or {}, p.get("hidden_params") or {}
    base = str(p.get("api_base") or hidden.get("api_base") or "")
    where = re.search(r"/projects/([^/]+)/locations/([^/]+)/", base)
    error = p.get("error_information") or {}
    # a tool call (MCP): LiteLLM 1.110 keeps it in the logging object's metadata
    tool = meta.get("mcp_tool_call_metadata") or p.get("mcp_tool_call_metadata") or kwargs.get("mcp_tool_call_metadata") or {}
    return {
        "schema": 2,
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
        "location": where.group(2) if where else None,
        "input_tokens": p.get("prompt_tokens"),
        "output_tokens": p.get("completion_tokens"),
        "cost_usd": p.get("response_cost"),
        "seconds": p.get("response_time"),
        "error": error.get("error_class"),
        "error_code": str(error.get("error_code") or "") or None,
        "filters": None if ok else filters(error.get("error_message")),  # a refusal's matched filters, by name only
    }


def failed_record(request_data, exception):
    """The record of a call that failed upstream, from what the proxy hands its failure hook. LiteLLM has taken its
    logging object out of request_data by then, and lifted the standard logging object into it, when it had one."""
    kwargs = {"standard_logging_object": request_data.get("standard_logging_object") or {},
              "litellm_params": {"proxy_server_request": request_data.get("proxy_server_request") or {}}}
    line = record(kwargs, False)
    meta = request_data.get("metadata") or request_data.get("litellm_metadata") or {}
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


def answer_usage(chunks, model):
    """(input tokens, output tokens, cost in USD) of a streamed answer that was held and refused: the model was called
    and its tokens spent. Only what the chunks carry (a provider sends its counts with the last chunk), priced from
    LiteLLM's local price list; zeros when they carry none. Nothing is counted here: a tokenizer could block the call."""
    used = next((u for u in (getattr(c, "usage", None) for c in reversed(list(chunks))) if u), None)
    if used is None:
        return 0, 0, 0.0
    get = used.get if isinstance(used, dict) else lambda k, d=None: getattr(used, k, d)
    tokens = int(get("prompt_tokens", 0) or 0), int(get("completion_tokens", 0) or 0)
    try:
        import litellm

        cost = sum(litellm.cost_per_token(model=model, prompt_tokens=tokens[0], completion_tokens=tokens[1]))
    except Exception:  # a model with no price
        cost = 0.0
    return tokens[0], tokens[1], float(cost)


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
        print(json.dumps(line), flush=True)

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
        print(json.dumps(line), flush=True)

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
            line["input_tokens"], line["output_tokens"], line["cost_usd"] = answer_usage(chunks, line["model"])
            line["seconds"] = round(float(seconds), 4) if seconds else 0.0
            if not line["model"]:  # the provider model as the answer names it, when the deployment was not found
                line["model"] = next((getattr(c, "model", None) for c in chunks if getattr(c, "model", None)), None)
            out = {"severity": "ERROR", "message": "llm usage", "llm_usage": line}
        except Exception as e:  # a logging fault must not change the refusal
            out = {"severity": "ERROR", "message": "llm usage record failed", "why": type(e).__name__}
        print(json.dumps(out), flush=True)


def registered():
    """The usage record LiteLLM runs (config.yaml's callbacks), or None when this gateway writes none."""
    try:
        import litellm

        return next((cb for cb in list(getattr(litellm, "callbacks", None) or []) if isinstance(cb, Usage)), None)
    except Exception:
        return None


usage = Usage()
