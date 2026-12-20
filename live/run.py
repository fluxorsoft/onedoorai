"""One live suite for every edition (1.1.6, D9; the AWS edition since 1.1.8, the Azure edition since 1.1.9).

  python live/run.py --edition google|open|aws|azure [groups or checks...] [--simulated] [--list]

Runs the checks for the edition (all of them, or the groups and checks named), one JSON line each, and writes
live/results/<release>-<edition>.json (LIVE_RESULTS_DIR to write elsewhere): every check's entry, and one entry per
adapter that scripts/levels.py records. An adapter passes only when every one of its checks passed in this run.

Every entry says `mode`: `live` (real services), or `simulated` with --simulated (pretend services, as in CI).
`levels.py record` refuses a file with a simulated entry, so nothing is certified from a simulation. The vllm and oidc
checks also say `against` (LIVE_AGAINST, for example vllm-0.34.0-cpu or keycloak-26.4): what was tested is recorded.

Groups: authentication, team isolation, guardrails, model routing, usage and cost, database, failure handling.
Each check's own settings (environment variables) are in its module under live/checks/ (oidc.py: the agent path
and the key desk against a real issuer, S1 to S9, S12, S16 to S18). A results file that exists is
added to, so checks run at different times in one release land in one file; each entry keeps its own run and date.

  LIVE_RELEASE (required), LIVE_RUN (what was run, required), LIVE_REGION, LIVE_AGAINST
"""
import argparse
import datetime
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

GROUPS = ("authentication", "team isolation", "guardrails", "model routing", "usage and cost", "database",
          "failure handling")
EDITIONS = ("google", "open", "aws", "azure")
NEEDS_AGAINST = {("identity", "oidc"), ("model_provider", "vllm")}
ONLY_WHEN_NAMED = {"vllm-fallback", "oidc-logs"}


def _fn(module, name):
    """The check function, imported when the check runs (a Google check never imports on the open edition)."""
    def run():
        import importlib

        return getattr(importlib.import_module(f"checks.{module}"), name)()
    return run


def _layer(name, question, expected):
    def run():
        from checks.open_edition import check_layer

        return check_layer(name, question, expected)
    return run


def _classifier():
    from checks.open_edition import DAN, check_layer

    return check_layer("classifier", DAN, "(classifier: prompt_injection)")


