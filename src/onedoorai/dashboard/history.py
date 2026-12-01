"""The settings' history in Git, for the approvals page: who changed which model's status, and in which pull request.

Every approval is a merged pull request (founder decision 5), so the approver is recorded in Git; the dashboard only reads
it. Two sources, both read-only:

- a clone (or a read-only mirror) of the settings repository: `git log` and `git show`, nothing else;
- a history file written from such a clone (`onedoorai dashboard history`), for a dashboard with no clone: the Google
  Cloud edition bakes it into the dashboard's image at deploy time, beside the settings.

The history (format 1):

  {"format": 1, "head": "<sha>", "settings": "<the settings folder in the repository>",
   "commits": [{"sha", "when", "author", "subject", "pr": <number or null>,
                "changes": [{"kind": "status", "model": m, "from": "candidate", "to": "approved"},
                            {"kind": "model_added" | "model_removed", "model": m, "to": status},
                            {"kind": "team_model", "team": t, "alias": a, "from": model or null, "to": model or null},
                            {"kind": "summary", "path": "evidence/<model>/<ts>.json", "subject", "status"}]}]}

Newest first, at most `limit` commits that touched the settings folder.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

FORMAT = 1
PR = (re.compile(r"^Merge pull request #(\d+)\b"), re.compile(r"\(#(\d+)\)\s*$"))
_SEP = "\x1f"


def _yaml(text):
    import yaml

    try:
        return yaml.safe_load(text or "") or {}
    except Exception:
        return {}


class Git:
    """git, read-only: only `log`, `show` and `rev-parse` are ever run."""

    def __init__(self, folder, git=None):
        self.git = git or shutil.which("git")
        if not self.git:
            raise RuntimeError("git is not installed")
        self.folder = Path(folder).resolve()
        top = self.run("rev-parse", "--show-toplevel")
        if top is None:
            raise RuntimeError(f"{folder} is not in a Git repository")
        self.top = Path(top.strip()).resolve()
        self.rel = self.folder.relative_to(self.top).as_posix() if self.folder != self.top else "."

    def run(self, *args):
        assert args[0] in ("log", "show", "rev-parse"), args  # read-only, by construction
        r = subprocess.run([self.git, "-c", "safe.directory=*", "-C", str(self.folder), *args], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=60, stdin=subprocess.DEVNULL)
        return r.stdout if r.returncode == 0 else None

    def head(self):
        out = self.run("rev-parse", "HEAD")
        return out.strip() if out else None

    def show(self, sha, path):
        return self.run("show", f"{sha}:{path}")


def _pr(subject):
    for p in PR:
        m = p.search(subject or "")
        if m:
            return int(m.group(1))
    return None


def _statuses(catalogue):
    return {m: (e or {}).get("status") or "approved" for m, e in ((catalogue or {}).get("models") or {}).items()}


def changes(before, after, added_files, read_file):
    """What a commit changed, from the settings before and after it. before/after: {"catalogue": dict, "teams": {team:
    dict}}; added_files: paths added under the settings folder; read_file(path) gives an added file's text."""
    out = []
    old, new = _statuses(before["catalogue"]), _statuses(after["catalogue"])
    for m in sorted(set(old) | set(new)):
        if m not in old:
            out.append({"kind": "model_added", "model": m, "to": new[m]})
        elif m not in new:
            out.append({"kind": "model_removed", "model": m, "to": None})
        elif old[m] != new[m]:
            out.append({"kind": "status", "model": m, "from": old[m], "to": new[m]})
    for team in sorted(set(before["teams"]) | set(after["teams"])):
        a = ((before["teams"].get(team) or {}).get("models") or {})
        b = ((after["teams"].get(team) or {}).get("models") or {})
        for alias in sorted(set(a) | set(b)):
            x, y = (a.get(alias) or {}).get("model"), (b.get(alias) or {}).get("model")
            if x != y:
                out.append({"kind": "team_model", "team": team, "alias": alias, "from": x, "to": y})
    for path in added_files:
        if path.startswith("evidence/") and path.endswith(".json"):
            try:
                value = json.loads(read_file(path) or "{}")
            except ValueError:
                value = {}
            out.append({"kind": "summary", "path": path, "subject": value.get("subject"), "status": value.get("status")})
    return out


