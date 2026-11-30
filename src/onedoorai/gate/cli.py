"""onedoorai gate: see onedoorai.gate."""
import argparse
import json
import os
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
        if r.get("summary"):
            path = Path(folder) / r["summary_path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(r["summary"], indent=2) + "\n", encoding="utf-8")


def main(argv=None, *, store=None, keys=None, eval_fn=None, read_fn=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["pr"]:
        return pr_main(argv[1:])
    p = argparse.ArgumentParser(prog="onedoorai gate", description="Run the catalogue's eval suites through the door; "
                                "exit 0 pass, 1 below a threshold, 2 no verdict (did not finish, tagging off, evidence not stored)")
    p.add_argument("--settings", default=os.environ.get("GATE_SETTINGS", "settings"), help="the settings folder")
    what = p.add_mutually_exclusive_group()
    what.add_argument("--aliases", default=os.environ.get("GATE_ALIASES"),
                      help="comma-separated: catalogue models, <team>/<alias>, or 'candidates'")
    what.add_argument("--base", help="a git ref: test what changed in the settings since it")
    p.add_argument("--list", action="store_true", help="print the subjects as JSON and stop (no keys, no door)")
    p.add_argument("--door", default=os.environ.get("GATE_DOOR"), help="the door's base address, ending in /v1")
    p.add_argument("--keys", choices=["env", "secret-manager"], default=os.environ.get("GATE_KEYS", "env"))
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
        names = [n.strip() for n in a.aliases.split(",") if n.strip()] if a.aliases else None
        if a.base is None and not names:
            names = ["candidates"]
        todo = subjects(settings, names, base)
    except (PlanError, OSError, ValueError) as e:
        print(json.dumps({"message": "llm eval gate", "verdict": "error", "why": str(e)}), flush=True)
        return 2
    if a.list:
        print(json.dumps([{"subject": s.name, "model": s.model, "alias": s.door_alias, "digest": s.digest,
                           "summary": s.summary_path, "tasks": [e["task"] for e in s.entries]} for s in todo], indent=1))
        return 0
    if not todo:
        print(json.dumps({"message": "llm eval gate", "verdict": "pass", "why": "nothing to test"}), flush=True)
        return 0
    from .run import Gate

    try:
        if not a.door:
            raise ValueError("the door's address is needed (--door or GATE_DOOR)")
        if keys is None:
            from . import keys as k

            keys = k.from_env() if a.keys == "env" else k.from_secret_manager(settings.eval_team_file.get("project"))
        if store is None:
            store = _store(a.store, a.bucket)
    except Exception as e:
        print(json.dumps({"message": "llm eval gate", "verdict": "error", "why": str(e)}), flush=True)
        return 2
    guardrail = {"adapter": ((settings.catalogue.get("adapters") or {}).get("guardrail") or "model-armor"),
                 "rule_set": settings.eval_team_file.get("safety")}
    gate = Gate(settings, door=a.door, keys=keys, store=store, run_id=a.run_id, model_info=a.door_model_info,
                max_connections=a.max_connections, commit=a.commit, guardrail=guardrail, eval_fn=eval_fn, read_fn=read_fn)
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
