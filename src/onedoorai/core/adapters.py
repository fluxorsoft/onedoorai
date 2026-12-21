"""The adapter interface: six kinds, found by Python entry points, chosen in the catalogue by name.

  kind             entry-point group              Google Cloud adapter (installed with onedoorai)
  model_provider   onedoorai.model_provider       vertex          onedoorai.adapters.model_provider.vertex:Vertex
  guardrail        onedoorai.guardrail            model-armor     onedoorai.adapters.guardrail.model_armor:ModelArmor
  identity         onedoorai.identity             google          onedoorai.adapters.identity.google:GoogleIdentity
  cost_sink        onedoorai.cost_sink            bigquery        onedoorai.adapters.cost_sink.bigquery:BigQuery
  evidence_store   onedoorai.evidence_store       gcs             onedoorai.adapters.evidence_store.gcs:CloudStorage
  key_store        onedoorai.key_store            secret-manager  onedoorai.adapters.key_store.secret_manager:SecretManager

Also installed (since 1.1.4), for the open edition: cost_sink `postgres` (onedoorai[postgres]) and evidence_store `files`.
Since 1.1.5: key_store `files`; evidence_store `s3`; model_provider `gemini` and `ollama`; guardrail `rules`, `presidio`
and `classifier` (the open guardrail, run together by the door's bridge, onedoorai.litellm.guardrail).
The AWS edition: model_provider `bedrock`, key_store `aws-secrets-manager`, guardrail `bedrock-guardrails` (off by
default; asked through the same bridge); evidence_store `s3` and cost_sink `postgres` serve it as they are.
The Azure edition (1.1.9): model_provider `azure-openai`, guardrail `azure-content-safety` (off by default; the same
bridge), evidence_store `azure-blob`, key_store `azure-key-vault`; cost_sink `postgres` serves it as it is.

Another package adds an adapter by naming its class under one of these groups in its own pyproject.toml; the core never
names a package. The settings choose one adapter per kind (catalogue `adapters:`, schema 3; each kind defaults to the
Google Cloud adapter, which is what 1.1 does), and the settings rules refuse a name this release does not install.

Rules the core enforces, whatever the adapter does:
- Fail closed (guardrail): guard() is the only way the core asks a guardrail. A raise, a timeout, an answer that is not a
  Verdict, or a check that was not complete refuses the call; text longer than the adapter can check is refused before.
  A guardrail that could not be asked (a raise, a timeout, an answer that is not a Verdict) is marked `unavailable`, so
  the door can say so (503 `guardrail_unavailable`) rather than report a match.
- A cost sink never fails a call: write_cost() counts and logs the sink's failure and returns.
- An evidence store refuses to overwrite (EvidenceExists); the gate exits 2 when evidence cannot be stored.
- Adapters get references (a secret's name, a bucket), never secret values, in their settings.
"""
import asyncio
import functools
import json
import sys
from dataclasses import dataclass, field
from importlib.metadata import EntryPoint, entry_points
from typing import Iterable, Literal, Mapping, Protocol, runtime_checkable

KINDS = {
    "model_provider": "onedoorai.model_provider",
    "guardrail": "onedoorai.guardrail",
    "identity": "onedoorai.identity",
    "cost_sink": "onedoorai.cost_sink",
    "evidence_store": "onedoorai.evidence_store",
    "key_store": "onedoorai.key_store",  # since 1.1.5
}
# what a catalogue with no adapters block gets: the Google Cloud edition, as in 1.1
DEFAULTS = {"model_provider": "vertex", "guardrail": "model-armor", "identity": "google", "cost_sink": "bigquery",
            "evidence_store": "gcs", "key_store": "secret-manager"}


class AdapterError(Exception):
    """The adapter could not do its job."""


class SettingsError(AdapterError):
    """The settings ask for something the adapter cannot serve: the plan stops."""


class Unauthenticated(AdapterError):
    """Identity: the token is not valid (401)."""


class IdentityUnavailable(AdapterError):
    """Identity: the issuer's keys cannot be had (none published or fetched yet): 503 identity_unavailable, never a
    pass. Since 1.1.6."""