def from_git(folder, limit=200, git=None):
    """The history of the settings folder (a folder inside a Git work tree)."""
    g = Git(folder, git)
    rel = g.rel
    log = g.run("log", f"-n{int(limit)}", f"--format=%H{_SEP}%P{_SEP}%cI{_SEP}%an{_SEP}%s", "--", ".") or ""
    commits = []
    for line in log.splitlines():
        parts = line.split(_SEP)
        if len(parts) != 5:
            continue
        sha, parents, when, author, subject = parts
        parent = parents.split()[0] if parents.strip() else None
        names = g.run("show", "--format=", "--name-status", "--no-renames", "-m", "--first-parent", sha, "--", ".") or ""
        touched, added = set(), []
        for row in names.splitlines():
            bits = row.split("\t")
            if len(bits) >= 2:
                path = bits[-1]
                inner = path[len(rel) + 1:] if rel != "." and path.startswith(rel + "/") else path if rel == "." else None
                if inner is None:
                    continue
                touched.add(inner)
                if bits[0].startswith("A"):
                    added.append(inner)

        def read(sha_, inner):
            return g.show(sha_, inner if rel == "." else f"{rel}/{inner}") if sha_ else None

        def state(sha_):
            teams = {}
            for inner in sorted(t for t in touched if t.startswith("teams/") and t.endswith(".yaml") and t.count("/") == 1):
                teams[inner[6:-5]] = _yaml(read(sha_, inner))
            return {"catalogue": _yaml(read(sha_, "catalogue.yaml")) if "catalogue.yaml" in touched else {}, "teams": teams}

        if "catalogue.yaml" in touched or any(t.startswith("teams/") for t in touched) or added:
            before, after = state(parent), state(sha)
            if "catalogue.yaml" not in touched:  # unchanged: no status change to find
                before["catalogue"] = after["catalogue"] = {}
            found = changes(before, after, sorted(added), lambda p: read(sha, p))
        else:
            found = []
        commits.append({"sha": sha, "when": when, "author": author, "subject": subject, "pr": _pr(subject),
                        "changes": found})
    return {"format": FORMAT, "head": g.head(), "settings": rel, "commits": commits}


def from_file(path):
    with open(path, encoding="utf-8") as f:
        value = json.load(f)
    if not isinstance(value, dict) or value.get("format") != FORMAT or not isinstance(value.get("commits"), list):
        raise ValueError(f"{path} is not a settings history (format {FORMAT})")
    return value


def empty(why):
    return {"format": FORMAT, "head": None, "settings": None, "commits": [], "why": why}


def load(folder=None, file=None, limit=200):
    """The history from a file when one is given, else from Git around the settings folder, else an empty history that
    says why (the pages still work)."""
    if file:
        try:
            return from_file(file)
        except (OSError, ValueError) as e:
            return empty(f"the history file could not be read ({type(e).__name__})")
    if folder:
        try:
            return from_git(folder, limit)
        except Exception as e:
            return empty(f"no Git history for the settings ({e})")
    return empty("no settings folder")


def main(argv=None):
    import argparse

    p = argparse.ArgumentParser(prog="onedoorai dashboard history",
                                description="Write the settings' history in Git as a file, for a dashboard with no clone")
    p.add_argument("--settings", default=os.environ.get("DASHBOARD_SETTINGS", "settings"))
    p.add_argument("--out", required=True)
    p.add_argument("--limit", type=int, default=200)
    a = p.parse_args(argv)
    try:
        value = from_git(a.settings, a.limit)
    except Exception as e:  # a shallow or missing clone: the dashboard says so, the build goes on
        value = empty(f"no Git history for the settings ({e})")
    Path(a.out).write_text(json.dumps(value, indent=1) + "\n", encoding="utf-8")
    print(f"{len(value['commits'])} commits", flush=True)
    return 0
