"""DoorGuardrail: the bridge that runs the open guardrail's layers inside LiteLLM, for the open edition.

LiteLLM loads it from the door's config (guardrails: guardrail: doorguard.DoorGuardrail, mode [pre_call, post_call]). It
asks every layer through onedoorai.core.adapters.guard(), which fails closed (a raise, a timeout, an answer that is not
a verdict, or an incomplete check refuses the call), and:

- reads everything the door reads (onedoorai.litellm.text.everything: every message, the system prompt included, tools,
  embeddings input) for the rule check and Presidio, and the caller's turns only (text.caller) for the classifier;
- checks requests with every layer, and answers (the content, the model's reasoning and its tool calls' arguments) with
  the layers that read answers (rules, presidio);
- holds a streamed answer until the whole of it is checked, then lets it go or refuses it: checked chunk by chunk, no
  personal-data answer was caught (0 of 4); held, all were (4 of 4) (docs/GUARDRAIL-FINDINGS.md);
- refuses with the layer's name and the filters that matched, never the words: 400 "Content blocked by presidio
  (presidio: CREDIT_CARD)", or 503 with the type `guardrail_unavailable` when a layer could not be asked.

The layers: DOOR_GUARDRAILS (comma-separated guardrail adapters, default "rules,presidio"); DOOR_CLASSIFIER adds the
classifier (`qwen3guard-gen` or `prompt-guard-2`; `off`, the default, adds none). A layer that cannot be made stops the
door at start-up. When the classifier is off, every usage record says `prompt_injection: "off"` (usage.py), and the
dashboard shows "prompt injection not checked".

DOOR_LAYERS_IN_ORDER=1 (1.1.6, O1; off by default): the rule check and Presidio first, together, and the classifier only
when they pass, so a request they refuse never costs a classifier call. Verdicts are the same either way (the first
refusal in layer order, and the classifier comes last); only the time to a refusal and the classifier's load change.
"""
import asyncio
import json
import os
import time

from fastapi import HTTPException
from litellm.integrations.custom_guardrail import CustomGuardrail
from litellm.types.guardrails import GuardrailEventHooks

from ..core.adapters import GUARD_SECONDS, guard, load, refusal
from .text import MAX_TEXT, caller, everything, key_of, team_of

UNAVAILABLE = "guardrail_unavailable"
CLASSIFIERS = ("qwen3guard-gen", "prompt-guard-2")


def in_order(environ=os.environ):
    """DOOR_LAYERS_IN_ORDER=1: the classifier only after the other layers pass (O1)."""
    return (environ.get("DOOR_LAYERS_IN_ORDER") or "").strip() == "1"


def classifier_setting(environ=os.environ):
    """The classifier the door runs ("off", or a model name), from DOOR_CLASSIFIER."""
    value = (environ.get("DOOR_CLASSIFIER") or "off").strip().lower()
    if value not in ("off",) + CLASSIFIERS:
        raise ValueError(f"DOOR_CLASSIFIER is '{value}': use off, {', '.join(CLASSIFIERS)}")
    return value


def layers(environ=os.environ):
    """The guardrail adapters the door runs, in order: DOOR_GUARDRAILS, then the classifier when DOOR_CLASSIFIER names one."""
    names = [n.strip() for n in (environ.get("DOOR_GUARDRAILS") or "rules,presidio").split(",") if n.strip()]
    if not names:
        raise ValueError("DOOR_GUARDRAILS names no guardrail: the door does not run without one")
    model = classifier_setting(environ)
    made = [load("guardrail", n) for n in names if n != "classifier"]
    if model != "off" or "classifier" in names:
        made.append(load("guardrail", "classifier", model=None if model == "off" else model))
    return made


class GuardrailUnavailable(HTTPException):
    """503: a layer could not be asked, so the call is refused. `type` is what LiteLLM's proxy puts in the error's type."""
    type = UNAVAILABLE


def answer_text(response):
    """What a model answered, to check: the content, its reasoning and thinking, and its tool calls' arguments."""
    out = []
    for choice in getattr(response, "choices", None) or []:
        m = getattr(choice, "message", None)
        out += [getattr(m, "content", None) or "", getattr(m, "reasoning_content", None) or ""]
        for block in getattr(m, "thinking_blocks", None) or []:
            out.append((block.get("thinking") if isinstance(block, dict) else getattr(block, "thinking", "")) or "")
        for call in getattr(m, "tool_calls", None) or []:
            f = getattr(call, "function", None) or (call.get("function") if isinstance(call, dict) else None)
            out.append((getattr(f, "arguments", None) if not isinstance(f, dict) else f.get("arguments")) or "")
    return "\n".join(t for t in out if isinstance(t, str) and t)


def chunk_text(chunk):
    out = []
    for choice in getattr(chunk, "choices", None) or []:
        d = getattr(choice, "delta", None)
        out += [getattr(d, "content", None) or "", getattr(d, "reasoning_content", None) or ""]
        for call in getattr(d, "tool_calls", None) or []:
            f = getattr(call, "function", None)
            out.append(getattr(f, "arguments", None) or "")
    return "".join(t for t in out if isinstance(t, str))


