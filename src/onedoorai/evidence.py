"""Evidence summaries, the evaluation configuration they are tied to, and the state each model is in.

Model evaluation is an auditable lifecycle: approval is tied to one evaluation configuration, never to a model's name.
The settings rules (core/settings, Terraform) read the same files with the same logic as this module.

Summaries are APPEND-ONLY. The gate writes one per outcome, through a reviewed bot pull request, never by hand, and never
over an earlier one:

  settings/evidence/<catalogue model>/<UTC timestamp>.json         a catalogue model's suites
  settings/evidence/teams/<team>/<alias>/<UTC timestamp>.json      a team model's own suite

The timestamp is "YYYYMMDDTHHMMSSZ", so the newest sorts last.

The summary (format 1):

  {
    "format": 1,
    "subject": "gemini-3.5-flash",                 the catalogue model, or "<team>/<alias>"
    "evaluation_type": "qualification",            qualification (not approved before) | retest (approved before)
    "trigger": "new_model",                        new_model | suite_changed | judge_changed | model_version_changed |
                                                   manual_revalidation | scheduled (a run on a schedule: the scorecard)
    "run_id": "20261215T100000Z-...",
    "status": "passed",                            passed | failed | error | incomplete | cancelled
    "failure_category": null,                      for failed only: quality_threshold
    "why": null,                                   for error, incomplete and cancelled: what happened (never a key)
    "model": "gemini-3.5-flash",                   the catalogue model tested
    "provider_model": "vertex/gemini-3.5-flash",   the provider model it resolves to
    "judge": {"alias": "evals-judge", "model": "gemini-3.1-flash-lite"},
    "suite_digest": "sha256:...",                  suite_digest(): the whole evaluation configuration
    "previous_summary": {"path": "evidence/<model>/<ts>.json", "sha256": "..."} or null,
    "evidence": "gs://bucket/.../evidence.json",
    "evidence_sha256": "...",                      of the evidence JSON
    "logs": [{"uri": "gs://.../x.eval", "sha256": "..."}],
    "when": "2026-12-15T10:00:00+00:00",
    "gateway_version": "1.1.8rc1"
  }

Only "passed" can support approval. An infrastructure or Inspect problem is "error", "incomplete" or "cancelled": never a
model quality failure, and it neither approves nor rejects.

The evaluation configuration (the suite digest) is "sha256:" + the SHA-256 of this value in Terraform's jsonencode form
(keys sorted, no spaces, whole numbers without a decimal point, <, > and & escaped), so Terraform and Python agree:

  a catalogue model:  {"files": F, "guardrail": G, "judge": J, "model": P, "suites": {<name>: <entries>, ...}}
  a team model:       {"files": F, "guardrail": G, "judge": J, "model": P, "suite": <its own entries>}

  P = {"provider": <the catalogue model's provider, default vertex>, "model": <the catalogue model>}
  J = {"alias": "<eval team>-<evals.judge>", "model": <the catalogue model the judge alias uses>}
  G = {"adapter": <the guardrail adapter>, "rule_set": <the eval team's safety>, "rules": <that rule set, or null>}
  F = {<path>: <SHA-256 of the file>} for each suite entry's task file, and each string task argument, that is a file in
      the settings folder (a changed task or sample file changes the configuration)

Thresholds, limits and task arguments are in the suite entries. A pass for an older configuration never approves a
changed one.

The state of a model that needs evidence (status: approved with suites; a team model with its own suite), from its
summaries for the current configuration:

  approved   the newest verdict (passed or failed) for the current configuration is passed
  rejected   the newest verdict for the current configuration is failed (if it passed before, it keeps serving for its
             own grace period: evals.stale_days from the failed summary's timestamp, or its stale_until if later)
  stale      no verdict for the current configuration, but it passed for an earlier one (the suites, the judge or the
             provider model changed since): it keeps serving until its deadline
  pending    it never passed (for a team model: never on this catalogue model)

A candidate is pending, or rejected. Every other model is approved, as in 1.1.
"""
import hashlib
import json
import re
from decimal import Decimal
from pathlib import Path

