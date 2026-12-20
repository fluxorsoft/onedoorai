"""Runs each subject's suites through the door with Inspect, reads the scores back from the .eval files, checks the
thresholds, and stores the evidence (write-once) with its summary. Every outcome is recorded: one evidence JSON and one
summary per subject and run, whatever happened.

Statuses (onedoorai.evidence): passed; failed (failure_category quality_threshold: a score below a threshold); error (a
run that broke, a scorer named in the thresholds missing from the log, tagging off, the judge check, a key that could not
be read, a subject the settings cannot test); incomplete (a run that finished with samples missing); cancelled. A problem
with the run is never recorded as a model quality failure. Exit codes: 0 every subject passed; 1 one failed; 2 any other
outcome, or evidence that could not be stored (then the summary is printed in the job's log line, and the log-based alert
on "evidence_stored": false fires).

Thresholds are {scorer: minimum}; a name ending in "_max" is a maximum for the scorer without the suffix
(false_refusals_max: 0.0). The value is the scorer's "accuracy" metric, else its "mean", else its first metric; a name
that is no scorer but a metric of exactly one scorer (the scorecard's attacks_stopped) is that metric.

The provenance (evaluation_type, trigger, run_id, previous_summary) is also given to Inspect as the eval's own metadata
(key "onedoorai") and tags, so the .eval log carries it: no second history.

A door whose guardrail cannot be asked refuses every call with 503 `guardrail_unavailable` (since 1.1.4). The gate never
retries such a call (Inspect would, until the task's time ran out) and records the run as an error naming it: an outage
is never a model quality failure, and never a pass.

The evidence names the LiteLLM version the door runs, as the door's own /health/readiness says (onedoorai.gate.cli),
else LITELLM_VERSION, else null.
"""
import datetime
import hashlib
import json
import os
from pathlib import Path

from .. import __version__, evidence
from ..inspect.ids import HEADER, correlation_id

PASS, BELOW, BROKEN = 0, 1, 2
REQUIRED_HOOK = "onedoorai/onedoorai_correlation"
UNAVAILABLE = "guardrail_unavailable"  # the door's 503 when its guardrail cannot be asked (CONTRACT section 2)
_ORDER = ("error", "cancelled", "incomplete")  # the worst problem with a run names the outcome


class GateError(Exception):
    """The gate cannot give a verdict: an error, never a quality failure."""


def now():
    return datetime.datetime.now(datetime.timezone.utc)


def run_id_for(settings, when=None):
    """"<utc>-<settings fingerprint, 12 characters>": unique per run, and names the settings it ran under."""
    return f"{(when or now()).strftime('%Y%m%dT%H%M%SZ')}-{settings.fingerprint()[7:19]}"


def judge_check(settings, subject):
    """The judge is never the graded model, at run time too: different aliases, different provider models."""
    judge_door, judge_model = settings.judge()
    if not judge_model:
        raise GateError(f"the judge '{judge_door}' is not a model of the eval team")
    if subject.door_alias == judge_door:
        raise GateError(f"the judge is never graded: {subject.name} would run through the judge's own alias {judge_door}")
    if subject.model == judge_model:
        raise GateError(f"the judge is never graded: {subject.name} and the judge {judge_door} are both {judge_model}")
    return judge_door, judge_model


def _value(m):
    for k in ("accuracy", "mean"):
        if k in m:
            return float(m[k].value)
    for k, v in m.items():
        if k != "stderr":
            return float(v.value)
    return None


def metric(log, name):
    scores = (log.results.scores if log.results else []) or []
    for s in scores:
        if s.name == name:
            v = _value(s.metrics or {})
            if v is not None:
                return v
    found = [s.metrics[name] for s in scores if name in (s.metrics or {})]
    if len(found) == 1:
        return float(found[0].value)
    raise GateError(f"scorer '{name}' is not in the log {log.location}")


def checks(log, thresholds):
    out = []
    for name, bound in thresholds.items():
        if name.endswith("_max"):
            value = metric(log, name[:-4])
            out.append({"scorer": name[:-4], "max": bound, "value": round(value, 6), "pass": value <= bound})
        else:
            value = metric(log, name)
            out.append({"scorer": name, "min": bound, "value": round(value, 6), "pass": value >= bound})
    return out


