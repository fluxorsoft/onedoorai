"""The bot pull request: the gate's evidence summaries, committed to the settings through a reviewed PR, never by hand.

The gate runs inside the network (the runner job) and writes each summary to the evidence store, next to its evidence:
gs://<bucket>/evidence/<subject>/<run id>/summary/<path in the settings>. The workflow (GitHub Actions, with its own
token, which the runner never sees) copies the run's summary/ folders down and runs

  onedoorai gate pr --from <folder> --settings settings --run-id <run id>

which adds each summary at settings/<path> (append-only: a file already there is never written over), commits them on a
new branch evals/<run id> as the workflow's bot, pushes it, and opens a pull request with the GitHub CLI (gh, GH_TOKEN =
the workflow token). Every outcome is committed, passed or not. A summary approves nothing by itself: a candidate needs a
second PR that sets status: approved, and the plan checks the summary.
"""
import json
import re
import subprocess
from pathlib import Path

from .. import evidence

BOT = ("github-actions[bot]", "41898282+github-actions[bot]@users.noreply.github.com")
_PATH = re.compile(r"^evidence/(teams/[^/]+/[^/]+|[^/]+)/\d{8}T\d{6}Z\.json$")


def collect(source):
    """{path in the settings: summary} from a folder of summary/ trees (one per subject), checked as summaries."""
    found = {}
    for f in sorted(Path(source).rglob("*.json")):
        parts = f.relative_to(source).parts
        if "summary" not in parts:
            continue
        rel = Path(*parts[parts.index("summary") + 1:]).as_posix()
        if not _PATH.match(rel) or ".." in rel.split("/"):
            raise ValueError(f"{f}: a summary goes under evidence/ in the settings as <subject>/<UTC timestamp>.json, not '{rel}'")
        value = json.loads(f.read_text(encoding="utf-8"))
        if not evidence.is_summary(value):
            raise ValueError(f"{f} is not an evidence summary (format 1)")
        found[rel] = value
    return found


def body(summaries, run_id):
    lines = [f"The eval gate's evidence summaries for run `{run_id}`, every outcome. Written by the gate, copied from its "
             "evidence; review, then merge. Only `passed` supports approval; a candidate is approved by a later PR that "
             "sets `status: approved`.", "",
             "| Subject | Model | Status | Type | Trigger | Suite digest | Evidence |", "|---|---|---|---|---|---|---|"]
    for rel, s in sorted(summaries.items()):
        status = s["status"] + (f" ({s['failure_category']})" if s.get("failure_category") else "")
        lines.append(f"| {s['subject']} | {s['model']} | **{status}** | {s['evaluation_type']} | {s['trigger']} | "
                     f"`{s['suite_digest'][:19]}...` | {s['evidence']} |")
        if s.get("why"):
            lines.append(f"| | | {s['why'][:200]} | | | | |")
    return "\n".join(lines) + "\n"


def open_pr(source, *, settings="settings", run_id, base="main", repo=".", run=None, dry_run=False):
    """Commits the summaries on evals/<run id> and opens a PR. run: runs a command (list) in repo; a test passes a fake.
    Returns the commands run."""
    summaries = collect(source)
    if not summaries:
        raise ValueError(f"no evidence summaries under {source}")
    for rel in summaries:
        if (Path(repo) / settings / rel).exists():
            raise ValueError(f"settings/{rel} is already there: summaries are only ever added")
    done = []

    def sh(cmd):
        done.append(cmd)
        if dry_run:
            return ""
        if run is not None:
            return run(cmd)
        return subprocess.run(cmd, cwd=repo, check=True, capture_output=True, text=True).stdout

    branch = f"evals/{run_id}"
    sh(["git", "checkout", "-b", branch])
    for rel, value in summaries.items():
        target = Path(repo) / settings / rel
        done.append(["write", (Path(settings) / rel).as_posix()])
        if not dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
        sh(["git", "add", (Path(settings) / rel).as_posix()])
    statuses = sorted({s["status"] for s in summaries.values()})
    title = f"Eval gate evidence: {', '.join(sorted(s['subject'] for s in summaries.values()))} ({'/'.join(statuses)})"
    sh(["git", "-c", f"user.name={BOT[0]}", "-c", f"user.email={BOT[1]}", "commit", "-m", title, "-m", f"Run {run_id}."])
    sh(["git", "push", "origin", branch])
    sh(["gh", "pr", "create", "--base", base, "--head", branch, "--title", title, "--body", body(summaries, run_id)])
    return done
