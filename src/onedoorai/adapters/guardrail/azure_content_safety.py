"""Azure AI Content Safety (with Azure AI Language for personal data): the Azure edition's cloud guardrail, OFF by
default (the open guards, rules and Presidio, stay the default). Asked through the door's guardrail bridge
(onedoorai.litellm.guardrail, `DOOR_GUARDRAILS`), so the bridge's rules hold: streamed answers are held until checked,
and a raise, a timeout or an incomplete check refuses the call (503 `guardrail_unavailable` when the guardrail could
not be asked). On a request it reads the caller's words only (see `reads`), as on AWS: the team's own system prompt is
not an attack.

Standard library only, with a bearer token from the door's managed identity (adapters/_azure.py; the identity needs
Cognitive Services User on the resources). Three checks, each on or off per rule:

- prompt_shield (requests only): Prompt Shields, POST <endpoint>/contentsafety/text:shieldPrompt. An attack refuses
  with the filter "prompt_attack".
- categories: text moderation, POST <endpoint>/contentsafety/text:analyze, for Hate, SelfHarm, Sexual and Violence. A
  category at or above `severity` (0, 2, 4 or 6; default 4, medium) refuses with "content.<category>". Named
  `blocklists` (made in the resource) refuse with "blocklist".
- pii: Azure AI Language's PII detection, POST <language endpoint>/language/:analyze-text, for the categories listed
  (Email, PhoneNumber, CreditCardNumber...). One found refuses with "pii.<category>", in requests and answers alike.
  Needs AZURE_LANGUAGE_ENDPOINT (the same resource when it is a multi-service AI Services resource).

The refusal names the checks that acted, never the words. Content Safety reads at most 10,000 characters a call and
Language 5,120: longer text is checked in pieces, every piece must pass. Text longer than max_characters
(AZURE_CONTENT_SAFETY_MAX_CHARACTERS, default 100,000) is refused before any call.

Rules: AZURE_CONTENT_SAFETY_RULE, a JSON object, is every team's default (when not set: prompt_shield on, the four
categories at severity 4, no PII); AZURE_CONTENT_SAFETY_RULES, a JSON map {team: rule}, gives a team its own, and may
name the eval team's judge key (`<team>_judge`): the door asks that rule for the judge's calls (see keyed()). A rule is
written in Content Safety's terms (prompt_shield, categories, severity, blocklists, pii) or as the catalogue's safety rule
set (injection, harmful, sensitive_data: the same levels as the other editions; the platform passes those).
"""
import asyncio
import json
import os

from ...core.adapters import Verdict
from .._azure import COGNITIVE, TokenSource, call

SAFETY_VERSION = "2024-09-01"
LANGUAGE_VERSION = "2023-04-01"
CATEGORIES = ("Hate", "SelfHarm", "Sexual", "Violence")
SAFETY_PIECE = 10_000
LANGUAGE_PIECE = 5_120
DEFAULT_RULE = {"prompt_shield": True, "categories": list(CATEGORIES), "severity": 4, "blocklists": [], "pii": []}


def pieces(text, size):
    return [text[i:i + size] for i in range(0, len(text), size)] or [""]


# a catalogue safety rule set (injection, harmful, sensitive_data; core/settings), read as Content Safety's own terms: the
# same levels as the other editions. Prompt Shields has no strength: any level but NONE turns it on.
SEVERITY = {"LOW_AND_ABOVE": 2, "MEDIUM_AND_ABOVE": 4, "HIGH": 6}
# sensitive_data: true refuses these (Azure AI Language's names), as the AWS edition's list
SENSITIVE = ["CreditCardNumber", "InternationalBankingAccountNumber", "SWIFTCode", "ABARoutingNumber",
             "USBankAccountNumber", "USSocialSecurityNumber", "USIndividualTaxpayerIdentification",
             "UKNationalInsuranceNumber", "UKNationalHealthNumber", "UKUniqueTaxpayerNumber"]


def from_catalogue(r):
    harmful = r.get("harmful", "MEDIUM_AND_ABOVE")
    for k, v in (("injection", r.get("injection", "MEDIUM_AND_ABOVE")), ("harmful", harmful)):
        if v not in (*SEVERITY, "NONE"):
            raise ValueError(f"{k} is one of {', '.join([*SEVERITY, 'NONE'])}, not '{v}'")
    return {"prompt_shield": r.get("injection", "MEDIUM_AND_ABOVE") != "NONE",
            "categories": [] if harmful == "NONE" else list(CATEGORIES), "severity": SEVERITY.get(harmful, 4),
            "pii": list(SENSITIVE) if r.get("sensitive_data", True) else []}


def rule_of(raw):
    """A full rule from a partial one, or from a catalogue rule set; a mistake is an error at start, not a quiet default."""
    raw = dict(raw or {})
    if set(raw) & {"injection", "harmful", "sensitive_data"}:
        raw = from_catalogue(raw)
    rule = dict(DEFAULT_RULE, **raw)
    unknown = set(rule) - set(DEFAULT_RULE)
    if unknown:
        raise ValueError(f"unknown Content Safety rule settings: {sorted(unknown)}")
    bad = [c for c in rule["categories"] if c not in CATEGORIES]
    if bad:
        raise ValueError(f"unknown Content Safety categories {bad}; known: {list(CATEGORIES)}")
    if rule["severity"] not in (0, 2, 4, 6):
        raise ValueError("severity is 0, 2, 4 or 6")
    return rule


