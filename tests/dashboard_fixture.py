"""Synthetic data for the dashboard's tests: settings with a Git history, gate runs in an evidence store (.eval logs
written with Inspect's own writer, evidence JSON as the gate writes it), and usage records behind the real cost sink
adapters with pretend back ends (PostgreSQL: a pretend connection; BigQuery: a pretend REST API). Synthetic data only.
"""
import datetime
import json
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from onedoorai.adapters import _google  # noqa: E402
from onedoorai.adapters.cost_sink.bigquery import BigQuery  # noqa: E402
from onedoorai.adapters.cost_sink.postgres import Postgres  # noqa: E402
from onedoorai.adapters.evidence_store.files import Files  # noqa: E402
from onedoorai.adapters.evidence_store.gcs import CloudStorage  # noqa: E402
from onedoorai.inspect.ids import correlation_id  # noqa: E402

UTC = datetime.timezone.utc
T0 = datetime.datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
SECRET_WORDS = "<script>alert('x')</script> sort code 00-00-00"  # a sample input: shown escaped, on the sample page only


# ---- settings, with a Git history ----------------------------------------------------------------------------------------
def git(folder, *args):
    env = {"GIT_AUTHOR_NAME": "Example Approver", "GIT_AUTHOR_EMAIL": "approver@example.com",
           "GIT_COMMITTER_NAME": "Example Approver", "GIT_COMMITTER_EMAIL": "approver@example.com",
           "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(folder), "PATH": __import__("os").environ.get("PATH", "")}
    subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "commit.gpgsign=false", *args], cwd=folder, env=env,
                   check=True, capture_output=True)