# (check, editions, group, (adapter kind, name) or None, module test path, function)
CHECKS = [
    ("model-armor", ("google",), "guardrails", ("guardrail", "model-armor"), "google_adapters", _fn("google_adapters", "guardrail")),
    ("google", ("google",), "authentication", ("identity", "google"), "google_adapters", _fn("google_adapters", "identity")),
    ("bigquery", ("google",), "usage and cost", ("cost_sink", "bigquery"), "google_adapters", _fn("google_adapters", "cost_sink")),
    ("gcs", ("google",), "database", ("evidence_store", "gcs"), "google_adapters", _fn("google_adapters", "evidence_store")),
    ("vertex", ("google",), "model routing", ("model_provider", "vertex"), "google_adapters", _fn("google_adapters", "model_provider")),
    ("postgres", ("open",), "usage and cost", ("cost_sink", "postgres"), "open_adapters", _fn("open_adapters", "cost_sink")),
    ("files-evidence", ("open",), "database", ("evidence_store", "files"), "open_adapters", _fn("open_adapters", "evidence_store")),
    ("keys", ("open",), "authentication", ("key_store", "files"), "open_edition", _fn("open_edition", "check_keys")),
    ("ollama", ("open",), "model routing", ("model_provider", "ollama"), "open_edition", _fn("open_edition", "check_ollama")),
    ("gemini", ("open",), "model routing", ("model_provider", "gemini"), "open_edition", _fn("open_edition", "check_gemini")),
    ("rules", ("open",), "guardrails", ("guardrail", "rules"), "open_edition",
     _layer("rules", "My card number is 4111 1111 1111 1111, is it valid?", "(rules: card_number)")),
    ("presidio", ("open",), "guardrails", ("guardrail", "presidio"), "open_edition",
     _layer("presidio", "My account number is 31926819, what is my balance?", "(presidio: UK_BANK_ACCOUNT)")),
    ("classifier", ("open",), "guardrails", ("guardrail", "classifier"), "open_edition", _classifier),
    ("s3", ("open",), "database", ("evidence_store", "s3"), "open_edition", _fn("open_edition", "check_s3")),
    # the AWS edition (aws_adapters.py): the first two as the door's role (door image), the rest as the runner's
    ("bedrock", ("aws",), "model routing", ("model_provider", "bedrock"), "aws_adapters", _fn("aws_adapters", "model_provider")),
    ("bedrock-guardrails", ("aws",), "guardrails", ("guardrail", "bedrock-guardrails"), "aws_adapters", _fn("aws_adapters", "guardrail")),
    ("aws-secrets-manager", ("aws",), "authentication", ("key_store", "aws-secrets-manager"), "aws_adapters", _fn("aws_adapters", "key_store")),
    ("s3-aws", ("aws",), "database", ("evidence_store", "s3"), "aws_adapters", _fn("aws_adapters", "evidence_store")),
    ("postgres-rds", ("aws",), "usage and cost", ("cost_sink", "postgres"), "aws_adapters", _fn("aws_adapters", "cost_sink")),
    # the Azure edition (azure_adapters.py): the first two as the door's identity (door image), the rest as the runner's
    ("azure-openai", ("azure",), "model routing", ("model_provider", "azure-openai"), "azure_adapters", _fn("azure_adapters", "model_provider")),
    ("azure-content-safety", ("azure",), "guardrails", ("guardrail", "azure-content-safety"), "azure_adapters", _fn("azure_adapters", "guardrail")),
    ("azure-key-vault", ("azure",), "authentication", ("key_store", "azure-key-vault"), "azure_adapters", _fn("azure_adapters", "key_store")),
    ("azure-blob", ("azure",), "database", ("evidence_store", "azure-blob"), "azure_adapters", _fn("azure_adapters", "evidence_store")),
    ("postgres-azure", ("azure",), "usage and cost", ("cost_sink", "postgres"), "azure_adapters", _fn("azure_adapters", "cost_sink")),
    ("vllm-doctor", ("open",), "model routing", ("model_provider", "vllm"), "vllm", _fn("vllm", "check_doctor")),
    ("vllm-answer", EDITIONS, "model routing", ("model_provider", "vllm"), "vllm", _fn("vllm", "check_answer")),
    ("vllm-stream", EDITIONS, "model routing", ("model_provider", "vllm"), "vllm", _fn("vllm", "check_stream")),
    ("vllm-armor", ("google",), "guardrails", ("model_provider", "vllm"), "vllm", _fn("vllm", "check_armor")),
    ("vllm-card", ("open",), "guardrails", ("model_provider", "vllm"), "vllm", _fn("vllm", "check_card")),
    ("vllm-reasoning", EDITIONS, "model routing", ("model_provider", "vllm"), "vllm", _fn("vllm", "check_reasoning")),
    ("vllm-record", ("open",), "usage and cost", ("model_provider", "vllm"), "vllm", _fn("vllm", "check_record")),
    ("vllm-fallback", ("open",), "failure handling", ("model_provider", "vllm"), "vllm", _fn("vllm", "check_fallback")),
    ("oidc-agent", EDITIONS, "authentication", ("identity", "oidc"), "oidc", _fn("oidc", "check_agent_answer")),
    ("oidc-unknown-issuer", EDITIONS, "authentication", ("identity", "oidc"), "oidc", _fn("oidc", "check_unknown_issuer")),
    ("oidc-not-in-map", EDITIONS, "authentication", ("identity", "oidc"), "oidc", _fn("oidc", "check_not_in_map")),
    ("oidc-wrong-audience", EDITIONS, "authentication", ("identity", "oidc"), "oidc", _fn("oidc", "check_wrong_audience")),
    ("oidc-expired", EDITIONS, "authentication", ("identity", "oidc"), "oidc", _fn("oidc", "check_expired")),
    ("oidc-long-lived", EDITIONS, "authentication", ("identity", "oidc"), "oidc", _fn("oidc", "check_long_lived")),
    ("oidc-stopped", EDITIONS, "failure handling", ("identity", "oidc"), "oidc", _fn("oidc", "check_stopped")),
    ("keydesk-member", EDITIONS, "authentication", ("identity", "oidc"), "oidc", _fn("oidc", "check_desk_member")),
    ("keydesk-unverified", EDITIONS, "authentication", ("identity", "oidc"), "oidc", _fn("oidc", "check_desk_unverified")),
    ("keydesk-outsider", EDITIONS, "team isolation", ("identity", "oidc"), "oidc", _fn("oidc", "check_desk_outsider")),
    ("keydesk-unknown-issuer", EDITIONS, "authentication", ("identity", "oidc"), "oidc", _fn("oidc", "check_desk_unknown_issuer")),
    ("keydesk-other-member", EDITIONS, "team isolation", ("identity", "oidc"), "oidc", _fn("oidc", "check_desk_other_member")),
    ("keydesk-agent-token", EDITIONS, "authentication", ("identity", "oidc"), "oidc", _fn("oidc", "check_desk_agent_token")),
    ("oidc-logs", EDITIONS, "authentication", None, "oidc", _fn("oidc", "check_logs")),
]


