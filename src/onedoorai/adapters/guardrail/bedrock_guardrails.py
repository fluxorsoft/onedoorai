"""Amazon Bedrock Guardrails: the AWS edition's cloud guardrail, OFF by default (the open guards, rules and Presidio,
stay the default). Asked through the door's guardrail bridge (onedoorai.litellm.guardrail, `DOOR_GUARDRAILS`), so the
bridge's rules hold: streamed answers are held until checked, and a raise, a timeout or an incomplete check refuses the
call (503 `guardrail_unavailable` when the guardrail could not be asked). On a request it reads the caller's words only,
as AWS's input tags intend: the team's own system prompt is not an attack (see `reads`).

One call per text: ApplyGuardrail (bedrock-runtime, POST /guardrail/<id>/version/<version>/apply) with source INPUT for
what a caller sends and OUTPUT for what a model answers. Standard library only, signed with the door's task role
(adapters/_aws.py). The guardrail itself (its content filters, denied topics, words, sensitive information and grounding
checks) is made by the AWS platform module or by the platform team; this adapter only asks it.

- `GUARDRAIL_INTERVENED` refuses, whatever the guardrail would have done to the text (block or mask): the door does not
  pass on a changed text it did not write. The refusal names the policies that acted ("content.prompt_attack",
  "pii.email", "topic.<name>", "word", "regex.<name>", "grounding"), never the words.
- Bedrock masks (ANONYMIZE) sensitive information in OUTPUT only: a question holding an email address passes when EMAIL
  is on ANONYMIZE, and an answer holding one is refused. To refuse a type in questions too, put it on BLOCK (live test
  on AWS, 2026-12-16).
- Per team: BEDROCK_GUARDRAILS, a JSON map {team: "<id>:<version>"}; a team not named uses BEDROCK_GUARDRAIL_ID and
  BEDROCK_GUARDRAIL_VERSION (default "1"; DRAFT is refused: a published version only). The map may also name the eval
  team's judge key (`<team>_judge`): the door asks that guardrail for the judge's calls (see keyed()).
- Text longer than max_characters (BEDROCK_GUARDRAIL_MAX_CHARACTERS, default 100,000) is refused before the call.
"""
import asyncio
import json
import os

from ...core.adapters import Verdict
from .._aws import CredentialSource, rest_json

INTERVENED = "GUARDRAIL_INTERVENED"
ACTED = {"BLOCKED", "ANONYMIZED"}


def _parse_ref(ref):
    gid, _, version = str(ref).partition(":")
    return gid, version or "1"


def acted(answer):
    """The policies that acted in an ApplyGuardrail answer, in a stable order, never the words that matched."""
    found = []
    for a in (answer or {}).get("assessments") or []:
        for t in ((a.get("topicPolicy") or {}).get("topics") or []):
            if t.get("action") in ACTED:
                found.append(f"topic.{t.get('name')}")
        for f in ((a.get("contentPolicy") or {}).get("filters") or []):
            if f.get("action") in ACTED:
                found.append(f"content.{str(f.get('type', '')).lower()}")
        wp = a.get("wordPolicy") or {}
        if any(w.get("action") in ACTED for w in (wp.get("customWords") or []) + (wp.get("managedWordLists") or [])):
            found.append("word")
        sp = a.get("sensitiveInformationPolicy") or {}
        for e in sp.get("piiEntities") or []:
            if e.get("action") in ACTED:
                found.append(f"pii.{str(e.get('type', '')).lower()}")
        for r in sp.get("regexes") or []:
            if r.get("action") in ACTED:
                found.append(f"regex.{r.get('name')}")
        if any(f.get("action") in ACTED for f in ((a.get("contextualGroundingPolicy") or {}).get("filters") or [])):
            found.append("grounding")
    return tuple(sorted(set(found), key=found.index))


class BedrockGuardrails:
    name = "bedrock-guardrails"
    cloud = "aws"  # the cloud it belongs to (shown by the dashboard)
    # requests: the caller's words only (user and tool messages), never the team's own system or developer prompt:
    # Bedrock's prompt-attack filter reads ordinary instructions ("You answer for Example Retail...") as an attack and
    # refused almost every app with a system prompt (live test on AWS, 2026-12-16). The open guards (rules, Presidio)
    # still read everything. Answers are read whole.
    reads = "caller"
    directions = ("request", "response")

    def __init__(self, guardrail_id=None, version=None, region=None, teams=None, max_characters=None, credentials=None,
                 http=None, environ=None):
        env = os.environ if environ is None else environ
        self.guardrail_id = guardrail_id or env.get("BEDROCK_GUARDRAIL_ID")
        self.version = str(version or env.get("BEDROCK_GUARDRAIL_VERSION") or "1")
        self.teams = teams if teams is not None else json.loads(env.get("BEDROCK_GUARDRAILS") or "{}")
        if not self.guardrail_id and not self.teams:
            raise ValueError("the Bedrock guardrail is needed (BEDROCK_GUARDRAIL_ID, or BEDROCK_GUARDRAILS per team)")
        refs = [(self.guardrail_id, self.version)] if self.guardrail_id else []
        refs += [_parse_ref(r) for r in self.teams.values()]
        if any(v.upper() == "DRAFT" for _, v in refs):
            raise ValueError("a published guardrail version is needed, not DRAFT (BEDROCK_GUARDRAIL_VERSION)")
        self.region = region or env.get("AWS_REGION") or env.get("AWS_DEFAULT_REGION")
        if not self.region:
            raise ValueError("the AWS region is needed (region, or AWS_REGION)")
        self.max_characters = int(max_characters or env.get("BEDROCK_GUARDRAIL_MAX_CHARACTERS") or 100_000)
        self._creds = credentials or CredentialSource(environ=env, http=http)
        self._http = http
        self._env = env

    def keyed(self, key):
        """True when BEDROCK_GUARDRAILS names this key itself: the eval team's judge key (`<team>_judge`), whose
        guardrail has no prompt-attack filter (Inspect's grading instructions are the gate's own words, sent as the
        user's message; founder decision, live test 4). Every other filter still applies."""
        return key in self.teams and key.endswith("_judge")

    def ref(self, team):
        if team in self.teams:
            return _parse_ref(self.teams[team])
        if not self.guardrail_id:
            raise ValueError(f"no Bedrock guardrail for team '{team}'")
        return self.guardrail_id, self.version

    def _apply(self, text, direction, team):
        gid, version = self.ref(team)
        body = {"source": "INPUT" if direction == "request" else "OUTPUT", "content": [{"text": {"text": text}}]}
        return rest_json("POST", "bedrock-runtime", f"/guardrail/{gid}/version/{version}/apply", body, region=self.region,
                         credentials=self._creds, signing_name="bedrock", http=self._http, environ=self._env)

    async def check(self, text, *, direction, team, rule_set=None):
        if not isinstance(text, str):
            raise TypeError("Bedrock Guardrails reads text")
        if not text.strip():
            return Verdict(allowed=True, complete=True)
        answer = await asyncio.to_thread(self._apply, text, direction, team)
        action = answer.get("action")
        if action not in (INTERVENED, "NONE"):
            return Verdict(allowed=False, complete=False, detail="the guardrail gave no action")
        if action == INTERVENED:
            return Verdict(allowed=False, complete=True, filters=acted(answer) or ("intervened",))
        return Verdict(allowed=True, complete=True)
