"""Model Armor on everything a caller sends and everything a model answers: the guardrail of the Google Cloud edition.

Moved here in 1.1.3 from onedoorai.litellm.armor, which stays as a name for this module, so configs that load
armor.FullArmor keep working unchanged. Two ways in:

- FullArmor: the LiteLLM guardrail the gateway runs (below; needs LiteLLM).
- ModelArmor: the adapter (onedoorai.guardrail entry point "model-armor"): one check of one text, through
  onedoorai.core.adapters.guard(), which fails closed. Standard library only.

LiteLLM's own Model Armor guardrail (1.108.15) shows Model Armor only the last block of user messages, takes a check that
was skipped for a pass, and does not read embeddings input or a model's reasoning. This one:

- reads every message (system, user, assistant, tool), embeddings input, tools, the response format and stop words;
- refuses a request too long to be checked whole;
- refuses when Model Armor did not run, or skipped, any filter (no full check, no call), for questions and for answers;
- reads a model's reasoning with its answer;
- names the guardrail and the filters that matched in its refusal, e.g. "(modelarmor: sdp, pi_and_jailbreak)";
- when Model Armor cannot be asked (unreachable, an error, a timeout), refuses at once with 503 and the type
  `guardrail_unavailable` ("Content blocked by Model Armor (modelarmor: guardrail_unavailable)"), on every path: questions,
  answers, streamed answers. LiteLLM 1.110.3 answers 500 for these (and its apply_guardrail lets the call through), so a
  caller could not tell an outage from a fault, and evaluators retried until their time ran out (since 1.1.4).

The rest (the call to Model Armor, streamed answers held until checked, failing closed) is LiteLLM's. A streamed answer
it refuses gets its usage record here (see async_post_call_streaming_iterator_hook).
"""
import asyncio
import contextvars
import json
import os
import time

from ...core.adapters import Verdict
from ...litellm.text import FIELDS, FORMAT, MAX_TEXT, OPAQUE, WITH_NAMES, everything, incomplete, team_of, words  # noqa: F401
from .. import _google

try:  # inside a LiteLLM proxy (onedoorai[litellm]): FullArmor. The ModelArmor adapter below needs only the standard library.
    from fastapi import HTTPException
    from litellm.proxy.guardrails.guardrail_hooks.model_armor.model_armor import ModelArmorAPIError, ModelArmorGuardrail
    from litellm.types.guardrails import GuardrailEventHooks
except ImportError:
    ModelArmorGuardrail = None

# Safety rules per team: {team: template}; a team not named uses the template in the settings. The template is chosen for
# each request from the caller's team and held in a per-request value, so concurrent calls never mix.
TEMPLATES = json.loads(os.environ.get("ARMOR_TEMPLATES") or "{}")
PROVIDER_TOOLS = json.loads(os.environ.get("PROVIDER_TOOLS") or "{}")  # {team: [google_search, ...]}: allowed by request
_template = contextvars.ContextVar("armor_template", default=None)
# the refusal of the streamed answer being checked, if any: {"exception": HTTPException}; one per stream
_refusal = contextvars.ContextVar("armor_stream_refusal", default=None)




ADAPTER = "modelarmor"  # how a refusal names this guardrail
UNAVAILABLE = "guardrail_unavailable"  # the refusal's type, and its why, when the guardrail could not be asked


def unavailable_detail(source):
    """The refusal's body when Model Armor cannot be asked: the words the contract promises (`blocked`, the guardrail,
    why), and the type that tells it apart from a match."""
    words = "Response blocked by Model Armor" if source == "model_response" else "Content blocked by Model Armor"
    return {"error": f"{words} ({ADAPTER}: {UNAVAILABLE})", "type": UNAVAILABLE}


# Model Armor's filter results, by the key each result carries, and the name a refusal gives the filter
FILTERS = {"raiFilterResult": "rai", "sdpFilterResult": "sdp", "piAndJailbreakFilterResult": "pi_and_jailbreak",
           "maliciousUriFilterResult": "malicious_uris", "csamFilterFilterResult": "csam",
           "virusScanFilterResult": "virus_scan"}


def matched(answer):
    """The filters that matched in a Model Armor answer, in a stable order: ("sdp", "rai.dangerous", ...). Responsible
    AI matches name their category (rai.dangerous, rai.harassment, ...). Never the words that matched."""
    found = []
    results = ((answer or {}).get("sanitizationResult") or {}).get("filterResults") or {}
    entries = list(results.values()) if isinstance(results, dict) else results if isinstance(results, list) else []
    for entry in entries:
        for key, result in (entry.items() if isinstance(entry, dict) else ()):
            name = FILTERS.get(key)
            if not name or not isinstance(result, dict):
                continue
            if name == "sdp":
                hit = any((result.get(k) or {}).get("matchState") == "MATCH_FOUND" for k in ("inspectResult", "deidentifyResult"))
            else:
                hit = result.get("matchState") == "MATCH_FOUND"
            if not hit:
                continue
            kinds = sorted(k for k, v in (result.get("raiFilterTypeResults") or {}).items()
                           if isinstance(v, dict) and v.get("matchState") == "MATCH_FOUND") if name == "rai" else []
            found += [f"rai.{k}" for k in kinds] or [name]
    return tuple(sorted(set(found), key=found.index))


