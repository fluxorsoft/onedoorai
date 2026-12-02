"""What the gate must test, from the settings files alone (no Inspect, no keys, no door): the plan step of the gate.

A subject is something that needs evidence:
- a catalogue model with `suites` (a candidate, an approved model whose configuration changed, a stale model): its
  summaries go in settings/evidence/<model>/;
- a team model with its own `suite`: settings/evidence/teams/<team>/<alias>/;
- a team model's suite on another catalogue model, "<team>/<alias>:<model>" (the retirement re-test: the team's suite on
  the replacement, before the team moves): the team model's folder, with the other model in the summary.

Each runs through the eval team's alias on the same catalogue model. The key depends on the model, and LiteLLM's key model
lists keep them apart: a candidate is called with the candidate key, an approved model with the retest key. The judge is
the eval team's `evals.judge` alias, called with the judge key. The digest is onedoorai.evidence.suite_digest: the same
bytes as the settings rules.

Names a run may be given (comma-separated): catalogue models, "<team>/<alias>", "<team>/<alias>:<model>", "candidates",
"stale" (every approved model or team model whose evidence is stale or rejected), "all" (every model and team model with
suites, retiring ones left out). Any name may end in "#<trigger>" to say why it runs (one of evidence.TRIGGERS);
otherwise the trigger comes from the subject's own summaries (evidence.trigger_for).

A stale or rejected subject past its deadline is withdrawn (no longer served, and off the retest key), so it cannot be
run: it is recorded as an error whose reason names the withdrawal ("withdrawn: deadline YYYY-MM-DD passed"), with the
same deadline as the settings rules (Settings.deadline).
"""
import datetime
import hashlib
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from .. import evidence


class PlanError(Exception):
    """The settings cannot be gated as they are (exit 2)."""


def _yaml(text):
    import yaml

    return yaml.safe_load(text) or {}