FORMAT = 1
STATUSES = ("passed", "failed", "error", "incomplete", "cancelled")
VERDICTS = ("passed", "failed")  # a judgement of the model; the others are about the run
EVALUATION_TYPES = ("qualification", "retest")
TRIGGERS = ("new_model", "suite_changed", "judge_changed", "model_version_changed", "manual_revalidation", "scheduled")
FAILURE_CATEGORIES = ("quality_threshold",)
STATES = ("approved", "stale", "rejected", "pending")
DEFAULT_GUARDRAIL = "model-armor"
DEFAULT_PROVIDER = "vertex"
STALE_DAYS = 14
_STAMP = re.compile(r"^\d{8}T\d{6}Z\.json$")


def _string(text):
    out = json.dumps(text, ensure_ascii=False)
    for c in "<>&  ":  # as Go's encoder (and so Terraform's) writes them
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


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


# ---- the evaluation configuration --------------------------------------------------------------------------------------
def judge(catalogue, eval_team_file):
    """The judge as the digest names it: {"alias": "<eval team>-<judge>", "model": <its catalogue model>}; None without
    an evals block. eval_team_file is the eval team's file (settings/teams/<evals.team>.yaml)."""
    evals = (catalogue or {}).get("evals")
    if evals is None:
        return None
    name = evals.get("judge")
    model = (((eval_team_file or {}).get("models") or {}).get(name) or {}).get("model")
    return {"alias": f"{evals.get('team') or '-'}-{name or '-'}", "model": model}


def provider_model(catalogue, model):
    """{"provider", "model"}: what a catalogue model resolves to."""
    entry = ((catalogue or {}).get("models") or {}).get(model) or {}
    return {"provider": entry.get("provider") or DEFAULT_PROVIDER, "model": model}


def provider_model_name(catalogue, model):
    p = provider_model(catalogue, model)
    return f"{p['provider']}/{p['model']}"


def guardrail(catalogue, eval_team_file):
    """{"adapter", "rule_set", "rules"}: the guardrail the eval team's calls pass through."""
    given = ((catalogue or {}).get("adapters") or {}).get("guardrail")
    name = given if isinstance(given, str) else (given or {}).get("name") if isinstance(given, dict) else None
    rule_set = (eval_team_file or {}).get("safety")
    rules = ((catalogue or {}).get("safety") or {}).get(rule_set) if rule_set is not None else None
    return {"adapter": name or DEFAULT_GUARDRAIL, "rule_set": rule_set, "rules": rules}


def entry_files(entries, folder):
    """{path: SHA-256} of each entry's task file and string arguments that are files in the settings folder."""
    if folder is None:
        return {}
    paths = []
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        task = e.get("task")
        if isinstance(task, str):
            paths.append(task.split("@")[0])
        args = e.get("args")
        for v in args.values() if isinstance(args, dict) else []:
            if isinstance(v, str):
                paths.append(v)
    out = {}
    for p in paths:
        f = Path(folder) / p
        if p and p not in out and f.is_file():
            out[p] = sha256_hex(f.read_bytes())
    return out


def config(catalogue, model=None, team_file=None, alias=None, eval_team_file=None, folder=None, on_model=None):
    """The evaluation configuration of a catalogue model's suites, or (team_file and alias) of a team model's own suite.
    on_model: the team model's suite on another catalogue model (what it would be after moving there)."""
    j = judge(catalogue, eval_team_file)
    g = guardrail(catalogue, eval_team_file)
    if alias is not None:
        entry = ((team_file or {}).get("models") or {})[alias]
        suite = entry.get("suite")
        target = on_model or entry.get("model")
        return {"files": entry_files(suite, folder), "guardrail": g, "judge": j,
                "model": provider_model(catalogue, target), "suite": suite}
    named = ((catalogue.get("models") or {})[model].get("suites")) or []
    suites = (catalogue.get("evals") or {}).get("suites") or {}
    chosen = {n: suites.get(n) for n in named}
    return {"files": entry_files([e for s in chosen.values() for e in (s or [])], folder), "guardrail": g, "judge": j,
            "model": provider_model(catalogue, model), "suites": chosen}


def digest_of(value):
    return "sha256:" + sha256_hex(terraform_json(value).encode("utf-8"))


def suite_digest(catalogue, model=None, team_file=None, alias=None, eval_team_file=None, folder=None, on_model=None):
    """The digest of the evaluation configuration (config())."""
    return digest_of(config(catalogue, model, team_file, alias, eval_team_file, folder, on_model))


