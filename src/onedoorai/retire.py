"""The retirement re-test: a model near its review date with a `replaced_by` gets its replacement tested before anyone moves.

  onedoorai retest plan --settings settings [--days 30]          one JSON line per model due, with what to do next
  onedoorai retest propose --settings settings --write           the settings edits that make the replacement testable
  onedoorai retest report --settings settings --model <old> --evidence <folder> [--old-evidence <file>]

Off unless a catalogue model (with the evals block) says `replaced_by:`. The onboarding repository's model-watch workflow
runs it every Monday, for each model within its review window (the same --days as its issue):

1. propose: when the replacement cannot be tested yet, a bot pull request makes it testable: an eval team alias on the
   replacement (the eval keys call the eval team's aliases), and, for a replacement no team uses yet that has no status,
   `status: candidate` with the old model's suites. The decision to move stays a reviewed pull request.
2. ready: once that is merged and deployed, the gate runs the replacement's suites and each affected team model's own
   suite on it ("<team>/<alias>:<replacement>"); every outcome is a summary in the settings (a bot pull request).
3. report: a comment on the model's watch issue with each subject's status, the cost per 1,000 samples (new, from the
   run's evidence; old, from the old model's last evidence when there is one, else the same calls at the old model's
   catalogue price) and the evidence links. A marker in the comment (the replacement's digest) keeps the gate from
   running again for the same configuration.

The settings are edited as text (comments and everything else kept), as `onedoorai rotate` does.
"""
import argparse
import datetime
import json
import re
import sys
from pathlib import Path

from . import evidence
from .gate.plan import PlanError, Settings, alias_subject, model_subject

MARKER = "<!-- onedoorai-retest {old} {new} {digest} -->"


def slug(model):
    return re.sub(r"[^a-z0-9]+", "-", model.lower()).strip("-")


def alias_for(model):
    """The eval team alias the re-test adds on the replacement."""
    return ("r-" + slug(model))[:40]


def _review(entry):
    try:
        return datetime.date.fromisoformat(str(entry.get("review_by")))
    except ValueError:
        return None


def users(settings, model):
    """The team models ("<team>/<alias>") on a catalogue model, the eval team's left out."""
    return sorted(f"{t}/{a}" for t, f in settings.teams.items() if t != settings.eval_team
                  for a, m in (f.get("models") or {}).items() if m.get("model") == model)


def eval_alias_on(settings, model, role):
    models = settings.eval_team_file.get("models") or {}
    return next((a for a in settings.eval_key_models(role) if (models.get(a) or {}).get("model") == model), None)


def locations(settings, model):
    """Where an eval alias on the model may run: the model's locations within the eval team's residency."""
    offered = (settings.model_entry(model).get("locations")) or []
    residency = settings.eval_team_file.get("residency")
    allowed = (((settings.catalogue.get("residency") or {}).get(residency) or {}).get("locations")) or []
    return [l for l in offered if l in allowed]