@dataclass
class Settings:
    catalogue: dict
    teams: dict                      # {team: its file}
    folder: Path = None

    @classmethod
    def read(cls, folder):
        folder = Path(folder)
        teams = {p.stem: _yaml(p.read_text(encoding="utf-8")) for p in sorted((folder / "teams").glob("*.yaml"))}
        return cls(_yaml((folder / "catalogue.yaml").read_text(encoding="utf-8")), teams, folder)

    @classmethod
    def at(cls, ref, folder, git="git", cwd=None):
        """The settings as they were at a git ref (for a diff); None when the folder was not there. Task and sample
        files are not read at the ref: a model whose task file changed is found as stale instead."""
        def show(path):
            r = subprocess.run([git, "show", f"{ref}:{path}"], capture_output=True, text=True, cwd=cwd)
            return r.stdout if r.returncode == 0 else None

        rel = Path(folder).as_posix().strip("/")
        if rel.startswith("./"):
            rel = rel[2:]
        catalogue = show(f"{rel}/catalogue.yaml")
        if catalogue is None:
            return None
        listing = subprocess.run([git, "ls-tree", "--name-only", f"{ref}:{rel}/teams"], capture_output=True, text=True, cwd=cwd)
        names = [n for n in listing.stdout.split() if n.endswith(".yaml")] if listing.returncode == 0 else []
        return cls(_yaml(catalogue), {n[:-5]: _yaml(show(f"{rel}/teams/{n}") or "") for n in names})

    # ---- the evals block ------------------------------------------------------------------------------------------------
    @property
    def evals(self):
        return self.catalogue.get("evals")

    @property
    def eval_team(self):
        return (self.evals or {}).get("team")

    @property
    def eval_team_file(self):
        return self.teams.get(self.eval_team) or {}

    @property
    def eval_team_project(self):
        """Where the eval keys are kept: the team's project, or (a cloud: vm team naming none) the team's name, as
        core/settings defaults it and the key step writes there (live test, 1.1.5)."""
        return self.eval_team_file.get("project") or self.eval_team

    def model_entry(self, model):
        return (self.catalogue.get("models") or {}).get(model) or {}

    def status(self, model):
        return self.model_entry(model).get("status") or "approved"

    def candidates(self):
        return [m for m in (self.catalogue.get("models") or {}) if self.status(m) == "candidate"]

    def judge(self):
        """(door name, catalogue model) of the judge."""
        name = (self.evals or {}).get("judge")
        model = ((self.eval_team_file.get("models") or {}).get(name) or {}).get("model")
        return f"{self.eval_team}-{name}", model

    def eval_key_models(self, role):
        """The eval team's aliases the role's key may call, as the settings rules resolve them."""
        k = (self.eval_team_file.get("eval_keys") or {}).get(role) or {}
        models = self.eval_team_file.get("models") or {}
        if k.get("models") == "*candidates":
            return [a for a, m in models.items() if m.get("model") in self.candidates()]
        if k.get("models") == "*approved":
            judge = (self.evals or {}).get("judge")
            return [a for a, m in models.items() if a != judge and m.get("model") in (self.catalogue.get("models") or {})
                    and self.status(m.get("model")) == "approved"]
        return [a for a in (k.get("models") or []) if a in models]

    @staticmethod
    def role_for(status):
        """The eval key that calls a model: candidates with the candidate key, every other model with the retest key."""
        return "candidate" if status == "candidate" else "retest"

    def digest(self, model=None, team=None, alias=None, on_model=None):
        if alias is not None:
            return evidence.suite_digest(self.catalogue, team_file=self.teams[team], alias=alias,
                                         eval_team_file=self.eval_team_file, folder=self.folder, on_model=on_model)
        return evidence.suite_digest(self.catalogue, model, eval_team_file=self.eval_team_file, folder=self.folder)

    def summaries(self, rel_dir):
        return evidence.summaries(self.folder, rel_dir)

    def model_state(self, model):
        entry = self.model_entry(model)
        needs = entry.get("status") == "approved" and self.evals is not None and bool(entry.get("suites"))
        found = self.summaries(evidence.summary_dir(model))
        return evidence.state(found, model, self.digest(model), needs_evidence=needs, candidate=self.status(model) == "candidate")

    def team_state(self, team, alias):
        m = ((self.teams.get(team) or {}).get("models") or {}).get(alias) or {}
        found = self.summaries(evidence.summary_dir(team=team, alias=alias))
        return evidence.state(found, m.get("model"), self.digest(team=team, alias=alias))

    def deadline(self, model=None, team=None, alias=None):
        """The moment (UTC) a stale or rejected subject stops being served, as the settings rules compute it, or None
        (approved, pending, a candidate, or no date in the settings). Stale: its own stale_until, else evals.changed plus
        evals.stale_days. Rejected: stale_days from its failed verdict's timestamp, or its stale_until when later."""
        utc = datetime.timezone.utc

        def day(value):
            try:
                return datetime.datetime.strptime(str(value), "%Y-%m-%d").replace(tzinfo=utc)
            except (TypeError, ValueError):
                return None

        try:
            days = int((self.evals or {}).get("stale_days", 14))
        except (TypeError, ValueError):
            return None
        if alias is not None:
            entry = ((self.teams.get(team) or {}).get("models") or {}).get(alias) or {}
            model, state = entry.get("model"), self.team_state(team, alias)
            found, digest = self.summaries(evidence.summary_dir(team=team, alias=alias)), self.digest(team=team, alias=alias)
        else:
            entry = self.model_entry(model)
            needs = entry.get("status") == "approved" and self.evals is not None and bool(entry.get("suites"))
            state = self.model_state(model) if needs else "approved"
            found, digest = self.summaries(evidence.summary_dir(model)), self.digest(model)
        values = [(p, v) for p, v, _ in found if evidence.is_summary(v) and v.get("model") == model]
        passed = any(v["status"] == "passed" for _, v in values)
        until = day(entry.get("stale_until"))
        if state == "rejected":
            verdicts = [p for p, v in values if v.get("suite_digest") == digest and v["status"] in evidence.VERDICTS]
            try:
                failed = datetime.datetime.strptime(verdicts[-1].rsplit("/", 1)[1], "%Y%m%dT%H%M%SZ.json").replace(tzinfo=utc)
            except (IndexError, ValueError):
                return None
            if alias is None and not passed:  # a model that never passed is refused by the plan, not withdrawn
                return None
            grace = failed + datetime.timedelta(days=days)
            return until if until is not None and until > grace else grace
        if state == "stale" and passed:
            changed = day((self.evals or {}).get("changed"))
            return until or (changed + datetime.timedelta(days=days) if changed else None)
        return None

    def withdrawn(self, model=None, team=None, alias=None, now=None):
        """"withdrawn: deadline YYYY-MM-DD passed (...)" when the subject's deadline has passed, else None."""
        when = self.deadline(model, team, alias)
        if when is None or (now or datetime.datetime.now(datetime.timezone.utc)) <= when:
            return None
        return (f"withdrawn: deadline {when:%Y-%m-%d} passed (it is no longer served, and the retest key no longer calls "
                f"it): move its stale_until (or evals.changed) forward to re-test it")

    def fingerprint(self):
        """sha256 of the settings as read (catalogue and team files), for the evidence: what the run was tested under."""
        from ..evidence import terraform_json

        return "sha256:" + hashlib.sha256(terraform_json({"catalogue": self.catalogue, "teams": self.teams}).encode()).hexdigest()