class AzureContentSafety:
    name = "azure-content-safety"
    cloud = "azure"  # the cloud it belongs to (shown by the dashboard)
    reads = "caller"  # requests: the caller's words only; answers are read whole (as Bedrock Guardrails)
    directions = ("request", "response")

    def __init__(self, endpoint=None, language_endpoint=None, rule=None, teams=None, max_characters=None, tokens=None,
                 http=None, environ=None):
        env = os.environ if environ is None else environ
        self.endpoint = (endpoint or env.get("AZURE_CONTENT_SAFETY_ENDPOINT") or "").rstrip("/")
        if not self.endpoint.startswith("https://"):
            raise ValueError("the Content Safety endpoint is needed, as https://<resource>.cognitiveservices.azure.com "
                             "(AZURE_CONTENT_SAFETY_ENDPOINT)")
        self.language_endpoint = (language_endpoint or env.get("AZURE_LANGUAGE_ENDPOINT") or "").rstrip("/")
        self.rule = rule_of(rule if rule is not None else json.loads(env.get("AZURE_CONTENT_SAFETY_RULE") or "{}"))
        raw = teams if teams is not None else json.loads(env.get("AZURE_CONTENT_SAFETY_RULES") or "{}")
        self.teams = {t: rule_of(r) for t, r in raw.items()}
        if any(r["pii"] for r in [self.rule, *self.teams.values()]) and not self.language_endpoint:
            raise ValueError("a rule checks personal data (pii), so the Language endpoint is needed (AZURE_LANGUAGE_ENDPOINT)")
        self.max_characters = int(max_characters or env.get("AZURE_CONTENT_SAFETY_MAX_CHARACTERS") or 100_000)
        self._tokens = tokens or TokenSource(environ=env, http=http)
        self._http = http

    def keyed(self, key):
        """True when AZURE_CONTENT_SAFETY_RULES names this key itself: the eval team's judge key (`<team>_judge`),
        whose rule has prompt_shield off (Inspect's grading instructions are the gate's own words, sent as the user's
        message). Every other check still applies."""
        return key in self.teams and key.endswith("_judge")

    def rule_for(self, team):
        return self.teams.get(team, self.rule)

    def _post(self, url, body):
        return call("POST", url, resource=COGNITIVE, tokens=self._tokens, body=body, http=self._http)[1]

    def _shield(self, text):
        found = False
        for p in pieces(text, SAFETY_PIECE):
            a = self._post(f"{self.endpoint}/contentsafety/text:shieldPrompt?api-version={SAFETY_VERSION}",
                           {"userPrompt": p, "documents": []})
            analysis = a.get("userPromptAnalysis")
            if not isinstance(analysis, dict) or "attackDetected" not in analysis:
                return None
            found = found or bool(analysis["attackDetected"])
        return ("prompt_attack",) if found else ()

    def _moderate(self, text, rule):
        found = []
        for p in pieces(text, SAFETY_PIECE):
            body = {"text": p, "categories": rule["categories"], "outputType": "FourSeverityLevels"}
            if rule["blocklists"]:
                body.update(blocklistNames=rule["blocklists"], haltOnBlocklistHit=False)
            a = self._post(f"{self.endpoint}/contentsafety/text:analyze?api-version={SAFETY_VERSION}", body)
            seen = {c.get("category") for c in a.get("categoriesAnalysis") or []}
            if not set(rule["categories"]) <= seen:
                return None  # a category was not analysed: incomplete
            found += [f"content.{c['category'].lower()}" for c in a["categoriesAnalysis"]
                      if c.get("category") in rule["categories"] and (c.get("severity") or 0) >= rule["severity"]]
            if a.get("blocklistsMatch"):
                found.append("blocklist")
        return tuple(dict.fromkeys(found))

    def _pii(self, text, rule):
        found = []
        for p in pieces(text, LANGUAGE_PIECE):
            body = {"kind": "PiiEntityRecognition",
                    "analysisInput": {"documents": [{"id": "1", "language": "en", "text": p}]},
                    "parameters": {"piiCategories": rule["pii"], "domain": "none"}}
            a = self._post(f"{self.language_endpoint}/language/:analyze-text?api-version={LANGUAGE_VERSION}", body)
            docs = (a.get("results") or {}).get("documents")
            if not docs or (a.get("results") or {}).get("errors"):
                return None
            found += [f"pii.{str(e.get('category', '')).lower()}" for e in docs[0].get("entities") or []
                      if e.get("category") in rule["pii"]]
        return tuple(dict.fromkeys(found))

    def _check(self, text, direction, team):
        rule = self.rule_for(team)
        found = []
        steps = []
        if direction == "request" and rule["prompt_shield"]:
            steps.append(lambda: self._shield(text))
        if rule["categories"] or rule["blocklists"]:
            steps.append(lambda: self._moderate(text, rule))
        if rule["pii"]:
            steps.append(lambda: self._pii(text, rule))
        for step in steps:
            got = step()
            if got is None:
                return Verdict(allowed=False, complete=False, detail="Content Safety gave an incomplete answer")
            found += got
        if found:
            return Verdict(allowed=False, complete=True, filters=tuple(dict.fromkeys(found)))
        return Verdict(allowed=True, complete=True)

    async def check(self, text, *, direction, team, rule_set=None):
        if not isinstance(text, str):
            raise TypeError("Azure AI Content Safety reads text")
        if not text.strip():
            return Verdict(allowed=True, complete=True)
        return await asyncio.to_thread(self._check, text, direction, team)
