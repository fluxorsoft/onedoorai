"""What the gate must test, from the settings files alone (no Inspect, no keys, no door): the plan step of the gate.

A subject is something that needs evidence before it can be approved:
- a catalogue model with `suites` (a candidate, or a model whose suites or judge changed): summary
  settings/evidence/<model>.json;
- a team model with its own `suite` (new, or its model or suite changed): settings/evidence/teams/<team>/<alias>.json.

Each runs through the eval team's model on the same catalogue model (the eval team's alias), called with the eval
team's candidate key; the judge is the eval team's `evals.judge` alias, called with the judge key. The digest is
onedoorai.evidence.suite_digest, the same bytes as the settings rules.
"""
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
        """The settings as they were at a git ref (for a diff); None when the folder was not there."""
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

    def status(self, model):
        return ((self.catalogue.get("models") or {}).get(model) or {}).get("status") or "approved"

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
        return [a for a in (k.get("models") or []) if a in models]

    def digest(self, model=None, team=None, alias=None):
        if alias is not None:
            return evidence.suite_digest(self.catalogue, team_file=self.teams[team], alias=alias, eval_team_file=self.eval_team_file)
        return evidence.suite_digest(self.catalogue, model, eval_team_file=self.eval_team_file)

    def fingerprint(self):
        """sha256 of the settings as read (catalogue and team files), for the evidence: what the run was tested under."""
        from ..evidence import terraform_json

        return "sha256:" + hashlib.sha256(terraform_json({"catalogue": self.catalogue, "teams": self.teams}).encode()).hexdigest()


@dataclass
class Subject:
    name: str                        # the catalogue model, or "<team>/<alias>"
    model: str                       # the catalogue model tested
    door_alias: str                  # the eval team's door name that serves it ("evals-next")
    entries: list                    # [{"suite": name, "task", "thresholds", "limit", ...}]
    digest: str
    summary_path: str                # relative to the settings folder: "evidence/<model>.json" or "evidence/teams/<team>/<alias>.json"
    store_alias: str = ""            # the folder in the evidence store
    reasons: list = field(default_factory=list)


def _door_alias(settings, model):
    """The eval team alias on this model that the candidate key may call, or None."""
    models = settings.eval_team_file.get("models") or {}
    for a in settings.eval_key_models("candidate"):
        if (models.get(a) or {}).get("model") == model:
            return f"{settings.eval_team}-{a}"
    return None


def model_subject(settings, model):
    entry = (settings.catalogue.get("models") or {}).get(model)
    if entry is None:
        raise PlanError(f"'{model}' is not a catalogue model")
    suites = (settings.evals or {}).get("suites") or {}
    entries = [{"suite": n, **e} for n in entry.get("suites") or [] for e in suites.get(n) or []]
    if not entries:
        raise PlanError(f"catalogue model '{model}' names no suites to run")
    door = _door_alias(settings, model)
    if door is None:
        raise PlanError(f"no eval team model on '{model}' that the candidate key may call: add one to "
                        f"settings/teams/{settings.eval_team}.yaml (the candidate key's models)")
    return Subject(model, model, door, entries, settings.digest(model), f"evidence/{model}.json", model)


def alias_subject(settings, team, alias):
    entry = ((settings.teams.get(team) or {}).get("models") or {}).get(alias)
    if entry is None or not entry.get("suite"):
        raise PlanError(f"'{team}/{alias}' is not a team model with its own suite")
    model = entry.get("model")
    door = _door_alias(settings, model)
    if door is None:
        raise PlanError(f"no eval team model on '{model}' that the candidate key may call (for {team}/{alias}): add one "
                        f"to settings/teams/{settings.eval_team}.yaml (the candidate key's models)")
    entries = [{"suite": f"{team}/{alias}", **e} for e in entry["suite"]]
    return Subject(f"{team}/{alias}", model, door, entries, settings.digest(team=team, alias=alias),
                   f"evidence/teams/{team}/{alias}.json", f"{team}-{alias}")


def subjects(settings, names=None, base=None):
    """The subjects to test. names: catalogue models or "<team>/<alias>"; "candidates" means every candidate. With base
    (the settings before the change) and no names: every candidate, every model whose suites or judge changed (its
    digest differs), and every team model with its own suite that is new or whose model or suite changed."""
    if settings.evals is None:  # no governed evaluation in these settings: nothing needs evidence
        if names and set(names) != {"candidates"}:
            raise PlanError("the catalogue has no evals block: nothing to gate")
        return []
    wanted = []
    if names:
        for n in names:
            if n == "candidates":
                wanted += [("model", m) for m in settings.candidates()]
            elif "/" in n:
                wanted.append(("alias", n))
            else:
                wanted.append(("model", n))
    else:
        old = base
        wanted += [("model", m) for m in settings.candidates()]
        for m, e in (settings.catalogue.get("models") or {}).items():
            if not e.get("suites") or settings.status(m) == "retiring":
                continue
            before = None
            if old is not None and old.evals is not None and m in (old.catalogue.get("models") or {}) and (old.catalogue["models"][m] or {}).get("suites"):
                before = old.digest(m)
            if before != settings.digest(m):
                wanted.append(("model", m))
        for t, f in settings.teams.items():
            for a, e in (f.get("models") or {}).items():
                if not e.get("suite") or t == settings.eval_team:
                    continue
                o = ((old.teams.get(t) or {}).get("models") or {}).get(a) if old is not None else None
                if o is None or o.get("model") != e.get("model") or not o.get("suite") or old.evals is None \
                        or old.digest(team=t, alias=a) != settings.digest(team=t, alias=a):
                    wanted.append(("alias", f"{t}/{a}"))
    out, seen = [], set()
    for kind, n in wanted:
        if (kind, n) in seen:
            continue
        seen.add((kind, n))
        try:
            out.append(model_subject(settings, n) if kind == "model" else alias_subject(settings, *n.split("/", 1)))
        except PlanError as e:
            if names:  # asked for by name: the settings must allow it
                raise
            # found by the diff: the others still run, and this one is reported with its reason (the gate exits 2)
            out.append(Subject(n, n if kind == "model" else "", "", [], "", "", n.replace("/", "-"), [str(e)]))
    return out