@dataclass
class Subject:
    name: str                        # the catalogue model, "<team>/<alias>" or "<team>/<alias>:<model>"
    model: str                       # the catalogue model tested
    door_alias: str                  # the eval team's door name that serves it ("evals-next")
    entries: list                    # [{"suite": name, "task", "thresholds", "limit", ...}]
    digest: str
    summary_dir: str                 # relative to the settings folder; "" when the run approves nothing (a part of the suites)
    store_alias: str = ""            # the folder in the evidence store
    reasons: list = field(default_factory=list)
    role: str = "candidate"          # the eval key that calls the model
    trigger: str = "manual_revalidation"
    evaluation_type: str = "qualification"
    previous_summary: dict = None
    provider_model: str = ""
    tasks: list = None               # a part of the suites only (the scorecard): these tasks


def _door_alias(settings, model, role):
    """The eval team alias on this model that the role's key may call, or None."""
    models = settings.eval_team_file.get("models") or {}
    for a in settings.eval_key_models(role):
        if (models.get(a) or {}).get("model") == model:
            return f"{settings.eval_team}-{a}"
    return None


def _no_door(settings, model, role, what):
    return (f"no eval team model on '{model}' that the {role} key may call (for {what}): add one to "
            f"settings/teams/{settings.eval_team}.yaml, within the {role} key's models")


def _finish(settings, s, found, trigger=None):
    judge_now = evidence.judge(settings.catalogue, settings.eval_team_file)
    s.previous_summary = evidence.previous(found)
    s.trigger = trigger or evidence.trigger_for(found, s.model, s.digest, judge_now, s.provider_model)
    passed_before = any(evidence.is_summary(v) and v.get("model") == s.model and v["status"] == "passed" for _, v, _ in found)
    s.evaluation_type = "retest" if passed_before and settings.status(s.model) != "candidate" else "qualification"
    return s


def model_subject(settings, model, trigger=None):
    entry = (settings.catalogue.get("models") or {}).get(model)
    if entry is None:
        raise PlanError(f"'{model}' is not a catalogue model")
    suites = (settings.evals or {}).get("suites") or {}
    entries = [{"suite": n, **e} for n in entry.get("suites") or [] for e in suites.get(n) or []]
    if not entries:
        raise PlanError(f"catalogue model '{model}' names no suites to run")
    role = settings.role_for(settings.status(model))
    door = _door_alias(settings, model, role)
    gone = settings.withdrawn(model)
    s = Subject(model, model, door or "", entries, settings.digest(model), evidence.summary_dir(model), model,
                reasons=[gone] if gone else [] if door else [_no_door(settings, model, role, model)], role=role,
                provider_model=evidence.provider_model_name(settings.catalogue, model))
    return _finish(settings, s, settings.summaries(s.summary_dir), trigger)


def alias_subject(settings, team, alias, on_model=None, trigger=None):
    entry = ((settings.teams.get(team) or {}).get("models") or {}).get(alias)
    if entry is None or not entry.get("suite"):
        raise PlanError(f"'{team}/{alias}' is not a team model with its own suite")
    if on_model is not None and on_model not in (settings.catalogue.get("models") or {}):
        raise PlanError(f"'{on_model}' is not a catalogue model")
    model = on_model or entry.get("model")
    role = settings.role_for(settings.status(model))
    door = _door_alias(settings, model, role)
    entries = [{"suite": f"{team}/{alias}", **e} for e in entry["suite"]]
    name = f"{team}/{alias}" + (f":{on_model}" if on_model else "")
    # past the deadline: the alias, or the eval team's alias on its model, is withdrawn
    gone = None if on_model else settings.withdrawn(team=team, alias=alias) or settings.withdrawn(model)
    s = Subject(name, model, door or "", entries, settings.digest(team=team, alias=alias, on_model=on_model),
                evidence.summary_dir(team=team, alias=alias), f"{team}-{alias}" + (f"-on-{on_model}" if on_model else ""),
                reasons=[gone] if gone else [] if door else [_no_door(settings, model, role, name)], role=role,
                provider_model=evidence.provider_model_name(settings.catalogue, model))
    return _finish(settings, s, settings.summaries(s.summary_dir), trigger)


def _named(n):
    """"name#trigger" -> (name, trigger or None)."""
    name, _, trig = n.partition("#")
    if trig and trig not in evidence.TRIGGERS:
        raise PlanError(f"'{trig}' is not a trigger ({', '.join(evidence.TRIGGERS)})")
    return name, trig or None