class EvidenceExists(AdapterError):
    """Evidence store: something is already stored there; evidence is never overwritten."""


# ---- 1. model provider --------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Deployment:
    model_name: str            # the door's model name, "<team>-<alias>"
    litellm_params: Mapping    # what LiteLLM needs to call it; secrets by reference only
    model_info: Mapping = field(default_factory=dict)  # facts evaluators are shown: base_model, context, prices
    order: int = 1             # failover order


@runtime_checkable
class ModelProvider(Protocol):
    name: str

    def check(self, model: str, locations: list) -> list: ...       # reasons to refuse; [] = fine

    def deployments(self, team: str, alias: str, model: str, locations: list) -> list: ...

    def price(self, model: str, location: str): ...                  # (USD per input token, per output token) or None


# ---- 2. guardrail -------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Verdict:
    allowed: bool
    complete: bool             # every filter ran over all the text; False refuses (fail closed)
    filters: tuple = ()        # the filters that matched, e.g. ("sdp",); never the words
    detail: str = ""           # no user text in here
    unavailable: bool = False  # the guardrail could not be asked (a raise, a timeout, no verdict): refused as
                               # "unavailable", not "blocked" by a filter (since 1.1.4; the door answers 503)


@runtime_checkable
class Guardrail(Protocol):
    name: str
    max_characters: int        # longer text is refused before the check

    async def check(self, text: str, *, direction: Literal["request", "response"], team: str,
                    rule_set=None) -> Verdict: ...                   # may raise: any raise refuses


# ---- 3. identity --------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Principal:
    subject: str
    email: str = None
    groups: tuple = ()
    # "unresolved" (1.1.6, the oidc adapter): the adapter verified the token and does not say who the caller is; the
    # agent path and the key desk each decide from their own list (agents' map, team members), never from claims
    kind: Literal["person", "agent", "service", "unresolved"] = "person"
    issuer: str = None  # 1.1.6: the catalogue's name of the OIDC issuer that signed the token (None: Google)
    claims: dict = field(default=None, compare=False, hash=False, repr=False)  # 1.1.6: the verified claims (OIDC)


@runtime_checkable
class Identity(Protocol):
    name: str

    def verify(self, token: str, audience: str) -> Principal: ...    # raises Unauthenticated


# ---- 4. cost sink -------------------------------------------------------------------------------------------------------
@runtime_checkable
class CostSink(Protocol):
    name: str

    def write(self, record: Mapping) -> None: ...                     # write_cost() wraps it: never raises into a call

    def query(self, *, team=None, task_prefix=None, since=None) -> Iterable: ...

    # Optional (since 1.1.4, not part of the protocol check): aggregate(kind, *, team=None, since=None, prefixes=None)
    # adds the records up in the sink ("refusals", "by_task_prefix"; docs/CONTRACT.md section 6). Readers fall back to
    # query() and add up themselves when a sink has none.


# ---- 5. evidence store --------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class EvidenceRef:
    alias: str
    run_id: str                # "<utc>-<settings digest>"
    uri: str


@runtime_checkable
class EvidenceStore(Protocol):
    name: str

    def log_dir(self, alias: str, run_id: str) -> str: ...            # where Inspect writes (gs://, file://)

    def put(self, alias: str, run_id: str, files: Mapping) -> EvidenceRef: ...   # raises EvidenceExists

    def list(self, alias=None) -> Iterable: ...

    def get(self, uri: str) -> bytes: ...


# ---- 6. key store (since 1.1.5) -----------------------------------------------------------------------------------------
@runtime_checkable
class KeyStore(Protocol):
    name: str

    def write(self, where: str, value: str, secret: str = "llm-gateway-key") -> str: ...   # the new version's id

    def read(self, where: str, secret: str): ...                     # the newest value, or None when there is none

    def retire(self, where: str, secret: str, gone: set) -> list: ...  # versions whose value's SHA-256 is in gone, made
                                                                       # unreadable; returns their ids


PROTOCOLS = {"model_provider": ModelProvider, "guardrail": Guardrail, "identity": Identity, "cost_sink": CostSink,
             "evidence_store": EvidenceStore, "key_store": KeyStore}