class DoorGuardrail(CustomGuardrail):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.layers = layers()
        self.in_order = in_order()
        from . import text

        # what every usage record says: "off", or the classifier's model when a classifier layer runs
        text.PROMPT_INJECTION = next((getattr(g, "model", "on") for g in self.layers if g.name == "classifier"), "off")
        print(json.dumps({"severity": "INFO", "message": "door guardrail layers",
                          "layers": [g.name for g in self.layers], "prompt_injection": text.PROMPT_INJECTION,
                          **({"in_order": True} if self.in_order else {})}), flush=True)
        for g in self.layers:
            if getattr(g, "broken", None):
                print(json.dumps({"severity": "ERROR", "message": "door guardrail self-test failed", "layer": g.name,
                                  "why": g.broken, "effect": "every call is refused (503 guardrail_unavailable)"}), flush=True)

    async def check(self, door_text, caller_text, direction, data):
        """Every layer for this direction, together; the first refusal in layer order, or None. In order (O1): the
        classifier only when the other layers passed."""
        team, key = team_of(data) or "", key_of(data)
        asked = [g for g in self.layers if direction in getattr(g, "directions", ("request", "response"))]
        groups = [asked]
        if getattr(self, "in_order", False):
            groups = [[g for g in asked if g.name != "classifier"], [g for g in asked if g.name == "classifier"]]
        for group in groups:
            # a layer that reads the caller's words only gets them on a request; an answer is the model's, read whole
            texts = [caller_text if getattr(g, "reads", "door") == "caller" and direction == "request" else door_text
                     for g in group]
            # a layer with rules of its own for one key (Bedrock: the eval team's judge) is asked as that key
            whom = [key if key and getattr(g, "keyed", None) and g.keyed(key) else team for g in group]
            verdicts = await asyncio.gather(*(guard(g, t, direction=direction, team=w, timeout=getattr(g, "seconds", GUARD_SECONDS))
                                              if t.strip() else _allowed() for g, t, w in zip(group, texts, whom)))
            for g, v in zip(group, verdicts):
                if not (v.allowed and v.complete):
                    return g, v
        return None

    def refused(self, found, direction):
        g, v = found
        if v.unavailable:
            print(json.dumps({"severity": "ERROR", "message": f"door guardrail unavailable: {g.name}", "why": v.detail,
                              "direction": direction}), flush=True)
            return GuardrailUnavailable(503, {"error": f"Content blocked by {g.name} ({g.name}: {UNAVAILABLE})", "type": UNAVAILABLE})
        return HTTPException(400, {"error": refusal(g.name, v)})

    async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):
        if self.should_run_guardrail(data=data, event_type=GuardrailEventHooks.pre_call) is not True:
            return data
        text = everything(data)
        if not text:
            raise HTTPException(400, {"error": "there is no text to check"})
        if len(text) > MAX_TEXT:
            raise HTTPException(400, {"error": f"the request has {len(text)} characters; at most {MAX_TEXT} can be checked"})
        found = await self.check(text, caller(data), "request", data)
        if found:
            raise self.refused(found, "request")
        return data

    async def async_post_call_success_hook(self, data, user_api_key_dict, response):
        if self.should_run_guardrail(data=data, event_type=GuardrailEventHooks.post_call) is not True:
            return response
        text = answer_text(response)
        if not text.strip():  # a blank answer (a model that spent its allowance thinking): nothing to check
            return response
        found = await self.check(text, "", "response", data)
        if found:
            raise self.refused(found, "response")
        return response

    async def async_post_call_streaming_iterator_hook(self, user_api_key_dict, response, request_data):
        """Holds every chunk until the whole answer is checked: then sends them all, or refuses. A refused answer gets
        its usage record here (LiteLLM writes none for a stream refused by a guardrail)."""
        if self.should_run_guardrail(data=request_data, event_type=GuardrailEventHooks.post_call) is not True:
            async for chunk in response:
                yield chunk
            return
        held, seen, started = [], [], time.monotonic()
        async for chunk in response:
            held.append(chunk)
            seen.append(chunk_text(chunk))
        text = "".join(seen)
        found = await self.check(text, "", "response", request_data) if text.strip() else None
        if found:
            error = self.refused(found, "streamed answer")
            _record_refusal(request_data, error, held, time.monotonic() - started)
            raise error
        for chunk in held:
            yield chunk


async def _allowed():
    from ..core.adapters import Verdict

    return Verdict(allowed=True, complete=True)


def _record_refusal(request_data, exception, chunks, seconds):
    try:
        from .usage import registered

        usage = registered()
        if usage is not None:
            usage.refused_stream(request_data, exception, chunks, seconds)
    except Exception:  # a logging fault must not change the refusal
        pass
