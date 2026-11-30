"""Runs each subject's suites through the door with Inspect, reads the scores back from the .eval files, checks the
thresholds, and stores the evidence (write-once) with its summary.

Exit codes: 0 every subject passed; 1 a score is below a threshold; 2 a run did not finish, a scorer named in the
thresholds is not in the log, tagging was off (the first sample's model calls carry no X-Task-Id), the judge check
failed, a key could not be read, or the evidence could not be stored. A pass without stored evidence is not a pass.

Thresholds are {scorer: minimum}; a name ending in "_max" is a maximum for the scorer without the suffix
(false_refusals_max: 0.0). The value is the scorer's "accuracy" metric, else its "mean", else its first metric.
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


class GateError(Exception):
    """The gate cannot give a verdict (exit 2)."""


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


def metric(log, scorer):
    for s in (log.results.scores if log.results else []) or []:
        if s.name == scorer:
            m = s.metrics or {}
            for k in ("accuracy", "mean"):
                if k in m:
                    return float(m[k].value)
            for k, v in m.items():
                if k != "stderr":
                    return float(v.value)
    raise GateError(f"scorer '{scorer}' is not in the log {log.location}")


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


def resolve_task(settings, task):
    """A task file in the settings folder (suites/faq.py) by its full path; anything else (a registry name such as
    inspect_evals/arc_easy) as it is."""
    if settings.folder is not None:
        path = Path(settings.folder) / task.split("@")[0]
        if path.exists():
            return str(path.resolve()) + (task[len(task.split("@")[0]):])
    return task


def sha256(data):
    return hashlib.sha256(data).hexdigest()


class Gate:
    """One gate run. keys: {"candidate": value, "judge": value}; store: an EvidenceStore; door: the base URL with /v1."""

    def __init__(self, settings, *, door, keys, store, run_id=None, model_info=False, max_connections=4, commit=None,
                 guardrail=None, eval_fn=None, read_fn=None, say=print):
        self.settings, self.door, self.keys, self.store = settings, door.rstrip("/"), keys, store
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
            try:
                r = self.one(subject)
            except GateError as e:
                r = {"verdict": "error", "why": str(e), "code": BROKEN}
            except Exception as e:  # anything unexpected: no verdict, never a pass
                r = {"verdict": "error", "why": f"{type(e).__name__}: {e}", "code": BROKEN}
            results[subject.name] = r
            code = max(code, r["code"])
            self.say(json.dumps({"message": "llm eval gate", "subject": subject.name, "verdict": r["verdict"],
                                 "why": r.get("why"), "evidence": r.get("evidence"), "run_id": self.run_id}), flush=True)
        return results, code

    def one(self, subject):
        if subject.reasons:
            raise GateError("; ".join(subject.reasons))
        judge_door, judge_model = judge_check(self.settings, subject)
        for role in ("candidate", "judge"):
            if not self.keys.get(role):
                raise GateError(f"no {role} key: the eval team's '{role}' eval key is needed")
        inspect_eval, read_log, get_model = self._inspect()
        candidate = get_model(f"litellm-proxy/{subject.door_alias}", base_url=self.door, api_key=self.keys["candidate"],
                              model_info=self.model_info)
        judge = get_model(f"litellm-proxy/{judge_door}", base_url=self.door, api_key=self.keys["judge"], model_info=self.model_info)
        log_dir = self.store.log_dir(subject.store_alias, self.run_id)
        runs, files, broken, below = [], {}, [], False
        cost = {"candidate": 0.0, "judge": 0.0}
        for entry in subject.entries:
            logs = inspect_eval(resolve_task(self.settings, entry["task"]), model=candidate, model_roles={"grader": judge},
                                limit=entry.get("limit"), task_args=entry.get("args") or {}, log_dir=log_dir,
                                display="none", max_connections=self.max_connections)
            log = read_log(logs[0].location)  # read back from the file: the evidence is the file
            data = Path(log.location).read_bytes()
            name = Path(log.location).name
            files[name] = data
            row = {"suite": entry["suite"], "task": entry["task"], "eval_id": log.eval.eval_id, "log": name,
                   "log_sha256": sha256(data), "status": log.status,
                   "samples": log.results.completed_samples if log.results else 0, "checks": []}
            for m, u in (log.stats.model_usage or {}).items():
                c = getattr(u, "total_cost", None) or 0.0
                cost["judge" if m.endswith("/" + judge_door) else "candidate"] += c
            if log.status != "success":
                broken.append(f"{entry['task']}: the run did not finish ({log.status})")
            elif not tagged(log):
                broken.append(f"{entry['task']}: tagging was off (the first sample's model calls carry no {HEADER})")
            else:
                row["checks"] = checks(log, entry.get("thresholds") or {})
                below |= not all(c["pass"] for c in row["checks"])
            runs.append(row)
        verdict = "error" if broken else "fail" if below else "pass"
        if broken:  # no verdict: the logs are kept as evidence of what happened, but no summary is written
            self.put(subject, files)
            raise GateError("; ".join(broken))
        return self.evidence(subject, runs, files, verdict, judge_door, judge_model, cost)

    def put(self, subject, files):
        try:
            return self.store.put(subject.store_alias, self.run_id, files)
        except Exception as e:
            raise GateError(f"the evidence could not be stored ({type(e).__name__}: {e})") from None

    def evidence(self, subject, runs, files, verdict, judge_door, judge_model, cost):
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
        doc = {
            "format": 1, "subject": subject.name, "alias": subject.door_alias, "model": subject.model, "door": self.door,
            "settings_digest": self.settings.fingerprint(), "suite_digest": subject.digest, "commit": self.commit,
            "gateway_version": __version__, "litellm_version": os.environ.get("LITELLM_VERSION"),
            "inspect_version": inspect_version, "guardrail": self.guardrail,
            "judge": {"alias": judge_door, "model": judge_model},
            "keys": {"candidate": f"{team}_candidate", "judge": f"{team}_judge"},  # names, never values
            "when": when, "verdict": verdict, "run_id": self.run_id,
            "cost_usd": {k: round(v, 6) for k, v in cost.items()}, "runs": runs,
        }
        body = json.dumps(doc, indent=1).encode()
        summary = evidence.summary(subject=subject.name if "/" not in subject.name else subject.name.replace("/", "-"),
                                   model=subject.model, digest=subject.digest, verdict=verdict,
                                   evidence=base + "evidence.json", evidence_sha256=sha256(body),
                                   logs=[{"uri": r["log"], "sha256": r["log_sha256"]} for r in runs], when=when,
                                   gateway_version=__version__)
        files = {**files, "evidence.json": body,
                 "summary/" + subject.summary_path: (json.dumps(summary, indent=2) + "\n").encode()}
        ref = self.put(subject, files)
        return {"verdict": verdict, "code": PASS if verdict == "pass" else BELOW, "evidence": base + "evidence.json",
                "summary": summary, "summary_path": subject.summary_path, "ref": ref}