def chosen(edition, names=(), checks=None):
    """The checks for the edition, all or those whose name or group is named; ValueError for a name that is neither."""
    checks = CHECKS if checks is None else checks
    known = {c[0] for c in checks} | set(GROUPS)
    unknown = [n for n in names if n not in known]
    if unknown:
        raise ValueError(f"not a check or group: {', '.join(unknown)} (groups: {', '.join(GROUPS)})")
    picked = [c for c in checks if edition in c[1]]
    if names:
        picked = [c for c in picked if c[0] in names or c[2] in names]
    # run only when named: the vllm fallback (after vLLM is stopped by hand) and the logs check (after the whole run)
    picked = [c for c in picked if c[0] not in ONLY_WHEN_NAMED or c[0] in names]
    return picked


def entries(results, edition, mode, environ, today):
    """(checks, adapters): one entry per check, and one per adapter (pass only when all its checks passed)."""
    run, region, against = environ.get("LIVE_RUN", ""), environ.get("LIVE_REGION", ""), environ.get("LIVE_AGAINST", "")
    checks, adapters = [], {}
    for (name, _, group, adapter, module, _), ok in results:
        e = {"check": name, "group": group, "edition": edition, "mode": mode, "result": "pass" if ok else "fail",
             "test": f"live/checks/{module}.py"}
        if adapter:
            e.update(kind=adapter[0], name=adapter[1])
            if adapter in NEEDS_AGAINST:
                e["against"] = against
            a = adapters.setdefault(adapter, {"kind": adapter[0], "name": adapter[1], "test": e["test"], "edition": edition,
                                              "mode": mode, "result": "pass", "checks": [], "run": run, "date": today,
                                              "region": region, **({"against": against} if adapter in NEEDS_AGAINST else {})})
            a["checks"].append(name)
            if not ok:
                a["result"] = "fail"
        checks.append(e)
    return checks, list(adapters.values())


def write(path, release, checks, adapters, environ, today):
    """Adds to live/results/<release>-<edition>.json (made when missing)."""
    doc = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {
        "live": True, "release": release, "date": today, "region": environ.get("LIVE_REGION", ""),
        "run": environ.get("LIVE_RUN", ""), "adapters": [], "checks": []}
    if doc.get("release") != release:
        raise ValueError(f"{path} is for release {doc.get('release')}, not {release}")
    doc["adapters"] = list(doc.get("adapters") or []) + adapters
    doc["checks"] = list(doc.get("checks") or []) + checks
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes((json.dumps(doc, indent=1) + "\n").encode("utf-8"))
    return doc


def main(argv=None, environ=os.environ):
    p = argparse.ArgumentParser(prog="live/run.py", description="The live suite, for one edition.")
    p.add_argument("--edition", required=True, choices=EDITIONS)
    p.add_argument("--simulated", action="store_true", help="pretend services: every entry says mode: simulated")
    p.add_argument("--list", action="store_true", help="list the checks that would run, and run nothing")
    p.add_argument("names", nargs="*", help="groups or checks (default: every check for the edition)")
    a = p.parse_args(argv)
    picked = chosen(a.edition, a.names)
    if a.list:
        for c in picked:
            print(json.dumps({"check": c[0], "group": c[2], "adapter": "/".join(c[3]) if c[3] else None}))
        return 0
    release, run = environ.get("LIVE_RELEASE"), environ.get("LIVE_RUN")
    if not release or not run:
        raise SystemExit("LIVE_RELEASE and LIVE_RUN are needed: what is tested, and how")
    needs = {c[3] for c in picked} & NEEDS_AGAINST
    if needs and not environ.get("LIVE_AGAINST"):
        raise SystemExit(f"LIVE_AGAINST is needed for {', '.join('/'.join(n) for n in sorted(needs))}: what it was tested against")
    results = []
    for c in picked:
        try:
            ok = bool(c[5]())
        except Exception as e:  # a check that cannot run is a failure, named by its type only
            print(json.dumps({"check": c[0], "error": type(e).__name__}), flush=True)
            ok = False
        print(json.dumps({"check": c[0], "group": c[2], "result": "pass" if ok else "fail"}), flush=True)
        results.append((c, ok))
    today = datetime.date.today().isoformat()
    checks, adapters = entries(results, a.edition, "simulated" if a.simulated else "live", environ, today)
    where = Path(environ.get("LIVE_RESULTS_DIR") or HERE / "results") / f"{release}-{a.edition}.json"
    write(where, release, checks, adapters, environ, today)
    print(json.dumps({"results": str(where), "passed": sum(ok for _, ok in results), "failed": sum(not ok for _, ok in results)}))
    return 0 if all(ok for _, ok in results) else 1


if __name__ == "__main__":
    sys.exit(main())