# ---- summaries ---------------------------------------------------------------------------------------------------------
def summary(*, subject, evaluation_type, trigger, run_id, status, model, provider_model, judge, digest, previous_summary,
            evidence, evidence_sha256, logs, when, gateway_version, failure_category=None, why=None):
    """An evidence summary, format 1. logs: [{"uri": ..., "sha256": ...}]."""
    if status not in STATUSES:
        raise ValueError(f"status is one of {', '.join(STATUSES)}")
    if evaluation_type not in EVALUATION_TYPES:
        raise ValueError(f"evaluation_type is one of {', '.join(EVALUATION_TYPES)}")
    if trigger not in TRIGGERS:
        raise ValueError(f"trigger is one of {', '.join(TRIGGERS)}")
    if (status == "failed") != (failure_category is not None):
        raise ValueError("failure_category is given for a failed run, and only then")
    if failure_category is not None and failure_category not in FAILURE_CATEGORIES:
        raise ValueError(f"failure_category is one of {', '.join(FAILURE_CATEGORIES)}")
    return {"format": FORMAT, "subject": subject, "evaluation_type": evaluation_type, "trigger": trigger,
            "run_id": run_id, "status": status, "failure_category": failure_category,
            "why": why if status not in VERDICTS else None, "model": model, "provider_model": provider_model,
            "judge": judge, "suite_digest": digest, "previous_summary": previous_summary, "evidence": evidence,
            "evidence_sha256": evidence_sha256, "logs": list(logs), "when": when, "gateway_version": gateway_version}


def is_summary(value):
    return (isinstance(value, dict) and value.get("format") == FORMAT and value.get("status") in STATUSES
            and value.get("evaluation_type") in EVALUATION_TYPES and value.get("trigger") in TRIGGERS)


def summary_dir(model=None, team=None, alias=None):
    """The folder of a subject's summaries, relative to the settings folder."""
    return f"evidence/teams/{team}/{alias}" if alias is not None else f"evidence/{model}"


def summary_name(when):
    """"<UTC timestamp>.json" from an ISO time: YYYYMMDDTHHMMSSZ.json."""
    import datetime

    t = datetime.datetime.fromisoformat(when).astimezone(datetime.timezone.utc)
    return t.strftime("%Y%m%dT%H%M%SZ") + ".json"


def summaries(folder, rel_dir):
    """[(path relative to the settings folder, summary or None, sha256)] of a subject, oldest first."""
    if folder is None:
        return []
    d = Path(folder) / rel_dir
    out = []
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        if not _STAMP.match(f.name):
            continue
        data = f.read_bytes()
        try:
            value = json.loads(data)
        except ValueError:
            value = None
        out.append((f"{rel_dir}/{f.name}", value, sha256_hex(data)))
    return out


def previous(found):
    """{"path", "sha256"} of the newest summary, or None."""
    return {"path": found[-1][0], "sha256": found[-1][2]} if found else None


def state(found, model, digest, needs_evidence=True, candidate=False):
    """The state (STATES) from a subject's summaries (summaries()), for its model and current digest."""
    if not needs_evidence and not candidate:
        return "approved"
    values = [v for _, v, _ in found if is_summary(v) and v.get("model") == model]
    now = [v["status"] for v in values if v.get("suite_digest") == digest and v["status"] in VERDICTS]
    if now and now[-1] == "failed":
        return "rejected"
    if candidate:
        return "pending"
    if now:
        return "approved"
    if any(v["status"] == "passed" for v in values):
        return "stale"
    return "pending"


def approves(found, model, digest):
    """True when a subject's summaries approve this model for this configuration: the same check as the settings rules."""
    return state(found, model, digest) == "approved"


def trigger_for(found, model, digest, judge_now, provider_now):
    """Why a subject is evaluated, from its summaries: new_model when it has none; model_version_changed when none is for
    this model; otherwise what changed since its newest pass (the judge, the provider model, or the suites), and
    manual_revalidation when nothing did."""
    values = [v for _, v, _ in found if is_summary(v)]
    mine = [v for v in values if v.get("model") == model]
    if not mine:
        return "model_version_changed" if values else "new_model"
    passed = [v for v in mine if v["status"] == "passed"] or mine
    last = passed[-1]
    if last.get("suite_digest") == digest:
        return "manual_revalidation"
    if last.get("judge") != judge_now:
        return "judge_changed"
    if last.get("provider_model") != provider_now:
        return "model_version_changed"
    return "suite_changed"