# ---- the registry -------------------------------------------------------------------------------------------------------
# the adapters that ship with onedoorai, as pyproject.toml registers them; also found where the package runs from its source
# (the gateway image puts src/onedoorai on the path without installing it)
BUILT_IN = {
    "model_provider": {"vertex": "onedoorai.adapters.model_provider.vertex:Vertex",
                       "gemini": "onedoorai.adapters.model_provider.gemini:Gemini",
                       "ollama": "onedoorai.adapters.model_provider.ollama:Ollama",
                       "vllm": "onedoorai.adapters.model_provider.vllm:Vllm",
                       "bedrock": "onedoorai.adapters.model_provider.bedrock:Bedrock",
                       "azure-openai": "onedoorai.adapters.model_provider.azure_openai:AzureOpenAI"},
    "guardrail": {"model-armor": "onedoorai.adapters.guardrail.model_armor:ModelArmor",
                  "rules": "onedoorai.adapters.guardrail.rules:Rules",
                  "presidio": "onedoorai.adapters.guardrail.presidio:Presidio",
                  "classifier": "onedoorai.adapters.guardrail.classifier:Classifier",
                  "bedrock-guardrails": "onedoorai.adapters.guardrail.bedrock_guardrails:BedrockGuardrails",
                  "azure-content-safety": "onedoorai.adapters.guardrail.azure_content_safety:AzureContentSafety"},
    "identity": {"google": "onedoorai.adapters.identity.google:GoogleIdentity",
                 "oidc": "onedoorai.adapters.identity.oidc:OidcIdentity"},
    "cost_sink": {"bigquery": "onedoorai.adapters.cost_sink.bigquery:BigQuery",
                  "postgres": "onedoorai.adapters.cost_sink.postgres:Postgres"},
    "evidence_store": {"gcs": "onedoorai.adapters.evidence_store.gcs:CloudStorage",
                       "files": "onedoorai.adapters.evidence_store.files:Files",
                       "s3": "onedoorai.adapters.evidence_store.s3:S3",
                       "azure-blob": "onedoorai.adapters.evidence_store.azure_blob:AzureBlob"},
    "key_store": {"secret-manager": "onedoorai.adapters.key_store.secret_manager:SecretManager",
                  "files": "onedoorai.adapters.key_store.files:Files",
                  "aws-secrets-manager": "onedoorai.adapters.key_store.aws_secrets_manager:AwsSecretsManager",
                  "azure-key-vault": "onedoorai.adapters.key_store.azure_key_vault:AzureKeyVault"},
}


def installed(kind):
    """{name: entry point} of the adapters of one kind in this environment: the built-in ones and every package's."""
    if kind not in KINDS:
        raise SettingsError(f"'{kind}' is not a kind of adapter (kinds: {', '.join(KINDS)})")
    found = {n: EntryPoint(n, v, KINDS[kind]) for n, v in BUILT_IN[kind].items()}
    found.update({e.name: e for e in entry_points(group=KINDS[kind])})
    return found


@functools.lru_cache(maxsize=256)
def cloud_of(kind, name):
    """The cloud an adapter belongs to (its class's `cloud`: "gcp", "aws", "azure" and so on), or None: any cloud, or not
    known (an adapter that does not say, or cannot be loaded here). Read from the class; nothing is made or called."""
    try:
        return getattr(installed(kind)[name].load(), "cloud", None)
    except Exception:
        return None


def chosen(adapters=None):
    """{kind: (name, settings)} from a catalogue's `adapters:` block; a kind not named gets the default. A value is a
    name ("gcs") or a mapping with a name and the adapter's settings ({name: gcs, bucket: ...})."""
    out = {k: (n, {}) for k, n in DEFAULTS.items()}
    for kind, value in (adapters or {}).items():
        if isinstance(value, Mapping):
            out[kind] = (value.get("name"), {k: v for k, v in value.items() if k != "name"})
        else:
            out[kind] = (value, {})
    return out