def named(message, answer, why=None):
    """A refusal's message that names the guardrail and what matched (or why the check did not count)."""
    parts = list(matched(answer)) + ([why] if why else [])
    return f"{message} ({ADAPTER}: {', '.join(parts)})" if parts else message


NOTHING_TO_CHECK = {"sanitizationResult": {"filterMatchState": "NO_MATCH_FOUND", "invocationResult": "SUCCESS",
                                         "filterResults": {"blank": {"executionState": "EXECUTION_SUCCESS"}}}}


if ModelArmorGuardrail is not None:  # the LiteLLM guardrail, only where LiteLLM is
    class GuardrailUnavailable(HTTPException):
        """503: Model Armor could not be asked, so the call is refused (fail closed). `type` is what LiteLLM's proxy puts
        in the error's `type` field (proxy_exception_from_http_exception reads it)."""
        type = UNAVAILABLE

        def __init__(self, source, why):
            super().__init__(503, unavailable_detail(source))
            self.why = why

    class FullArmor(ModelArmorGuardrail):
        @property
        def template_id(self):
            return _template.get() or self._default_template

        @template_id.setter
        def template_id(self, value):
            self._default_template = value

        async def make_model_armor_request(self, *args, request_data=None, **kwargs):
            content = kwargs.get("content", args[0] if args else None)
            source = kwargs.get("source", args[1] if len(args) > 1 else "user_prompt")
            if source == "model_response" and not (content or "").strip() and not kwargs.get("file_bytes"):
                # a blank answer (the model spent its allowance thinking): Model Armor refuses empty text with a 400, which
                # LiteLLM turns into a 500 for the caller. There are no words to check, so it passes as checked.
                return NOTHING_TO_CHECK
            token = _template.set(TEMPLATES.get(team_of(request_data)))
            try:
                return await super().make_model_armor_request(*args, request_data=request_data, **kwargs)
            except HTTPException:
                raise
            except Exception as e:  # unreachable, an error answer, a timeout: refused at once, and told apart from a match
                if not isinstance(e, ModelArmorAPIError):  # LiteLLM logs its own "Model Armor API error" line for those
                    print(json.dumps({"severity": "ERROR", "message": f"Model Armor API error ({type(e).__name__}): the "
                                      f"guardrail is unavailable, the call is refused ({UNAVAILABLE})"}), flush=True)
                raise GuardrailUnavailable(source, type(e).__name__) from None
            finally:
                _template.reset(token)

        # LiteLLM runs only the hooks it finds in the class itself, not inherited ones: without these lines a streamed answer
        # would go out unchecked. gateways/litellm/gateway/tests/integration proves it does not.
        async_moderation_hook = ModelArmorGuardrail.async_moderation_hook
        async_post_call_success_hook = ModelArmorGuardrail.async_post_call_success_hook
        apply_guardrail = ModelArmorGuardrail.apply_guardrail

        async def async_post_call_streaming_iterator_hook(self, user_api_key_dict, response, request_data):
            """LiteLLM's streamed answer check (held until Model Armor has seen it all), unchanged for the caller, plus one
            usage record when it refuses the answer.

            Works around LiteLLM 1.110.3: its streaming hook (proxy/guardrails/guardrail_hooks/model_armor/model_armor.py,
            _moderated_stream, about lines 1258 to 1292) yields a refusal as a terminal error item rather than raising it, so
            no logging hook runs for the call and its spent tokens had no record. Remove when LiteLLM logs such a call."""
            chunks, refusal, started = [], {}, time.monotonic()

            async def kept():
                async for chunk in response:
                    chunks.append(chunk)
                    yield chunk

            token = _refusal.set(refusal)
            try:
                async for item in ModelArmorGuardrail.async_post_call_streaming_iterator_hook(self, user_api_key_dict, kept(), request_data):
                    if refusal.get("exception") is not None and not refusal.get("recorded"):
                        refusal["recorded"] = True
                        self._record_refusal(request_data, refusal["exception"], chunks, time.monotonic() - started)
                    yield item
            finally:
                try:
                    _refusal.reset(token)
                except ValueError:  # closed from another context: nothing of ours is left in it
                    pass

        @staticmethod
        def _record_refusal(request_data, exception, chunks, seconds):
            try:
                from ...litellm.usage import registered

                usage = registered()
                if usage is not None:
                    usage.refused_stream(request_data, exception, chunks, seconds)
            except Exception:  # a logging fault must not change the refusal
                pass

        def _stream_error_items(self, exc, *, surface):
            # every refusal of a streamed answer (a match, an incomplete check, Model Armor unreachable) is framed here
            refusal = _refusal.get()
            if refusal is not None and refusal.get("exception") is None:
                refusal["exception"] = exc
            return super()._stream_error_items(exc, surface=surface)

        def __init__(self, **kwargs):
            super().__init__(**kwargs)
            missing = [n for n, v in vars(ModelArmorGuardrail).items()
                       if n.startswith("async_") and callable(v) and n not in vars(FullArmor)]
            if missing or not self.use_native_lifecycle_hooks:  # a new LiteLLM: look at it before it runs
                raise RuntimeError("LiteLLM's Model Armor guardrail has changed; armor.py must be reviewed: " + ", ".join(missing))

        def _build_block_error_detail(self, message, armor_response):
            # every refusal LiteLLM's guardrail makes (answers, streamed answers) is worded here: it names the filters
            why = incomplete(armor_response) if isinstance(armor_response, dict) else None
            return super()._build_block_error_detail(named(message, armor_response, why), armor_response)

        def _should_block_content(self, armor_response, allow_sanitization=False):
            return bool(incomplete(armor_response)) or super()._should_block_content(armor_response, allow_sanitization)

        def _extract_content_from_response(self, response):
            text = [super()._extract_content_from_response(response) or ""]
            for choice in getattr(response, "choices", None) or []:
                message = getattr(choice, "message", None)
                text.append(getattr(message, "reasoning_content", None) or "")
                for block in getattr(message, "thinking_blocks", None) or []:
                    text.append((block.get("thinking") if isinstance(block, dict) else getattr(block, "thinking", "")) or "")
            return "\n".join(t for t in text if t)

        async def async_pre_call_hook(self, user_api_key_dict, cache, data, call_type):
            if self.should_run_guardrail(data=data, event_type=GuardrailEventHooks.pre_call) is not True:
                return data
            if PROVIDER_TOOLS:  # the filter let provider tools through for some team: only that team may use them
                from ...litellm.guard import provider_tool

                asked = {provider_tool(t) for t in data.get("tools") or []} - {None}
                refused = sorted(asked - set(PROVIDER_TOOLS.get(team_of(data)) or []))
                if refused:
                    raise HTTPException(400, {"error": "not allowed: the provider's " + ", ".join(refused) + " is not allowed for this team"})
            text = everything(data)
            if not text:
                raise HTTPException(400, {"error": "there is no text to check"})
            if len(text) > MAX_TEXT:
                raise HTTPException(400, {"error": f"the request has {len(text)} characters; at most {MAX_TEXT} can be checked"})
            # no check, no call: make_model_armor_request refuses with GuardrailUnavailable (503) when it cannot ask
            answer = await self.make_model_armor_request(content=text, source="user_prompt", request_data=data)
            if self._should_block_content(answer):
                raise HTTPException(400, {"error": named("Content blocked by Model Armor", answer, incomplete(answer))})
            return data