def _stale(settings):
    out = []
    for m in settings.catalogue.get("models") or {}:
        if settings.status(m) == "approved" and settings.model_state(m) in ("stale", "rejected"):
            out.append(("model", m, None))
    for t, f in settings.teams.items():
        for a, e in (f.get("models") or {}).items():
            if e.get("suite") and t != settings.eval_team and settings.team_state(t, a) in ("stale", "rejected"):
                out.append(("alias", f"{t}/{a}", None))
    return out


def _decided(settings, kind, name):
    """True when the subject's summaries already hold a verdict (passed or failed) for its configuration as it is now.
    A diff run (after every merge, evidence included) does not test such a subject again: the verdict stands until the
    configuration changes, so a failed candidate or a rejected model is never turned over by a lucky re-run on an
    unrelated change, and merging the gate's own bot pull request does not start the gate again for it (live test,
    1 December 2026). A re-test by name (`--aliases`, the workflow's input) still runs."""
    if kind == "model":
        model, found, digest = name, settings.summaries(evidence.summary_dir(name)), settings.digest(name)
    else:
        team, alias = name.split(":", 1)[0].split("/", 1)
        model = (((settings.teams.get(team) or {}).get("models") or {}).get(alias) or {}).get("model")
        found, digest = settings.summaries(evidence.summary_dir(team=team, alias=alias)), settings.digest(team=team, alias=alias)
    return any(evidence.is_summary(v) and v.get("model") == model and v.get("suite_digest") == digest
               and v.get("status") in evidence.VERDICTS for _, v, _ in found)


def subjects(settings, names=None, base=None, tasks=None):
    """The subjects to test. names: see the module. With base (the settings before the change) and no names: every
    candidate, every model whose configuration changed (its digest differs), every team model with its own suite that is
    new or changed, and every stale or rejected model. tasks: run only these tasks (a part of the suites, which approves
    nothing: no summary)."""
    if settings.evals is None:  # no governed evaluation in these settings: nothing needs evidence
        if names and {_named(n)[0] for n in names} - {"candidates", "stale", "all"}:
            raise PlanError("the catalogue has no evals block: nothing to gate")
        return []
    wanted = []
    if names:
        for raw in names:
            n, trig = _named(raw)
            if n == "candidates":
                wanted += [("model", m, trig) for m in settings.candidates()]
            elif n == "stale":
                wanted += [(k, x, trig) for k, x, _ in _stale(settings)]
            elif n == "all":
                wanted += [("model", m, trig) for m, e in (settings.catalogue.get("models") or {}).items()
                           if e.get("suites") and settings.status(m) != "retiring"]
                wanted += [("alias", f"{t}/{a}", trig) for t, f in settings.teams.items() for a, e in (f.get("models") or {}).items()
                           if e.get("suite") and t != settings.eval_team]
            elif "/" in n:
                wanted.append(("alias", n, trig))
            else:
                wanted.append(("model", n, trig))
    else:
        old = base
        if old is not None and old.folder is None:  # the same task files: a changed one shows in the stale models below
            old.folder = settings.folder
        wanted += [("model", m, None) for m in settings.candidates() if not _decided(settings, "model", m)]
        for m, e in (settings.catalogue.get("models") or {}).items():
            if not e.get("suites") or settings.status(m) == "retiring":
                continue
            before = None
            if old is not None and old.evals is not None and m in (old.catalogue.get("models") or {}) and (old.catalogue["models"][m] or {}).get("suites"):
                before = old.digest(m)
            if before != settings.digest(m):
                wanted.append(("model", m, None))
        for t, f in settings.teams.items():
            for a, e in (f.get("models") or {}).items():
                if not e.get("suite") or t == settings.eval_team:
                    continue
                o = ((old.teams.get(t) or {}).get("models") or {}).get(a) if old is not None else None
                if o is None or o.get("model") != e.get("model") or not o.get("suite") or old.evals is None \
                        or old.digest(team=t, alias=a) != settings.digest(team=t, alias=a):
                    wanted.append(("alias", f"{t}/{a}", None))
        # stale models are re-tested whatever changed; a rejected one (its verdict for this configuration is failed) is not
        wanted += [x for x in _stale(settings) if not _decided(settings, x[0], x[1])]
    out, seen = [], set()
    for kind, n, trig in wanted:
        if (kind, n) in seen:
            continue
        seen.add((kind, n))
        if kind == "model":
            s = model_subject(settings, n, trig)
        else:
            team_alias, _, on = n.partition(":")
            s = alias_subject(settings, *team_alias.split("/", 1), on_model=on or None, trigger=trig)
        if tasks:
            s.entries = [e for e in s.entries if str(e.get("task", "")).split("@")[0] in tasks]
            if not s.entries:
                continue
            s.tasks, s.summary_dir = list(tasks), ""  # a part of the suites approves nothing
        out.append(s)
    return out
