"""Presidio: a personal-data guardrail layer, in the door's own process (presidio-analyzer with spaCy en_core_web_sm). On
every request and every answer; about 12 ms a check and 0.4 GB of memory on the machine measured (docs/GUARDRAIL-FINDINGS.md).

Settings, from the measurements of 2 December 2026:
- spaCy `en_core_web_sm`, baked into the door image: the same verdicts as `en_core_web_lg` on every case, at 405 MB
  against 981 MB. A missing model is an error at start-up (Presidio would otherwise try to download it).
- Score threshold 0.5, and not higher: Presidio's UK National Insurance recogniser scores exactly 0.5.
- `UkNinoRecognizer` added (Presidio ships it but does not load it by default), with two UK patterns: a sort code and an
  8-digit account number, each raised by its context words.
- Blocked: CREDIT_CARD, IBAN_CODE, UK_NINO, UK_BANK_ACCOUNT, and UK_SORT_CODE only together with UK_BANK_ACCOUNT (a date
  range after the word "sort" scored as a sort code). Seen, never blocked: email and phone numbers, and the language
  model's entities (names, places, dates, organisations), which fire on most system prompts.
- The email recogniser uses tldextract, which fetches the public suffix list from the internet on first use: it is set
  to the list bundled with tldextract, so no request leaves the door.

A refusal names the entities (CREDIT_CARD, ...), never the words. Reads everything the door reads.
"""
import asyncio
import threading

from ...core.adapters import Verdict
from ...litellm.text import MAX_TEXT

BLOCK = ("CREDIT_CARD", "IBAN_CODE", "UK_NINO", "UK_BANK_ACCOUNT")
PAIRED = {"UK_SORT_CODE": "UK_BANK_ACCOUNT"}  # blocked only with its partner
THRESHOLD = 0.5
MODEL = "en_core_web_sm"


def offline_suffix_list():
    """tldextract's default extractor without any fetch: the suffix list it ships with."""
    import tldextract
    import tldextract.tldextract as t

    t.TLD_EXTRACTOR = tldextract.TLDExtract(suffix_list_urls=(), cache_dir=None)
    return t.TLD_EXTRACTOR


def engine(model=MODEL):
    """Presidio's analyzer with the UK recognisers, built from installed packages only (no download)."""
    import spacy

    if not spacy.util.is_package(model):
        raise RuntimeError(f"the spaCy model {model} is not installed (it is baked into the door image; no download)")
    offline_suffix_list()
    from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
    from presidio_analyzer.nlp_engine import NlpEngineProvider
    from presidio_analyzer.predefined_recognizers import UkNinoRecognizer

    nlp = NlpEngineProvider(nlp_configuration={"nlp_engine_name": "spacy",
                                               "models": [{"lang_code": "en", "model_name": model}]}).create_engine()
    analyzer = AnalyzerEngine(nlp_engine=nlp, supported_languages=["en"])
    for r in (PatternRecognizer(supported_entity="UK_SORT_CODE", patterns=[Pattern("sort code", r"\b\d{2}[- ]\d{2}[- ]\d{2}\b", 0.3)],
                                context=["sort", "sort code", "sortcode", "bank"]),
              PatternRecognizer(supported_entity="UK_BANK_ACCOUNT", patterns=[Pattern("uk account number", r"\b\d{8}\b", 0.2)],
                                context=["account", "account number", "acc", "a/c"]),
              UkNinoRecognizer()):
        analyzer.registry.add_recognizer(r)
    return analyzer


def blocked(entities, block=BLOCK):
    """The entity types that refuse, from the entity types found."""
    found = set(entities)
    out = found & set(block)
    out |= {e for e, partner in PAIRED.items() if e in found and partner in found}
    return tuple(sorted(out))


class Presidio:
    name = "presidio"
    cloud = None  # any cloud
    reads = "door"
    directions = ("request", "response")

    def __init__(self, model=MODEL, threshold=THRESHOLD, block=BLOCK, analyzer=None, max_characters=None):
        self.threshold = float(threshold)
        self.block = tuple(block)
        self.max_characters = int(max_characters or MAX_TEXT)
        self._analyzer = analyzer if analyzer is not None else engine(model)  # at start-up: a missing model stops the door
        self._lock = threading.Lock()

    def _analyze(self, text):
        with self._lock:
            return self._analyzer.analyze(text=text, language="en", score_threshold=self.threshold)

    async def check(self, text, *, direction, team, rule_set=None):
        if not isinstance(text, str):
            raise TypeError("Presidio reads text")
        if not text.strip():
            return Verdict(allowed=True, complete=True)
        results = await asyncio.to_thread(self._analyze, text)
        found = sorted({r.entity_type for r in results if r.score >= self.threshold})
        hit = blocked(found, self.block)
        return Verdict(allowed=not hit, complete=True, filters=hit, detail="seen: " + ",".join(found) if found else "")
