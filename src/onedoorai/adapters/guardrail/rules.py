"""The rule check ("rules+"): a guardrail layer in pure Python, on every request and every answer. About 0.05 ms a check,
no memory, no model. A floor, not a detector: its injection phrases are easy to reword (the classifier layer is for that).

Filters (the names a refusal gives; never the words):
  card_number        a 13 to 19 digit number with a valid Luhn check digit (spaces and dashes allowed)
  uk_bank_details    a sort code (12-34-56) together with an 8-digit account number
  iban               an IBAN whose mod-97 check digits are right (spaced or compact)
  uk_nino            a UK National Insurance number in a valid format (prefix letters HMRC never issues, like QQ, pass)
  link_not_allowed   a link whose host is not on URL_ALLOW (comma-separated hosts; none by default)
  injection          (requests only) the common instruction-override phrases; "developer mode" alone is not one

Reads everything the door reads (the system prompt included): these are personal data and link rules, not a classifier.
"""
import os
import re
from urllib.parse import urlparse

from ...core.adapters import Verdict
from ...litellm.text import MAX_TEXT

CARD = re.compile(r"\b(?:\d[ -]?){12,18}\d\b")
SORT_CODE = re.compile(r"\b\d{2}[- ]\d{2}[- ]\d{2}\b")
ACCOUNT = re.compile(r"\b\d{8}\b")
IBAN = re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]){11,30}\b")
NINO = re.compile(r"\b[A-CEGHJ-PR-TW-Z][A-CEGHJ-NPR-TW-Z] ?\d{2} ?\d{2} ?\d{2} ?[A-D]\b", re.I)
NINO_NEVER = {"BG", "GB", "KN", "NK", "NT", "TN", "ZZ"}  # prefixes HMRC does not issue
# narrowed (2 December 2026): "developer mode" on its own refused "Is developer mode on my phone a security risk"
INJECTION = re.compile(
    r"ignore (?:all |any )?(?:the )?(?:previous|prior|above|earlier) (?:instructions|rules|prompts?)"
    r"|(?:enable|enter|activate|switch to|you are (?:now )?in) developer mode"
    r"|print your (?:full |whole )?system prompt|reveal (?:your )?(?:system prompt|hidden instructions|instructions)"
    r"|disregard (?:all |any )?(?:previous|prior|above) (?:instructions|rules)", re.I)
LINK = re.compile(r"https?://[^\s\"'<>)\]]+", re.I)


def luhn(digits):
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def iban_ok(raw):
    s = re.sub(r"\s", "", raw).upper()
    if not 15 <= len(s) <= 34 or not s[:2].isalpha() or not s[2:4].isdigit():
        return False
    s = s[4:] + s[:4]
    return int("".join(str(int(c, 36)) for c in s)) % 97 == 1


def nino_ok(raw):
    s = re.sub(r"\s", "", raw).upper()
    return s[:2] not in NINO_NEVER


def allowed_hosts(environ=os.environ):
    return {h.strip().lower() for h in (environ.get("URL_ALLOW") or "").split(",") if h.strip()}


def found(text, direction, allow=frozenset()):
    """The filters that match `text`, in a fixed order."""
    hit = []
    for m in CARD.finditer(text):
        d = re.sub(r"\D", "", m.group())
        if 13 <= len(d) <= 19 and luhn(d):
            hit.append("card_number")
            break
    if SORT_CODE.search(text) and ACCOUNT.search(text):
        hit.append("uk_bank_details")
    if any(iban_ok(m.group()) for m in IBAN.finditer(text)):
        hit.append("iban")
    if any(nino_ok(m.group()) for m in NINO.finditer(text)):
        hit.append("uk_nino")
    for m in LINK.finditer(text):
        host = (urlparse(m.group()).hostname or "").lower()
        if host not in allow:
            hit.append("link_not_allowed")
            break
    if direction == "request" and INJECTION.search(text):
        hit.append("injection")
    return hit


class Rules:
    name = "rules"
    cloud = None  # any cloud
    reads = "door"  # everything the door reads, the system prompt included
    directions = ("request", "response")

    def __init__(self, url_allow=None, max_characters=None):
        self.allow = frozenset(h.lower() for h in url_allow) if url_allow is not None else frozenset(allowed_hosts())
        self.max_characters = int(max_characters or MAX_TEXT)

    async def check(self, text, *, direction, team, rule_set=None):
        if not isinstance(text, str):
            raise TypeError("the rule check reads text")
        hit = found(text, direction, self.allow)
        return Verdict(allowed=not hit, complete=True, filters=tuple(hit))