def problems(adapters=None):
    """Reasons the settings' adapters cannot be served here: the same rule as the settings rules (core/settings), against
    what is installed in this environment rather than in the pinned release."""
    reasons = []
    for kind, (name, _) in chosen(adapters).items():
        if kind not in KINDS:
            reasons.append(f"catalogue: adapters.{kind} is not a kind of adapter (kinds: {', '.join(KINDS)})")
            continue
        have = installed(kind)
        if name not in have:
            reasons.append(f"catalogue: adapters.{kind} '{name}' is not installed (installed: {', '.join(sorted(have)) or 'none'})")
    return reasons


def load(kind, name=None, **settings):
    """An instance of the named adapter (default: the kind's default), made with its settings. Refuses a name that is not
    installed, and a class that does not meet its kind's interface."""
    name = name or DEFAULTS[kind]
    have = installed(kind)
    if name not in have:
        raise SettingsError(f"no {kind} adapter '{name}' is installed (installed: {', '.join(sorted(have)) or 'none'})")
    adapter = have[name].load()(**settings)
    if not isinstance(adapter, PROTOCOLS[kind]):
        raise SettingsError(f"the {kind} adapter '{name}' does not meet the {kind} interface")
    if getattr(adapter, "name", None) != name:
        raise SettingsError(f"the {kind} adapter registered as '{name}' calls itself '{getattr(adapter, 'name', None)}'")
    return adapter


# ---- what the core enforces ---------------------------------------------------------------------------------------------
GUARD_SECONDS = 10.0


def _refused(adapter, why, unavailable=False):
    return Verdict(allowed=False, complete=False, filters=(), detail=why, unavailable=unavailable)


async def guard(adapter, text, *, direction, team, rule_set=None, timeout=GUARD_SECONDS):
    """Asks a guardrail about one text and fails closed: the Verdict to act on is allowed only when the adapter answered
    in time, with a Verdict, for a complete check, and allowed it."""
    if len(text or "") > int(getattr(adapter, "max_characters", 0) or 0):
        return _refused(adapter, f"{len(text or '')} characters; at most {getattr(adapter, 'max_characters', 0)} can be checked")
    try:
        verdict = await asyncio.wait_for(adapter.check(text, direction=direction, team=team, rule_set=rule_set), timeout)
    except asyncio.TimeoutError:
        return _refused(adapter, f"the guardrail is unavailable: no answer in {timeout:g} s", True)
    except Exception as e:  # any raise refuses: no check, no call
        return _refused(adapter, f"the guardrail is unavailable: the check failed ({type(e).__name__})", True)
    if not isinstance(verdict, Verdict):
        return _refused(adapter, "the guardrail is unavailable: the answer is not a verdict", True)
    if not verdict.complete:
        return Verdict(allowed=False, complete=False, filters=verdict.filters, detail=verdict.detail or "the check was not complete")
    return verdict


def refusal(adapter_name, verdict):
    """The refusal's words: they say "blocked" and name the adapter once, then the filters (or why), never the caller's
    words: "Content blocked by model-armor (model-armor: sdp)". A detail that already starts with the adapter's name (an
    adapter's own wording) is not named twice (1.1.3 said "(model-armor: model-armor: ...)")."""
    detail = verdict.detail or ""
    if detail.startswith(f"{adapter_name}: "):
        detail = detail[len(adapter_name) + 2:]
    parts = list(verdict.filters) + ([detail] if not verdict.complete and detail else [])
    return f"Content blocked by {adapter_name}" + (f" ({adapter_name}: {', '.join(parts)})" if parts else "")


def refusal_status(verdict):
    """The door's HTTP status for a refusal: 503 when the guardrail could not be asked (`guardrail_unavailable`; the call
    is still refused), else 400 (blocked by a filter, or a check that did not count)."""
    return 503 if getattr(verdict, "unavailable", False) else 400


FAILED_WRITES = {"count": 0}


def write_cost(sink, record):
    """Gives one usage record to a cost sink. Never raises: a logging fault must not stop traffic. A failure is counted and
    written as one line on stderr, for the alert."""
    try:
        sink.write(record)
        return True
    except Exception as e:
        FAILED_WRITES["count"] += 1
        print(json.dumps({"message": "llm cost sink failed", "severity": "ERROR", "sink": getattr(sink, "name", "?"),
                          "error": type(e).__name__, "failures": FAILED_WRITES["count"]}), file=sys.stderr, flush=True)
        return False