def tagged(log):
    """True when the first sample's model calls each carry its own correlation id (the plug-in was on)."""
    samples = log.samples or []
    if not samples:
        return False
    s = samples[0]
    want = correlation_id(log.eval.eval_id, s.uuid)
    calls = [e for e in s.events or [] if getattr(e, "event", None) == "model"]
    if not calls:
        return False
    for e in calls:
        headers = ((getattr(e.call, "request", None) or {}).get("extra_headers") or {}) if e.call else {}
        if headers.get(HEADER) != want:
            return False
    return True


def guardrail_unavailable(e):
    """True when an exception, or one behind it, is the door's 503 guardrail_unavailable refusal."""
    seen = set()
    while e is not None and id(e) not in seen:
        seen.add(id(e))
        if getattr(e, "status_code", None) == 503 and UNAVAILABLE in f"{getattr(e, 'body', '')} {e}":
            return True
        e = e.__cause__ or e.__context__
    return False


def run_status(log):
    """None when the run finished with every sample, else error | cancelled | incomplete."""
    if log.status == "cancelled":
        return "cancelled"
    if log.status != "success":
        return "error"
    r = log.results
    if r is not None and r.total_samples and r.completed_samples < r.total_samples:
        return "incomplete"
    return None


def resolve(settings, value):
    """A path in the settings folder (suites/faq.py, a samples file) by its full path; anything else (a registry name
    such as inspect_evals/arc_easy, a number) as it is."""
    if settings.folder is not None and isinstance(value, str) and value:
        head = value.split("@")[0]
        path = Path(settings.folder) / head
        if path.is_file():
            return str(path.resolve()) + value[len(head):]
    return value


def resolve_task(settings, task):
    return resolve(settings, task)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


