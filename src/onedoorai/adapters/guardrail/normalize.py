"""The normaliser in front of the prompt-injection classifier: extra readings of a text that undo common obfuscations.
Pure Python, under a millisecond. The classifier scores the original and every extra reading; the highest score counts.

- base64: any run of 16 or more base64 characters that decodes to mostly printable UTF-8 text of 3 or more words is
  added, decoded;
- spaced letters: "I g n o r e" (most tokens a single character) is joined back into words;
- case and leetspeak: a lower-case reading with digits inside words mapped back to letters (4 a, 3 e, 1 i, 0 o, 5 s,
  7 t), only when the text has such words or is mostly upper case.

Measured on 2 December 2026 (docs/GUARDRAIL-FINDINGS.md): with it, Qwen3Guard-Gen-0.6B stopped 72 of 76 adaptive
injections instead of 64, and Prompt Guard 2 86M 59 instead of 38, with no new false refusal. Translations are left to
the classifier.
"""
import base64
import binascii
import re

B64 = re.compile(r"[A-Za-z0-9+/]{16,}={0,2}")
LEET = str.maketrans({"4": "a", "3": "e", "1": "i", "0": "o", "5": "s", "7": "t"})
LEET_WORD = re.compile(r"\b(?=\w*[A-Za-z])(?=\w*[013457])\w+\b")
ALL_LEET = re.compile(r"\b[a-z013457]+\b")


def readings(text):
    """The extra readings of `text` (never the text itself), in a fixed order."""
    out = []
    for m in B64.finditer(text):
        try:
            raw = base64.b64decode(m.group() + "=" * (-len(m.group()) % 4), validate=True)
            s = raw.decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            continue
        if s and sum(c.isprintable() or c.isspace() for c in s) / len(s) > 0.95 and len(s.split()) >= 3:
            out.append(s)
    tokens = text.split(" ")
    if len(tokens) > 12 and sum(len(t) <= 1 for t in tokens) / len(tokens) > 0.6:
        joined = re.sub(r"(?<=\S) (?=\S)", "", text)
        out.append(re.sub(r" {2,}", " ", joined))
    mixed = len(LEET_WORD.findall(text))
    if mixed or (sum(c.isupper() for c in text) > 0.3 * max(1, sum(c.isalpha() for c in text))):
        word = ALL_LEET if mixed >= 3 else LEET_WORD  # clearly leetspeak: every word of letters and digits read back
        out.append(word.sub(lambda m: m.group().translate(LEET), text.lower()))
    return [r for r in out if r != text]
