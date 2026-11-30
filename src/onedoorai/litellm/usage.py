"""One structured log line per call: who, which model, where, how many tokens, what it cost. Never the prompt or the
answer. Cloud Logging keeps it, and a log sink copies it to BigQuery for chargeback.

The fields are the contract (docs/CONTRACT.md). Version 2 adds cloud,
gateway, door and task; version 1 readers ignore them.

A failed call is recorded once. LiteLLM 1.110 reports a whole failure to async_log_failure_event, but a streamed call
that fails upstream (a 429 from the provider, say) reaches only the proxy's async_post_call_failure_hook; both are
handled, and the call id keeps a call that reaches both from being recorded twice.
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
    }


def failed_record(request_data, exception):
    """The record of a call that failed upstream, from what the proxy hands its failure hook. LiteLLM has taken its
    logging object out of request_data by then, and lifted the standard logging object into it, when it had one."""
    kwargs = {"standard_logging_object": request_data.get("standard_logging_object") or {},
              "litellm_params": {"proxy_server_request": request_data.get("proxy_server_request") or {}}}
    line = record(kwargs, False)
    meta = request_data.get("metadata") or request_data.get("litellm_metadata") or {}
    line.update({  # what the standard logging object did not have, from the proxy's own request data
        "call_id": line["call_id"] or request_data.get("litellm_call_id"),
        "team": line["team"] or meta.get("user_api_key_team_alias"),
        "key": line["key"] or meta.get("user_api_key_alias"),
        "name": line["name"] or meta.get("model_group") or request_data.get("model"),
        "error": line["error"] or type(exception).__name__,
        "error_code": line["error_code"] or str(getattr(exception, "status_code", "") or "") or None,
    })
    return line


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


usage = Usage()