def plan(settings, today, days=30):
    """[{model, replaced_by, review_by, days_left, teams, state, edits, subjects, marker, why}] for each model due."""
    out = []
    if settings.evals is None:
        return out
    for old, entry in (settings.catalogue.get("models") or {}).items():
        new = entry.get("replaced_by")
        review = _review(entry)
        if not new or review is None or (review - today).days > days:
            continue
        item = {"model": old, "replaced_by": new, "review_by": review.isoformat(), "days_left": (review - today).days,
                "teams": users(settings, old), "state": "ready", "edits": {}, "subjects": [], "marker": None, "why": None}
        out.append(item)
        status = settings.status(new)
        new_entry = settings.model_entry(new)
        role = settings.role_for(status)
        if status == "retiring":
            item.update(state="blocked", why=f"the replacement '{new}' is itself retiring")
            continue
        if status != "candidate" and "status" not in new_entry and not users(settings, new) and not new_entry.get("suites"):
            # unused and never evaluated: added as a candidate, with the old model's suites
            item["edits"]["status"] = "candidate"
            item["edits"]["suites"] = list(entry.get("suites") or [])
            role = "candidate"
        has_alias = any((m or {}).get("model") == new for m in (settings.eval_team_file.get("models") or {}).values())
        if not has_alias or item["edits"].get("status"):
            if not has_alias:
                where = locations(settings, new)
                if not where:
                    item.update(state="blocked", why=f"'{new}' is offered nowhere within the eval team's residency")
                    continue
                item["edits"]["alias"] = {"name": alias_for(new), "model": new, "locations": where}
            item["state"] = "propose"
            continue
        if eval_alias_on(settings, new, role) is None:
            item.update(state="blocked", why=f"the eval team's alias on '{new}' is not within the {role} key's models")
            continue
        subjects = []
        if (settings.model_entry(new).get("suites")):
            subjects.append(new)
        for ta in item["teams"]:
            t, a = ta.split("/", 1)
            if ((settings.teams[t].get("models") or {}).get(a) or {}).get("suite"):
                subjects.append(f"{ta}:{new}")
        if not subjects:
            item.update(state="blocked", why=f"neither '{new}' nor the teams on '{old}' name suites to run")
            continue
        digests = []
        for s in subjects:
            try:
                subject = model_subject(settings, s) if "/" not in s else alias_subject(
                    settings, *s.split(":")[0].split("/", 1), on_model=new)
                digests.append(subject.digest)
            except PlanError as e:
                item.update(state="blocked", why=str(e))
                break
        if item["state"] == "blocked":
            continue
        item["subjects"] = subjects  # each with the trigger its own summaries give
        item["marker"] = MARKER.format(old=old, new=new, digest=evidence.digest_of(sorted(digests))[7:23])
    return out


# ---- the edits (text, so comments stay) ---------------------------------------------------------------------------------
def _model_line(text, model):
    """The catalogue's line for a model, within its models: block."""
    m = re.search(r"^models:\s*$", text, re.M)
    if not m:
        raise ValueError("the catalogue has no models: block")
    found = re.compile(rf"^  {re.escape(model)}:(.*)$", re.M).search(text, m.end())
    if not found:
        raise ValueError(f"'{model}' is not in the catalogue's models")
    return found


def edit_catalogue(text, model, status, suites):
    """Adds `status:` and `suites:` to a catalogue model (block or flow style)."""
    found = _model_line(text, model)
    rest = found.group(1).strip()
    if rest.startswith("{"):
        inner = f"status: {status}, suites: [{', '.join(suites)}], "
        brace = found.start(1) + found.group(1).index("{") + 1
        return text[:brace] + inner + text[brace:].lstrip(" ")
    insert = f"\n    status: {status}                # the replacement of a retiring model, to be tested (onedoorai retest)"
    if suites:
        insert += f"\n    suites: [{', '.join(suites)}]"
    return text[:found.end()] + insert + text[found.end():]


def edit_eval_team(text, alias, model, where):
    m = re.search(r"^models:\s*$", text, re.M)
    if not m:
        raise ValueError("the eval team file has no models: block")
    line = f"\n  {alias}: {{model: {model}, locations: [{', '.join(where)}]}}  # the re-test of a retiring model's replacement"
    return text[:m.end()] + line + text[m.end():]


def propose(settings, items, write=False):
    """Applies each proposing item's edits to the settings files; returns the changes."""
    folder = Path(settings.folder)
    changes = []
    for item in items:
        if item["state"] != "propose":
            continue
        e = item["edits"]
        if e.get("status"):
            p = folder / "catalogue.yaml"
            text = edit_catalogue(p.read_text(encoding="utf-8"), item["replaced_by"], e["status"], e.get("suites") or [])
            if write:
                p.write_text(text, encoding="utf-8")
            changes.append({"file": "catalogue.yaml", "model": item["replaced_by"], "status": e["status"], "suites": e.get("suites")})
        if e.get("alias"):
            p = folder / "teams" / f"{settings.eval_team}.yaml"
            text = edit_eval_team(p.read_text(encoding="utf-8"), e["alias"]["name"], e["alias"]["model"], e["alias"]["locations"])
            if write:
                p.write_text(text, encoding="utf-8")
            changes.append({"file": f"teams/{settings.eval_team}.yaml", "alias": e["alias"]["name"], "model": item["replaced_by"]})
    return changes


# ---- the report -------------------------------------------------------------------------------------------------------
def per_thousand(cost, samples):
    return round(cost / samples * 1000, 4) if samples else None