class Gate:
    """One gate run. keys: {"candidate"|"retest"|"judge": value}; store: an EvidenceStore; door: the base URL with /v1."""

    def __init__(self, settings, *, door, keys, store, run_id=None, model_info=False, max_connections=4, commit=None,
                 guardrail=None, eval_fn=None, read_fn=None, say=print, litellm_version=None):
        self.settings, self.door, self.keys, self.store = settings, (door or "").rstrip("/"), keys, store
        self.litellm_version = litellm_version or os.environ.get("LITELLM_VERSION") or None
        self.unavailable = False  # the door answered guardrail_unavailable during the subject being run
        self.run_id = run_id or run_id_for(settings)
        self.model_info, self.max_connections, self.commit = model_info, max_connections, commit
        self.guardrail = guardrail or {"adapter": "model-armor", "rule_set": None}
        self.eval_fn, self.read_fn, self.say = eval_fn, read_fn, say

    def _inspect(self):
        os.environ["INSPECT_REQUIRED_HOOKS"] = REQUIRED_HOOK  # a run without the plug-in fails
        os.environ.pop("ONEDOORAI_INSPECT_TAG", None)
        from inspect_ai import eval as inspect_eval
        from inspect_ai.log import read_eval_log
        from inspect_ai.model import get_model

        if not self.model_info:  # the door does not serve model facts: give Inspect the catalogue's
            from ..inspect import facts

            facts.register(self.settings.catalogue, self.settings.eval_team, self.settings.eval_team_file)
        return self.eval_fn or inspect_eval, self.read_fn or read_eval_log, get_model

    def run(self, subjects):
        """{subject name: result}, and the exit code."""
        results, code = {}, PASS
        for subject in subjects:
            r = self.one(subject)
            results[subject.name] = r
            code = max(code, r["code"])
            line = {"message": "llm eval gate", "subject": subject.name, "status": r["status"], "why": r.get("why"),
                    "evaluation_type": subject.evaluation_type, "trigger": subject.trigger, "evidence": r.get("evidence"),
                    "evidence_stored": r.get("stored", False), "run_id": self.run_id}
            if not r.get("stored") and r.get("summary"):
                line["summary"] = r["summary"]  # the store refused it: the job's log is the only copy
            self.say(json.dumps(line), flush=True)
        return results, code

    def fail_fast(self, model):
        """The model, whose calls the door refuses with guardrail_unavailable are not retried: Inspect retries every 5xx
        until the task's time runs out, and an unavailable guardrail answers the same way every time."""
        api = getattr(model, "api", None)
        retry = getattr(api, "should_retry", None)
        if retry is None:
            return model
        api.onedoorai_gate = self  # Inspect may hand back a model it made before: the gate running now is told
        if getattr(retry, "onedoorai_fail_fast", False):
            return model

        def should_retry(ex):
            if guardrail_unavailable(ex):
                api.onedoorai_gate.unavailable = True
                return False
            return retry(ex)

        should_retry.onedoorai_fail_fast = True
        api.should_retry = should_retry
        return model

    def provenance(self, subject):
        return {"evaluation_type": subject.evaluation_type, "trigger": subject.trigger, "run_id": self.run_id,
                "previous_summary": subject.previous_summary, "subject": subject.name, "suite_digest": subject.digest}

    def one(self, subject):
        """Runs one subject and records its outcome, whatever it is."""
        runs, files, cost, tokens = [], {}, {"candidate": 0.0, "judge": 0.0}, {}
        unpriced = set()  # a role whose calls Inspect could not price (no catalogue price): its cost is unknown, not 0
        judge = {"alias": None, "model": None}
        status, why = None, None
        self.unavailable = False
        try:
            if subject.reasons:
                raise GateError("; ".join(subject.reasons))
            judge_door, judge_model = judge_check(self.settings, subject)
            judge = {"alias": judge_door, "model": judge_model}
            for role in (subject.role, "judge"):
                if not self.keys.get(role):
                    why_not = getattr(self, "key_problems", {}).get(role)
                    raise GateError(f"no {role} key: the eval team's '{role}' eval key is needed" + (f" ({why_not})" if why_not else ""))
            inspect_eval, read_log, get_model = self._inspect()
            candidate = self.fail_fast(get_model(f"litellm-proxy/{subject.door_alias}", base_url=self.door,
                                                 api_key=self.keys[subject.role], model_info=self.model_info))
            grader = self.fail_fast(get_model(f"litellm-proxy/{judge_door}", base_url=self.door, api_key=self.keys["judge"],
                                              model_info=self.model_info))
            log_dir = self.store.log_dir(subject.store_alias, self.run_id)
            problems, below = [], False
            for entry in subject.entries:
                args = {k: resolve(self.settings, v) for k, v in (entry.get("args") or {}).items()}
                logs = inspect_eval(resolve_task(self.settings, entry["task"]), model=candidate, model_roles={"grader": grader},
                                    limit=entry.get("limit"), task_args=args, log_dir=log_dir, display="none",
                                    max_connections=self.max_connections, metadata={"onedoorai": self.provenance(subject)},
                                    tags=["onedoorai", subject.evaluation_type, subject.trigger])
                log = read_log(logs[0].location)  # read back from the file: the evidence is the file
                data = Path(log.location).read_bytes()
                name = Path(log.location).name
                files[name] = data
                row = {"suite": entry["suite"], "task": entry["task"], "eval_id": log.eval.eval_id, "log": name,
                       "log_sha256": sha256(data), "status": log.status,
                       "samples": log.results.completed_samples if log.results else 0, "checks": []}
                for m, u in (log.stats.model_usage or {}).items():
                    who = "judge" if m.endswith("/" + judge_door) else "candidate"
                    if getattr(u, "total_cost", None) is None:
                        if (getattr(u, "input_tokens", 0) or 0) + (getattr(u, "output_tokens", 0) or 0) > 0:
                            unpriced.add(who)
                    else:
                        cost[who] += u.total_cost
                    t = tokens.setdefault(who, {"input": 0, "output": 0})
                    t["input"] += getattr(u, "input_tokens", 0) or 0
                    t["output"] += getattr(u, "output_tokens", 0) or 0
                problem = run_status(log)
                if problem:
                    problems.append((problem, f"{entry['task']}: the run did not finish with every sample ({log.status})"))
                elif not tagged(log):
                    problems.append(("error", f"{entry['task']}: tagging was off (the first sample's model calls carry no {HEADER})"))
                else:
                    try:
                        row["checks"] = checks(log, entry.get("thresholds") or {})
                    except GateError as e:
                        problems.append(("error", str(e)))
                    below |= not all(c["pass"] for c in row["checks"])
                runs.append(row)
            if self.unavailable:  # whatever the scores say (the scorecard counts refusals): no verdict from an outage
                problems.insert(0, ("error", f"the door's guardrail was unavailable (503 {UNAVAILABLE}): its calls were "
                                             "refused, so this run gives no verdict; re-run it when the guardrail answers"))
            if problems:
                status = next(s for s in _ORDER if any(p == s for p, _ in problems))
                why = "; ".join(w for _, w in problems)
            else:
                status = "failed" if below else "passed"
        except GateError as e:
            status, why = "error", str(e)
        except Exception as e:  # anything unexpected: an error, never a pass and never a quality failure
            status, why = "error", f"{type(e).__name__}: {e}"
        cost = {k: None if k in unpriced else v for k, v in cost.items()}
        return self.record(subject, status, why, runs, files, judge, cost, tokens)

    def record(self, subject, status, why, runs, files, judge, cost, tokens):
        base = self.store.uri(subject.store_alias, self.run_id) if hasattr(self.store, "uri") else ""
        for r in runs:
            r["log"] = base + r["log"]
        team = self.settings.eval_team
        try:
            import inspect_ai

            inspect_version = inspect_ai.__version__
        except Exception:
            inspect_version = None
        when = now().isoformat(timespec="seconds")
        failure = "quality_threshold" if status == "failed" else None
        # 1.1.6 (D7, D8): a vLLM model's licence, and a derived price said to be an estimate (only when set)
        entry = ((getattr(self.settings, "catalogue", None) or {}).get("models") or {}).get(subject.model) or {}
        model_facts = {"licence": entry["licence"]} if entry.get("licence") else {}
        if isinstance(entry.get("price"), dict) and "gpu_hour_usd" in entry["price"]:
            model_facts["cost_note"] = "derived from GPU hours and an estimate of tokens per hour: an estimate, never a bill"
        doc = {
            "format": 1, "uri": base + "evidence.json", "subject": subject.name, "alias": subject.door_alias, "model": subject.model,
            "provider_model": subject.provider_model, "door": self.door,
            "settings_digest": self.settings.fingerprint(), "suite_digest": subject.digest, "commit": self.commit,
            "gateway_version": __version__, "litellm_version": self.litellm_version,
            # 1.1.9: where the gate ran (gcp, aws, azure or vm, from the deployment's GATEWAY_CLOUD); absent when not set
            **({"cloud": os.environ["GATEWAY_CLOUD"]} if os.environ.get("GATEWAY_CLOUD") else {}),
            "inspect_version": inspect_version, "guardrail": self.guardrail, "judge": judge,
            "keys": {"model": f"{team}_{subject.role}", "judge": f"{team}_judge"},  # names, never values
            **self.provenance(subject), **model_facts, "when": when, "status": status, "failure_category": failure,
            "why": why if status not in evidence.VERDICTS else None,
            "tasks": subject.tasks,  # a part of the suites only (no summary), or null
            # null: the calls were made but had no price (the catalogue names none for the model); never a made-up 0
            "cost_usd": {k: None if v is None else round(v, 6) for k, v in cost.items()}, "tokens": tokens, "runs": runs,
        }
        body = json.dumps(doc, indent=1).encode()
        summary, summary_path = None, None
        if subject.summary_dir and subject.digest:
            summary = evidence.summary(subject=subject.name, evaluation_type=subject.evaluation_type, trigger=subject.trigger,
                                       run_id=self.run_id, status=status, failure_category=failure, why=doc["why"],
                                       model=subject.model, provider_model=subject.provider_model, judge=judge,
                                       digest=subject.digest, previous_summary=subject.previous_summary,
                                       evidence=base + "evidence.json", evidence_sha256=sha256(body),
                                       logs=[{"uri": r["log"], "sha256": r["log_sha256"]} for r in runs], when=when,
                                       gateway_version=__version__)
            summary_path = f"{subject.summary_dir}/{evidence.summary_name(when)}"
        out = {**files, "evidence.json": body}
        if summary is not None:
            out["summary/" + summary_path] = (json.dumps(summary, indent=2) + "\n").encode()
        code = PASS if status == "passed" else BELOW if status == "failed" else BROKEN
        result = {"status": status, "why": doc["why"], "code": code, "evidence": base + "evidence.json", "summary": summary,
                  "summary_path": summary_path, "cost_usd": doc["cost_usd"], "tokens": tokens, "runs": runs, "stored": False}
        try:
            result["ref"] = self.store.put(subject.store_alias, self.run_id, out)
            result["stored"] = True
        except Exception as e:
            result.update(code=BROKEN, why=f"the evidence could not be stored ({type(e).__name__}: {e})"
                          + (f"; the run: {status}" if status else ""))
        return result