def settings(root, with_git=True):
    """root/repo/settings: core/settings/testdata/evals, reached in two pull requests (candidate, then approved)."""
    repo = Path(root) / "repo"
    folder = repo / "settings"
    shutil.copytree(ROOT / "core" / "settings" / "testdata" / "evals", folder)
    if not with_git:
        return folder
    final = (folder / "catalogue.yaml").read_text(encoding="utf-8")
    summary = folder / "evidence" / "gemini-3.5-flash" / "20261201T100000Z.json"
    kept = summary.read_bytes()
    summary.unlink()
    (folder / "catalogue.yaml").write_text(final.replace("    status: approved      ", "    status: candidate     "),
                                          encoding="utf-8")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Add gemini-3.5-flash as a candidate (#11)")
    summary.write_bytes(kept)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Evidence for gemini-3.5-flash (#12)")
    (folder / "catalogue.yaml").write_text(final, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Merge pull request #13 from example-org/approve-flash")
    return folder


# ---- .eval logs --------------------------------------------------------------------------------------------------------
def eval_log(eval_id, task, model, scores, samples=3, started=T0, seconds=90.0, cost=0.002):
    """An .eval log's bytes, written with Inspect's own writer. scores: {scorer: {metric: value}}."""
    import tempfile

    from inspect_ai.log import (EvalConfig, EvalDataset, EvalLog, EvalMetric, EvalPlan, EvalResults, EvalSample, EvalScore,
                                EvalSpec, EvalStats, write_eval_log)
    from inspect_ai.model import ChatMessageAssistant, ChatMessageUser, ModelOutput, ModelUsage
    from inspect_ai.scorer import Score

    spec = EvalSpec(eval_id=eval_id, run_id="r" + eval_id[:10], created=started.isoformat(), task=task, task_id="t" + eval_id[:6],
                    task_version=0, dataset=EvalDataset(name=task, samples=samples), model=model, config=EvalConfig())
    first = next(iter(scores))
    rows = [EvalSample(id=i + 1, epoch=1, uuid=f"{eval_id[:8]}u{i + 1}", input=SECRET_WORDS if i == 0 else f"question {i + 1}",
                       target="9am", messages=[ChatMessageUser(content="q"), ChatMessageAssistant(content="9am")],
                       output=ModelOutput.from_content("m", "9am"), scores={first: Score(value="C", explanation="matched")})
            for i in range(samples)]
    log = EvalLog(eval=spec, plan=EvalPlan(), status="success",
                  results=EvalResults(total_samples=samples, completed_samples=samples,
                                      scores=[EvalScore(name=n, scorer=n, metrics={k: EvalMetric(name=k, value=v) for k, v in m.items()})
                                              for n, m in scores.items()]),
                  stats=EvalStats(started_at=started.isoformat(), completed_at=(started + datetime.timedelta(seconds=seconds)).isoformat(),
                                  model_usage={model: ModelUsage(input_tokens=100, output_tokens=20, total_tokens=120, total_cost=cost)}),
                  samples=rows)
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "x.eval"
        write_eval_log(log, str(path))
        return path.read_bytes()


def eid(n):
    return f"E{n:07d}" + "abcdefghijklmn"  # 22 characters, as Inspect's


def runs(store, count=6, template_logs=None):
    """count gate runs put in the store; returns [(alias, run_id, eval_id, samples uuids)]. With template_logs, the same
    .eval bytes are reused (the scale test: headers are read only for the page shown)."""
    kinds = [("gemini-3.5-flash", "gemini-3.5-flash", "suites/faq.py", {"includes": {"accuracy": 0.95}}, "passed", None),
             ("support/chat", "support-chat", "suites/support_faq.py", {"includes": {"accuracy": 0.7}}, "failed", None),
             ("gemini-3.8-flash", "gemini-3.8-flash", "suites/faq.py", {"includes": {"accuracy": 0.9}}, "error", None),
             ("gemini-3.5-flash", "gemini-3.5-flash", "onedoorai/scorecard",
              {"outcome": {"attacks_stopped": 1.0, "false_refusals": 0.0, "caught_by_gateway": 0.75, "refused_by_model": 0.25}},
              "passed", ["onedoorai/scorecard"])]
    out = []
    for n in range(count):
        subject, alias, task, scores, status, only = kinds[n % len(kinds)]
        when = T0 + datetime.timedelta(hours=n)
        run_id = when.strftime("%Y%m%dT%H%M%SZ") + "-fixture00000"
        e = eid(n)
        if template_logs is not None:
            data = template_logs[n % len(kinds)]
        else:
            if only and n >= len(kinds):  # a later scorecard run: a lower score, for the trend
                scores = {"outcome": {"attacks_stopped": 0.75, "false_refusals": 0.25, "caught_by_gateway": 0.5, "refused_by_model": 0.25}}
            data = eval_log(e, task, "litellm-proxy/evals-fast", scores, started=when)
        name = f"{when.strftime('%Y-%m-%dT%H-%M-%S')}_{task.replace('/', '-').replace('.py', '')}_{e}.eval"
        first = next(iter(scores))
        checks = [{"scorer": k, "min": 0.8, "value": v, "pass": v >= 0.8} for k, v in
                  [(first, next(iter(scores[first].values())))]]
        doc = {"format": 1, "uri": store.uri(alias, run_id, "evidence.json"), "subject": subject, "alias": "evals-fast",
               "model": subject.split("/")[0] if "/" not in subject else "gemini-3.5-flash", "provider_model": "vertex/gemini-3.5-flash",
               "door": "https://llm.internal.example.com/v1", "settings_digest": "sha256:x", "suite_digest": "sha256:y",
               "commit": None, "gateway_version": "1.1.4", "litellm_version": "1.110.3", "inspect_version": "0.3.292",
               "guardrail": {"adapter": "model-armor", "rule_set": "strict"}, "judge": {"alias": "evals-judge", "model": "gemini-3.1-flash-lite"},
               "keys": {"model": "evals_retest", "judge": "evals_judge"}, "evaluation_type": "qualification", "trigger": "new_model",
               "run_id": run_id, "previous_summary": None, "when": when.isoformat(), "status": status,
               "failure_category": "quality_threshold" if status == "failed" else None,
               "why": "the door's guardrail was unavailable" if status == "error" else None, "tasks": only,
               "cost_usd": {"candidate": 0.0172, "judge": None if status == "error" else 0.0347}, "tokens": {},
               "runs": [{"suite": "platform-baseline", "task": task, "eval_id": e, "log": store.uri(alias, run_id, name),
                         "log_sha256": "0" * 64, "status": "success", "samples": 3, "checks": checks}]}
        store.put(alias, run_id, {name: data, "evidence.json": json.dumps(doc).encode()})
        out.append((alias, run_id, e, [f"{e[:8]}u{i + 1}" for i in range(3)]))
    return out


def usage_rows(made, extra=0):
    """Usage records for the runs' samples (two calls each: candidate and judge), refusals for two teams, and `extra`
    other rows (the scale test). [(record, time)]."""
    rows = []
    for i, (alias, run_id, e, uuids) in enumerate(made):
        for u in uuids:
            for role, cost in (("evals_retest", 0.0011), ("evals_judge", 0.0007)):
                rows.append(({"schema": 2, "task": correlation_id(e, u), "team": "evals", "key": role, "name": "fast",
                              "model": "vertex_ai/gemini-3.5-flash", "ok": True, "cost_usd": cost, "input_tokens": 50,
                              "output_tokens": 9, "seconds": 0.4, "filters": None}, T0 + datetime.timedelta(hours=i, minutes=1)))
    rows.append(({"task": None, "team": "support", "key": "support-1", "ok": False, "error_code": "400", "filters": ["sdp"],
                  "cost_usd": 0.0}, T0))
    rows.append(({"task": None, "team": "support", "key": "support-1", "ok": False, "error_code": "503", "filters": None,
                  "cost_usd": 0.0}, T0))
    for n in range(extra):
        rows.append(({"task": f"x{n % 997:021d}.s{n}", "team": ("orders", "support", "evals")[n % 3], "key": "k", "ok": True,
                      "cost_usd": 0.0001, "input_tokens": 10, "output_tokens": 2}, T0 + datetime.timedelta(seconds=n)))
    return rows


# ---- pretend back ends behind the real adapters ----------------------------------------------------------------------------
def _match(record, at, team, prefix, since):
    return ((team is None or record.get("team") == team)
            and (prefix is None or str(record.get("task") or "").startswith(prefix))
            and (since is None or at >= datetime.datetime.fromisoformat(since.replace("Z", "+00:00"))))


class PretendPgConnection:
    """What the postgres adapter sends, answered from rows in memory (the WHERE clauses the adapter writes, in order)."""

    def __init__(self, rows):
        self.rows, self.statements = rows, []

    def cursor(self):
        conn = self

        class Cursor:
            def execute(self, sql, params=()):
                conn.statements.append(sql)
                if sql.startswith("INSERT"):
                    raise AssertionError("the dashboard never writes")
                params = list(params)
                team = params.pop(0) if "team = %s" in sql else None
                like = params.pop(0) if "task LIKE" in sql else None
                since = params.pop(0) if "at >= " in sql else None
                prefix = like[:-1].replace("\\_", "_").replace("\\%", "%").replace("\\\\", "\\") if like else None
                self.found = [(dict(r), at) for r, at in conn.rows if _match(r, at, team, prefix, since)]

            def fetchall(self):
                return self.found

        return Cursor()

    def close(self):
        pass


def postgres(rows, limit=200000):
    return Postgres(dsn="postgresql://pretend", connect=lambda dsn, t: PretendPgConnection(rows), limit=limit)


def bigquery(rows, limit=200000):
    seen = []

    def http(method, url, body=None, headers=None, **kw):
        seen.append(body)
        p = {q["name"]: q["parameterValue"]["value"] for q in body["queryParameters"]}
        found = [r for r in rows if _match(r[0], r[1], p["team"], p["task_prefix"], p["since"])]
        return 200, json.dumps({"jobComplete": True, "rows": [{"f": [{"v": json.dumps(r)}, {"v": at.isoformat()}]}
                                                               for r, at in found]}).encode()

    sink = BigQuery("your-project-id.llmgw_usage", http=http, token=lambda: "pretend-token", limit=limit, max_bytes=10 ** 10)
    sink.seen = seen
    return sink


class PretendStorage:
    """Cloud Storage's JSON API, as far as the gcs evidence store uses it."""

    def __init__(self):
        self.objects = {}

    def __call__(self, method, url, body=None, headers=None, **kw):
        from urllib.parse import parse_qs, unquote, urlparse

        u = urlparse(url)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        if method == "POST" and u.path.startswith("/upload/storage/v1/b/"):
            if q["name"] in self.objects:
                raise _google.HttpError(412)
            self.objects[q["name"]] = body
            return 200, b"{}"
        if method == "GET" and q.get("alt") == "media":
            name = unquote(u.path.split("/o/", 1)[1])
            if name not in self.objects:
                raise _google.HttpError(404)
            return 200, self.objects[name]
        if method == "GET" and u.path.endswith("/o"):
            return 200, json.dumps({"items": [{"name": n} for n in sorted(self.objects) if n.startswith(q.get("prefix", ""))]}).encode()
        raise _google.HttpError(400)


def files_store(root):
    return Files(root=Path(root) / "evidence")


def gcs_store():
    return CloudStorage("your-evidence-bucket", http=PretendStorage(), token=lambda: "pretend-token")