def report(settings, item, runs, old_evidence=None):
    """The comment for the watch issue. runs: the run's evidence JSON documents."""
    old, new = item["model"], item["replaced_by"]
    lines = [f"### Re-test of `{new}`, the replacement of `{old}`", "",
             "| Subject | Status | Type | Trigger | Cost per 1,000 samples (USD) | Evidence |", "|---|---|---|---|---|---|"]
    cost = samples = 0.0
    tokens = {"input": 0, "output": 0}
    unpriced = False  # a run whose calls had no price: its cost is unknown, so the total is too
    for ev in sorted(runs, key=lambda e: e.get("subject", "")):
        n = sum(r.get("samples") or 0 for r in ev.get("runs") or [])
        c = (ev.get("cost_usd") or {}).get("candidate")
        if c is None and n:
            unpriced = True
        cost, samples = cost + (c or 0.0), samples + n
        for k in tokens:
            tokens[k] += ((ev.get("tokens") or {}).get("candidate") or {}).get(k) or 0
        status = ev.get("status") + (f" ({ev['failure_category']})" if ev.get("failure_category") else "")
        k = None if c is None else per_thousand(c, n)
        lines.append(f"| {ev.get('subject')} | **{status}** | {ev.get('evaluation_type')} | {ev.get('trigger')} | "
                     f"{'-' if k is None else k} | {ev.get('evidence_uri') or ''} |")
    new_k = None if unpriced else per_thousand(cost, samples)
    if old_evidence:
        n = sum(r.get("samples") or 0 for r in old_evidence.get("runs") or [])
        c = (old_evidence.get("cost_usd") or {}).get("candidate")
        old_k, how = (None, "its last evidence has no price") if c is None else (per_thousand(c, n), "from its last evidence")
    else:
        facts = settings.model_entry(old).get("price") or {}
        if facts.get("input") is not None and facts.get("output") is not None and samples:
            est = (tokens["input"] * float(facts["input"]) + tokens["output"] * float(facts["output"])) / 1e6
            old_k, how = per_thousand(est, samples), "estimate: the same calls at its catalogue price"
        else:
            old_k, how = None, "no price in the catalogue and no evidence"
    lines += ["", f"- `{new}`: {'-' if new_k is None else f'{new_k} USD'} per 1,000 samples (this run, the model's own calls)",
              f"- `{old}`: {'-' if old_k is None else f'{old_k} USD'} per 1,000 samples ({how})",
              f"- Teams on `{old}`: {', '.join(item['teams']) or 'none'}. Moving is a reviewed pull request; only a "
              "passed summary for the configuration after the move supports it.", "", item["marker"] or ""]
    return "\n".join(lines) + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(prog="onedoorai retest", description="The retirement re-test (replaced_by)")
    sub = p.add_subparsers(dest="step", required=True)
    for name in ("plan", "propose", "report"):
        s = sub.add_parser(name)
        s.add_argument("--settings", default="settings")
        s.add_argument("--days", type=int, default=30)
    sub.choices["propose"].add_argument("--write", action="store_true")
    sub.choices["report"].add_argument("--model", required=True, help="the retiring model")
    sub.choices["report"].add_argument("--evidence", required=True, help="a folder of the run's evidence.json files")
    sub.choices["report"].add_argument("--old-evidence", help="the retiring model's last evidence.json")
    a = p.parse_args(argv)
    settings = Settings.read(a.settings)
    items = plan(settings, datetime.date.today(), a.days)
    if a.step == "plan":
        for item in items:
            print(json.dumps(item), flush=True)
    elif a.step == "propose":
        for c in propose(settings, items, write=a.write):
            print(json.dumps(c), flush=True)
    else:
        item = next((i for i in items if i["model"] == a.model), None)
        if item is None:
            print(f"'{a.model}' is not due for a re-test", file=sys.stderr)
            return 2
        runs = []
        for f in sorted(Path(a.evidence).rglob("evidence.json")):
            doc = json.loads(f.read_text(encoding="utf-8"))
            doc["evidence_uri"] = doc.get("uri") or ""
            runs.append(doc)
        old = json.loads(Path(a.old_evidence).read_text(encoding="utf-8")) if a.old_evidence else None
        sys.stdout.write(report(settings, item, runs, old))
    return 0


if __name__ == "__main__":
    sys.exit(main())
