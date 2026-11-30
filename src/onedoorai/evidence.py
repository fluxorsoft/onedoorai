"""The evidence summary a model (or a team's model) needs before it is approved, and the suite digest it is tied to.

The settings rules (core/settings, Terraform) refuse `status: approved` for a catalogue model with `suites`, and a team
model with its own `suite`, unless a summary in the settings folder says pass for the suites as they are now:

  settings/evidence/<catalogue model>.json          for a catalogue model's suites
  settings/evidence/teams/<team>/<alias>.json       for a team model's own suite

The summary (format 1). The gate writes it, from its evidence JSON, through a reviewed pull request; never by hand:

  {
    "format": 1,
    "subject": "gemini-3.5-flash",            the catalogue model, or "<team>-<alias>" for a team model
    "model": "gemini-3.5-flash",              the catalogue model that was tested
    "suite_digest": "sha256:...",             suite_digest() of the suites run, as the settings have them
    "verdict": "pass",                        "pass" or "fail"; only "pass" approves
    "evidence": "gs://bucket/path/evidence.json",
    "evidence_sha256": "...",                 of the evidence JSON
    "logs": [{"uri": "gs://.../x.eval", "sha256": "..."}],
    "when": "2026-12-15T10:00:00+00:00",
    "gateway_version": "1.1.3"
  }

The suite digest is "sha256:" + the SHA-256 of the suites and the judge in Terraform's jsonencode form (keys sorted, no
spaces, whole numbers without a decimal point, <, > and & escaped), so Terraform and Python compute the same value:

  a catalogue model:  {"judge": J, "suites": {<name>: <the suite's entries>, ...}}   (each name in the model's `suites`)
  a team model:       {"judge": J, "suite": <the model's own suite entries>}

  J = {"alias": "<eval team>-<evals.judge>", "model": <the catalogue model the judge alias uses>}

The judge is in the digest (founder, 30 November 2026): changing the judge alias, or moving the judge to another model,
makes every summary stale, so each approved model is tested again with the new judge.
"""
import hashlib
import json
from decimal import Decimal

FORMAT = 1


def _string(text):
    out = json.dumps(text, ensure_ascii=False)
    for c in "<>&\u2028\u2029":  # as Go's encoder (and so Terraform's) writes them
        out = out.replace(c, "\\u%04x" % ord(c))
    return out


def _number(x):
    if isinstance(x, int) or x.is_integer():
        return str(int(x))
    return format(Decimal(repr(x)).normalize(), "f")


def terraform_json(value):
    """value as Terraform's jsonencode writes it."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return _number(value)
    if isinstance(value, str):
        return _string(value)
    if isinstance(value, dict):
        return "{" + ",".join(_string(str(k)) + ":" + terraform_json(value[k]) for k in sorted(value, key=str)) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(terraform_json(v) for v in value) + "]"
    raise TypeError(f"not a settings value: {type(value).__name__}")


def judge(catalogue, eval_team_file):
    """The judge as the digest names it: {"alias": "<eval team>-<judge>", "model": <its catalogue model>}; None without
    an evals block. eval_team_file is the eval team's file (settings/teams/<evals.team>.yaml)."""
    evals = (catalogue or {}).get("evals")
    if evals is None:
        return None
    name = evals.get("judge")
    model = (((eval_team_file or {}).get("models") or {}).get(name) or {}).get("model")
    return {"alias": f"{evals.get('team') or '-'}-{name or '-'}", "model": model}


def suite_digest(catalogue, model=None, team_file=None, alias=None, eval_team_file=None):
    """The digest of a catalogue model's suites, or (with team_file and alias) of a team model's own suite, with the
    judge (from eval_team_file, the eval team's file)."""
    j = judge(catalogue, eval_team_file)
    if alias is not None:
        value = {"judge": j, "suite": ((team_file or {}).get("models") or {})[alias].get("suite")}
    else:
        named = ((catalogue.get("models") or {})[model].get("suites")) or []
        suites = (catalogue.get("evals") or {}).get("suites") or {}
        value = {"judge": j, "suites": {n: suites.get(n) for n in named}}
    return "sha256:" + hashlib.sha256(terraform_json(value).encode("utf-8")).hexdigest()


def summary(*, subject, model, digest, verdict, evidence, evidence_sha256, logs, when, gateway_version):
    """An evidence summary, format 1. logs: [{"uri": ..., "sha256": ...}]."""
    if verdict not in ("pass", "fail"):
        raise ValueError("verdict is pass or fail")
    return {"format": FORMAT, "subject": subject, "model": model, "suite_digest": digest, "verdict": verdict,
            "evidence": evidence, "evidence_sha256": evidence_sha256, "logs": list(logs), "when": when,
            "gateway_version": gateway_version}


def approves(found, model, digest):
    """True when a summary approves this model for these suites: the same check as the settings rules."""
    return (isinstance(found, dict) and found.get("format") == FORMAT and found.get("model") == model
            and found.get("suite_digest") == digest and found.get("verdict") == "pass")