class ModelArmor:
    """The guardrail adapter: one Model Armor check of one text, as the core asks (onedoorai.core.adapters.guard, which
    refuses on a raise, a timeout or an incomplete check). The template is the team's rule set (rule_set, else
    ARMOR_TEMPLATES for the team, else the default template); the identity is the service's own (metadata server)."""

    name = "model-armor"
    cloud = "gcp"  # the cloud it belongs to (shown by the dashboard; None: any cloud)

    def __init__(self, project=None, location=None, template=None, templates=None, endpoint=None, http=None, token=None,
                 max_characters=None):
        self.project = project or os.environ.get("ARMOR_PROJECT")
        self.location = location or os.environ.get("ARMOR_LOCATION")
        self.template = template or os.environ.get("ARMOR_TEMPLATE")
        self.templates = templates if templates is not None else TEMPLATES
        self.endpoint = (endpoint or os.environ.get("ARMOR_ENDPOINT") or f"https://modelarmor.{self.location}.rep.googleapis.com").rstrip("/")
        self._http = _google.authed(http or _google.request, token or _google.token)
        self.max_characters = int(max_characters or MAX_TEXT)

    def _call(self, text, direction, team, rule_set):
        template = rule_set or self.templates.get(team) or self.template
        if direction == "request":
            verb, body = "sanitizeUserPrompt", {"userPromptData": {"text": text}}
        else:
            verb, body = "sanitizeModelResponse", {"modelResponseData": {"text": text}}
        url = f"{self.endpoint}/v1/projects/{self.project}/locations/{self.location}/templates/{template}:{verb}"
        return json.loads(self._http("POST", url, body, timeout=10)[1] or b"{}")

    async def check(self, text, *, direction, team, rule_set=None):
        if not (text or "").strip():  # Model Armor refuses empty text; there are no words to check
            return Verdict(allowed=True, complete=True)
        answer = await asyncio.to_thread(self._call, text, direction, team, rule_set)
        why = incomplete(answer)
        result = answer.get("sanitizationResult") or {}
        hit = result.get("filterMatchState") == "MATCH_FOUND"
        found = matched(answer)
        return Verdict(allowed=not (hit or found) and why is None, complete=why is None, filters=found, detail=why or "")
