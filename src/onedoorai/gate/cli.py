"""onedoorai gate: see onedoorai.gate."""
import argparse
import json
import os
import re
import sys
from pathlib import Path

from .plan import PlanError, Settings, subjects


def _store(name, bucket, endpoint=None):
    from ..core.adapters import load

    settings = {"bucket": bucket} if bucket else {}
    if endpoint:
        settings["endpoint"] = endpoint
    return load("evidence_store", name, **settings)


def _write_summaries(results, folder):
    for r in results.values():
        # only a summary whose evidence the store holds (live test, 1.1.5): a refused one is in the job's log line only
        if r.get("summary") and r.get("summary_path") and r.get("stored"):
            path = Path(folder) / r["summary_path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(r["summary"], indent=2) + "\n", encoding="utf-8")


VERSION = re.compile(r"^[0-9][0-9A-Za-z.+-]{0,40}$")


def door_litellm_version(door, timeout=10):
    """The LiteLLM version the door runs, from its /health/readiness (an inference door serves it without a key), or
    None. Never fails the gate. The door's filter names it in the X-LiteLLM-Version header (live test, 1 December 2026:
    LiteLLM 1.110.3's public readiness answer has only status and db); a LiteLLM that names it in the body is read too.
    Where readiness is not reachable, the model list's answer carries the same header."""
    import urllib.request

    base = (door or "").rstrip("/")
    base = base[:-3] if base.endswith("/v1") else base
    if not base.startswith(("http://", "https://")):
        return None
    import urllib.error

    def ok(v):
        return isinstance(v, str) and bool(VERSION.match(v))

    # readiness first; then the model list, which a load balancer that serves only the inference paths lets through
    # (the Google edition; live test 1.1.4): without a key it answers 401, with the header all the same
    for path in ("/health/readiness", "/v1/models"):
        try:
            with urllib.request.urlopen(base + path, timeout=timeout) as r:
                value = r.headers.get("x-litellm-version")
                if not ok(value) and path == "/health/readiness":
                    value = json.loads(r.read(65536) or b"{}").get("litellm_version")
        except urllib.error.HTTPError as e:
            value = e.headers.get("x-litellm-version") if e.headers else None
        except Exception:
            value = None
        if ok(value):
            return value
    return None


def _split(value):
    return [n.strip() for n in value.split(",") if n.strip()] if value else None


def main(argv=None, *, store=None, keys=None, eval_fn=None, read_fn=None, version_fn=door_litellm_version):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["pr"]:
        return pr_main(argv[1:])
    p = argparse.ArgumentParser(prog="onedoorai gate", description="Run the catalogue's eval suites through the door; "
                                "exit 0 passed, 1 failed (below a threshold), 2 any other outcome (error, incomplete, "
                                "cancelled) or evidence not stored")
    p.add_argument("--settings", default=os.environ.get("GATE_SETTINGS", "settings"), help="the settings folder")
    what = p.add_mutually_exclusive_group()
    what.add_argument("--aliases", default=os.environ.get("GATE_ALIASES"),
                      help="comma-separated: catalogue models, <team>/<alias>, <team>/<alias>:<model>, 'candidates', "
                           "'stale' or 'all'; each may end in #<trigger>")
    what.add_argument("--base", help="a git ref: test what changed in the settings since it, and every stale model")
    p.add_argument("--tasks", default=os.environ.get("GATE_TASKS"),
                   help="comma-separated: run only these tasks (the scorecard); such a run approves nothing (no summary)")
    p.add_argument("--list", action="store_true", help="print the subjects as JSON and stop (no keys, no door)")
    p.add_argument("--door", default=os.environ.get("GATE_DOOR"), help="the door's base address, ending in /v1")
    p.add_argument("--keys", default=os.environ.get("GATE_KEYS", "env"),
                   help="where the eval keys are read: env, secret-manager, files (the files key store, KEY_STORE_DIR), "
                        "or another installed key store (aws-secrets-manager)")
    p.add_argument("--store", default=os.environ.get("EVIDENCE_STORE", "gcs"), help="the evidence store adapter")
    p.add_argument("--bucket", default=os.environ.get("EVIDENCE_BUCKET"))
    p.add_argument("--run-id", default=os.environ.get("GATE_RUN_ID"))
    p.add_argument("--summaries", help="also write each summary under this folder (as settings/evidence/...)")
    p.add_argument("--door-model-info", action="store_true", default=os.environ.get("MODEL_INFO_ON") == "1",
                   help="the door serves model facts (MODEL_INFO_ON); otherwise the catalogue's are given to Inspect")
    p.add_argument("--max-connections", type=int, default=int(os.environ.get("GATE_MAX_CONNECTIONS", "4")))
    p.add_argument("--commit", default=os.environ.get("GATE_COMMIT"))
    a = p.parse_args(argv)
    try:
        settings = Settings.read(a.settings)
        base = Settings.at(a.base, a.settings) if a.base else None
        names = _split(a.aliases)
        if a.base is None and not names:
            names = ["candidates"]
        todo = subjects(settings, names, base, tasks=_split(a.tasks))
    except (PlanError, OSError, ValueError) as e:
        print(json.dumps({"message": "llm eval gate", "status": "error", "why": str(e)}), flush=True)
        return 2
    if a.list:
        print(json.dumps([{"subject": s.name, "model": s.model, "alias": s.door_alias, "role": s.role, "digest": s.digest,
                           "summaries": s.summary_dir, "evaluation_type": s.evaluation_type, "trigger": s.trigger,
                           "previous_summary": s.previous_summary, "reasons": s.reasons,
                           "tasks": [e["task"] for e in s.entries]} for s in todo], indent=1))
        return 0
    if not todo:
        print(json.dumps({"message": "llm eval gate", "status": "passed", "why": "nothing to test"}), flush=True)
        return 0
    from .run import Gate

    problems = {}  # a key that could not be read: each subject that needs it is recorded as an error, with its evidence
    try:
        if not a.door:
            raise ValueError("the door's address is needed (--door or GATE_DOOR)")
        if keys is None:
            from . import keys as k

            roles = sorted({"judge"} | {s.role for s in todo if not s.reasons})
            if a.keys == "env":
                keys = k.from_env()
            elif a.keys != "secret-manager":  # the files key store (since 1.1.5) or another one by name (aws-secrets-manager),
                from ..core.adapters import load  # one role at a time as below

                key_store, keys = load("key_store", a.keys), {}
                for r in roles:
                    try:
                        keys.update(k.from_key_store(key_store, settings.eval_team_project, roles=[r]))
                    except RuntimeError as e:
                        problems[r] = str(e)
            else:  # one role at a time (live test, 1 December 2026: an unreadable judge key stopped the run with no record)
                keys = {}
                for r in roles:
                    try:
                        keys.update(k.from_secret_manager(settings.eval_team_file.get("project"), roles=[r]))
                    except RuntimeError as e:
                        problems[r] = str(e)
        if store is None:
            store = _store(a.store, a.bucket)
    except Exception as e:
        print(json.dumps({"message": "llm eval gate", "status": "error", "why": str(e), "evidence_stored": False}), flush=True)
        return 2
    from .run import run_id_for

    run_id = a.run_id or run_id_for(settings)
    try:  # 1.1.6 (G3): a reused run id stops the gate before any suite runs; the write-once put stays the guard
        used = sorted({s.store_alias for s in todo if any(r.run_id == run_id for r in store.list(s.store_alias))})
    except Exception as e:
        print(json.dumps({"message": "llm eval gate", "status": "error", "why": f"the evidence store could not be listed: {e}",
                          "evidence_stored": False}), flush=True)
        return 2
    if used:
        print(json.dumps({"message": "llm eval gate", "status": "error", "evidence_stored": False,
                          "why": f"run id {run_id} is already in the evidence store for {', '.join(used)}: use a new run id"}),
              flush=True)
        return 2
    guardrail = {"adapter": ((settings.catalogue.get("adapters") or {}).get("guardrail") or "model-armor"),
                 "rule_set": settings.eval_team_file.get("safety")}
    gate = Gate(settings, door=a.door, keys=keys, store=store, run_id=run_id, model_info=a.door_model_info,
                max_connections=a.max_connections, commit=a.commit, guardrail=guardrail, eval_fn=eval_fn, read_fn=read_fn,
                litellm_version=version_fn(a.door))
    gate.key_problems = problems
    results, code = gate.run(todo)
    if a.summaries:
        _write_summaries(results, a.summaries)
    return code


def pr_main(argv):
    from .pr import open_pr

    p = argparse.ArgumentParser(prog="onedoorai gate pr", description="Open the bot pull request with the gate's summaries")
    p.add_argument("--from", dest="source", required=True, help="the run's summary folders, copied from the evidence store")
    p.add_argument("--settings", default="settings", help="the settings folder in the repository")
    p.add_argument("--run-id", required=True)
    p.add_argument("--base", default="main")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    for cmd in open_pr(a.source, settings=a.settings, run_id=a.run_id, base=a.base, dry_run=a.dry_run):
        print(" ".join(cmd[:4]) + (" ..." if len(cmd) > 4 else ""))
    return 0
