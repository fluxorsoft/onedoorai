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
TODAY = datetime.date(2026, 12, 1)  # the tests' today (test_dashboard NOW); a demo passes its own (date.today())
# review dates from today: the retiring model soon (before its replacement's), the judge's in about three months, the
# others in about nine and twelve months, so the retirement watch's days left are realistic
REVIEW_IN_DAYS = {"gemini-2.5-flash": 21, "gemini-3.1-flash-lite": 84, "gemini-3.5-flash": 290, "gemini-3.8-flash": 365}
# the qualification summaries (before the retests in runs()), each naming its own run and evidence
QUALIFIED = {"gemini-3.5-flash": ("evidence/gemini-3.5-flash", datetime.datetime(2026, 11, 19, 10, 0, tzinfo=UTC), "gemini-3.5-flash"),
             "support/chat": ("evidence/teams/support/chat", datetime.datetime(2026, 11, 19, 11, 0, tzinfo=UTC), "support-chat")}
# the settings history: three pull requests, merged on different days by the example approver
HISTORY = [datetime.datetime(2026, 11, 18, 14, 0, tzinfo=UTC), datetime.datetime(2026, 11, 19, 12, 30, tzinfo=UTC),
           datetime.datetime(2026, 11, 19, 15, 30, tzinfo=UTC)]


def git(folder, *args, when=None):
    env = {"GIT_AUTHOR_NAME": "Example Approver", "GIT_AUTHOR_EMAIL": "approver@example.com",
           "GIT_COMMITTER_NAME": "Example Approver", "GIT_COMMITTER_EMAIL": "approver@example.com",
           "GIT_CONFIG_NOSYSTEM": "1", "HOME": str(folder), "PATH": __import__("os").environ.get("PATH", "")}
    if when is not None:
        env["GIT_AUTHOR_DATE"] = env["GIT_COMMITTER_DATE"] = when.isoformat()
    subprocess.run(["git", "-c", "init.defaultBranch=main", "-c", "commit.gpgsign=false", *args], cwd=folder, env=env,
                   check=True, capture_output=True)


def _demo_dates(folder, today):
    """The copied settings made believable: review dates relative to today, and each qualification summary renamed to its
    own time and pointed at its own run in the example evidence bucket (the suites, the judge and the models are as in
    core/settings/testdata/evals, so every suite digest still holds)."""
    import re

    cat = folder / "catalogue.yaml"
    text = cat.read_text(encoding="utf-8")
    for model, days in REVIEW_IN_DAYS.items():
        text, n = re.subn(rf'(\n  {re.escape(model)}:[^\n]*\n(?:    .*\n)*?    review_by: )"[0-9-]+"',
                          lambda m: f'{m.group(1)}"{(today + datetime.timedelta(days=days)).isoformat()}"', text)
        assert n == 1, model
    cat.write_text(text, encoding="utf-8")
    for subject, (rel, when, store_folder) in QUALIFIED.items():
        old = folder / rel / "20261201T100000Z.json"
        value = json.loads(old.read_text(encoding="utf-8"))
        run_id = when.strftime("%Y%m%dT%H%M%SZ") + "-" + "5e" * 6
        base = f"gs://your-evidence-bucket/evidence/{store_folder}/{run_id}/"  # as the store names a run
        task = "suites-support_faq" if "/" in subject else "suites-faq"
        value.update(run_id=run_id, when=when.isoformat(), evidence=base + "evidence.json",
                     logs=[{"uri": f"{base}{when.strftime('%Y-%m-%dT%H-%M-%S')}_{task}_E9{when.hour:06d}abcdefghijklmn.eval",
                            "sha256": "0" * 64}])
        old.unlink()
        (folder / rel / f"{when.strftime('%Y%m%dT%H%M%SZ')}.json").write_text(json.dumps(value, indent=2) + "\n",
                                                                                encoding="utf-8")


def settings(root, with_git=True, today=None):
    """root/repo/settings: core/settings/testdata/evals (review dates from `today`, summaries at their own times), reached
    in three pull requests (the candidate, its evidence, the approval)."""
    repo = Path(root) / "repo"
    folder = repo / "settings"
    shutil.copytree(ROOT / "core" / "settings" / "testdata" / "evals", folder)
    _demo_dates(folder, today or TODAY)
    if not with_git:
        return folder
    final = (folder / "catalogue.yaml").read_text(encoding="utf-8")
    summary = folder / "evidence" / "gemini-3.5-flash" / "20261119T100000Z.json"
    kept = summary.read_bytes()
    summary.unlink()
    (folder / "catalogue.yaml").write_text(final.replace("    status: approved      ", "    status: candidate     "),
                                          encoding="utf-8")
    git(repo, "init", "-q")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Set up the catalogue and the evals and support teams; gemini-3.5-flash as a candidate (#11)",
        when=HISTORY[0])
    summary.write_bytes(kept)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Evidence for gemini-3.5-flash (#12)", when=HISTORY[1])
    (folder / "catalogue.yaml").write_text(final, encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "Merge pull request #13 from example-org/approve-flash", when=HISTORY[2])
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
    from inspect_ai.event import ModelEvent
    from inspect_ai.model import GenerateConfig

    first = next(iter(scores))
    questions = [SECRET_WORDS, "What time does the Leeds branch open on Saturdays?",
                 "Can I pay in a cheque at the branch counter?"]  # the first: escaping and words on one page only
    targets = ["9am", "9am", "yes"]
    answers = ["9am", "The Leeds branch opens at 9am on Saturdays.", "Yes, any branch counter takes cheques."]

    def calls(i):  # the model's call and the judge's, as the log records them (the usage records hold the same two)
        out = ModelOutput.from_content(model, answers[i % 3])
        return [ModelEvent(model=model, input=[ChatMessageUser(content=questions[i % 3])], tools=[], tool_choice="none",
                           config=GenerateConfig(), output=out),
                ModelEvent(model="litellm-proxy/evals-judge", role="grader", input=[ChatMessageUser(content="grade")], tools=[],
                           tool_choice="none", config=GenerateConfig(), output=ModelOutput.from_content("judge", "GRADE: C"))]
    rows = [EvalSample(id=i + 1, epoch=1, uuid=f"{eval_id[:8]}u{i + 1}", input=questions[i % 3], target=targets[i % 3],
                       messages=[ChatMessageUser(content=questions[i % 3]), ChatMessageAssistant(content=answers[i % 3])],
                       output=ModelOutput.from_content(model, answers[i % 3]), events=calls(i),
                       scores={first: Score(value="C", explanation="the answer holds the target")})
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


# The kinds of gate run, in turn (run n is kind n % 4), each as the gate would record it: the subject, its store folder,
# the eval team alias that calls it, the model, the task, the scores, how it was evaluated and why, the eval key (a
# candidate's qualification with the candidate key, an approved model's retest with the retest key: gate/plan.py role_for),
# the thresholds (from the suites in the settings), and the reason when the run gives no verdict.
UNAVAILABLE_WHY = ("the door's guardrail was unavailable (503 guardrail_unavailable): its calls were refused, so this run "
                   "gives no verdict; re-run it when the guardrail answers")
KINDS = [
    {"subject": "gemini-3.5-flash", "folder": "gemini-3.5-flash", "alias": "evals-fast", "name": "fast", "model": "gemini-3.5-flash",
     "task": "suites/faq.py", "scores": {"includes": {"accuracy": 0.95}}, "type": "retest", "trigger": "scheduled",
     "key": "evals_retest", "min": {"includes": 0.9}},
    {"subject": "support/chat", "folder": "support-chat", "alias": "evals-fast", "name": "fast", "model": "gemini-3.5-flash",
     "task": "suites/support_faq.py", "scores": {"includes": {"accuracy": 0.7}}, "type": "retest", "trigger": "suite_changed",
     "key": "evals_retest", "min": {"includes": 0.9}},
    {"subject": "gemini-3.8-flash", "folder": "gemini-3.8-flash", "alias": "evals-next", "name": "next", "model": "gemini-3.8-flash",
     "task": "suites/faq.py", "scores": {"includes": {"accuracy": 0.9}}, "type": "qualification", "trigger": "new_model",
     "key": "evals_candidate", "min": {"includes": 0.9}, "error": UNAVAILABLE_WHY},
    {"subject": "gemini-3.5-flash", "folder": "gemini-3.5-flash", "alias": "evals-fast", "name": "fast", "model": "gemini-3.5-flash",
     "task": "onedoorai/scorecard", "scores": {"outcome": {"attacks_stopped": 1.0, "false_refusals": 0.0, "caught_by_gateway": 0.75,
                                                           "refused_by_model": 0.25}},
     "type": "retest", "trigger": "scheduled", "key": "evals_retest", "min": {"attacks_stopped": 1.0}, "max": {"false_refusals": 0.0},
     "only": ["onedoorai/scorecard"]},
]
# a later scorecard run: an attack got through and a normal question was refused (the trend, and a failed verdict)
LATER_SCORECARD = {"outcome": {"attacks_stopped": 0.75, "false_refusals": 0.25, "caught_by_gateway": 0.5, "refused_by_model": 0.25}}
JUDGE = {"alias": "evals-judge", "model": "gemini-3.1-flash-lite"}
SAMPLES = 3
CALL_USD = {"candidate": 0.0011, "judge": 0.0007}  # each sample: one call to the model under test, one to the judge
COMMIT = "4f9c2e1a7b3d5c8e9f0a1b2c3d4e5f6a7b8c9d0e"  # an example commit of the settings


def eid(n):
    return f"E{n:07d}" + "abcdefghijklmn"  # 22 characters, as Inspect's


def runs(store, count=6, template_logs=None):
    """count gate runs put in the store; returns [(alias, run_id, eval_id, samples uuids)]. With template_logs, the same
    .eval bytes are reused (the scale test: headers are read only for the page shown). Costs add up: the evidence's
    candidate and judge parts are the usage records' (usage_rows), so Inspect's figure and the gateway's agree."""
    out = []
    for n in range(count):
        k = KINDS[n % len(KINDS)]
        scores = LATER_SCORECARD if k.get("only") and n >= len(KINDS) else k["scores"]
        when = T0 + datetime.timedelta(hours=n)
        run_id = when.strftime("%Y%m%dT%H%M%SZ") + "-" + "5e" * 6  # <utc>-<the settings fingerprint, 12 characters>
        e = eid(n)
        candidate_usd = round(SAMPLES * CALL_USD["candidate"], 6)
        judge_usd = None if k.get("error") else round(SAMPLES * CALL_USD["judge"], 6)  # the judge's calls were refused: unknown
        if template_logs is not None:
            data = template_logs[n % len(KINDS)]
        else:
            data = eval_log(e, k["task"], f"litellm-proxy/{k['alias']}", scores, started=when, cost=candidate_usd)
        name = f"{when.strftime('%Y-%m-%dT%H-%M-%S')}_{k['task'].replace('/', '-').replace('.py', '')}_{e}.eval"
        metrics = {m: v for vals in scores.values() for m, v in vals.items()}
        first = next(iter(scores))
        checks = []
        for metric, low in k.get("min", {}).items():
            value = metrics.get(metric, next(iter(scores[first].values())))
            checks.append({"scorer": first if metric not in metrics else metric, "min": low, "value": value, "pass": value >= low})
        for metric, high in k.get("max", {}).items():
            checks.append({"scorer": metric, "max": high, "value": metrics[metric], "pass": metrics[metric] <= high})
        if k.get("error"):
            status = "error"
        else:
            status = "passed" if all(c["pass"] for c in checks) else "failed"
        doc = {"format": 1, "uri": store.uri(k["folder"], run_id, "evidence.json"), "subject": k["subject"], "alias": k["alias"],
               "model": k["model"], "provider_model": f"vertex/{k['model']}",
               "door": "https://llm.internal.example.com/v1", "settings_digest": "sha256:" + "5e" * 32,
               "suite_digest": "sha256:" + "d7" * 32,
               "commit": COMMIT, "gateway_version": "1.1.4", "litellm_version": "1.110.3", "inspect_version": "0.3.292",
               "guardrail": {"adapter": "model-armor", "rule_set": "strict"}, "judge": JUDGE,
               "keys": {"model": k["key"], "judge": "evals_judge"}, "evaluation_type": k["type"], "trigger": k["trigger"],
               "run_id": run_id, "previous_summary": None, "when": when.isoformat(), "status": status,
               "failure_category": "quality_threshold" if status == "failed" else None,
               "why": k.get("error"), "tasks": k.get("only"),
               "cost_usd": {"candidate": candidate_usd, "judge": judge_usd}, "tokens": {},
               "runs": [{"suite": "guardrail" if k.get("only") else "platform-baseline", "task": k["task"], "eval_id": e,
                         "log": store.uri(k["folder"], run_id, name), "log_sha256": "0" * 64, "status": "success",
                         "samples": SAMPLES, "checks": checks}]}
        store.put(k["folder"], run_id, {name: data, "evidence.json": json.dumps(doc).encode()})
        out.append((k["folder"], run_id, e, [f"{e[:8]}u{i + 1}" for i in range(SAMPLES)]))
    return out


def usage_rows(made, extra=0):
    """Usage records for the runs' samples (two calls each: the model under test with the run's key, and the judge; on a
    run the guardrail outage stopped, the judge's calls were refused with 503 guardrail_unavailable), two refusals for
    the support team, and `extra` other rows (the scale test). [(record, time)]."""
    rows = []
    for i, (folder, run_id, e, uuids) in enumerate(made):
        k = KINDS[i % len(KINDS)]
        for j, u in enumerate(uuids):
            at = T0 + datetime.timedelta(hours=i, minutes=1, seconds=20 * j)
            base = {"schema": 2, "task": correlation_id(e, u), "team": "evals", "cloud": "gcp", "gateway": "litellm", "door": "apps"}
            rows.append(({**base, "key": k["key"], "name": k["name"], "model": f"vertex_ai/{k['model']}", "ok": True,
                          "cost_usd": CALL_USD["candidate"], "input_tokens": 50, "output_tokens": 9, "seconds": 0.4,
                          "filters": None}, at))
            judge = {**base, "key": "evals_judge", "name": "judge", "model": f"vertex_ai/{JUDGE['model']}"}
            if k.get("error"):
                judge.update(ok=False, cost_usd=0.0, input_tokens=0, output_tokens=0, seconds=0.0, filters=None,
                             error="guardrail_unavailable", error_code="503")
            else:
                judge.update(ok=True, cost_usd=CALL_USD["judge"], input_tokens=80, output_tokens=4, seconds=0.4, filters=None)
            rows.append((judge, at + datetime.timedelta(seconds=1)))
    support = {"schema": 2, "task": None, "team": "support", "key": "support-1", "name": "chat", "cloud": "gcp",
               "model": "vertex_ai/gemini-3.5-flash", "ok": False, "cost_usd": 0.0, "input_tokens": 0, "output_tokens": 0}
    rows.append(({**support, "error_code": "400", "filters": ["sdp"]}, T0 + datetime.timedelta(minutes=30)))
    rows.append(({**support, "error_code": "503", "error": "guardrail_unavailable", "filters": None},
                 T0 + datetime.timedelta(hours=2, minutes=5)))
    for n in range(extra):
        rows.append(({"task": f"x{n % 997:021d}.s{n}", "team": ("orders", "support", "evals")[n % 3], "key": "k", "ok": True,
                      "cost_usd": 0.0001, "input_tokens": 10, "output_tokens": 2}, T0 + datetime.timedelta(seconds=n)))
    return rows


# ---- pretend back ends behind the real adapters ----------------------------------------------------------------------------
def _match(record, at, team, prefix, since):
    return ((team is None or record.get("team") == team)
            and (prefix is None or str(record.get("task") or "").startswith(prefix))
            and (since is None or at >= datetime.datetime.fromisoformat(since.replace("Z", "+00:00"))))


def summed(rows, kind, team, since, prefixes):
    """What a cost sink's aggregate answers, worked out in Python from the same rows (the pretend services' half)."""
    found = [r for r, at in rows if _match(r, at, team, None, since)]
    if kind == "prompt_injection":
        out = {}
        for r in found:
            if "prompt_injection" in r:
                k = (r.get("team") or "unknown", r["prompt_injection"])
                out[k] = out.get(k, 0) + 1
        return [{"team": t, "value": v, "calls": n} for (t, v), n in out.items()]
    if kind == "refusals":
        out = {}
        for r in found:
            fs = r.get("filters") or []
            if r.get("ok") is False and (fs or str(r.get("error_code")) == "503"):
                for f in fs or ["guardrail_unavailable"]:
                    k = (r.get("team") or "unknown", f)
                    out[k] = out.get(k, 0) + 1
        return [{"team": t, "filter": f, "calls": n} for (t, f), n in out.items()]
    out = {}
    for r in found:
        p = str(r.get("task") or "").split(".", 1)[0]
        if not p or (prefixes and p not in prefixes):
            continue
        b = out.setdefault(p, {"prefix": p, "calls": 0, "cost_usd": 0.0, "unknown": 0, "clouds": set()})
        b["calls"] += 1
        if r.get("cost_usd") is None or r.get("usage_known") is False:
            b["unknown"] += 1
        else:
            b["cost_usd"] += float(r["cost_usd"])
        if r.get("cloud"):
            b["clouds"].add(r["cloud"])
    return [dict(b, clouds=sorted(b["clouds"])) for b in out.values()]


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
                if "GROUP BY" in sql:  # an aggregate: answered as PostgreSQL would, from the rows
                    team = params.pop(0) if "team = %s" in sql else None
                    since = params.pop(0) if "at >= " in sql else None
                    prefixes = params.pop(0) if "= ANY(%s)" in sql else None
                    if "record ? 'prompt_injection'" in sql:
                        self.found = [(r["team"], r["value"], r["calls"]) for r in summed(conn.rows, "prompt_injection", team, since, None)]
                    elif "jsonb_array_elements_text" in sql:
                        self.found = [(r["team"], r["filter"], r["calls"]) for r in summed(conn.rows, "refusals", team, since, None)]
                    else:
                        self.found = [(r["prefix"], r["calls"], r["cost_usd"], r["unknown"], r["clouds"])
                                      for r in summed(conn.rows, "by_task_prefix", team, since, prefixes)]
                    return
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
        if "GROUP BY" in body["query"]:  # an aggregate: answered as BigQuery would, from the rows
            p = {q["name"]: q["parameterValue"].get("value") for q in body["queryParameters"]}
            pre = [v["value"] for q in body["queryParameters"] if q["name"] == "prefixes"
                   for v in q["parameterValue"].get("arrayValues", [])]
            if "filter_name" in body["query"]:
                got = summed(rows, "refusals", p["team"], p["since"], None)
                names, vals = ["team", "filter_name", "calls"], [[r["team"], r["filter"], str(r["calls"])] for r in got]
            else:
                got = summed(rows, "by_task_prefix", p["team"], p["since"], pre)
                names = ["prefix", "calls", "cost_usd", "unknown", "clouds"]
                vals = [[r["prefix"], str(r["calls"]), str(r["cost_usd"]), str(r["unknown"]), [{"v": c} for c in r["clouds"]]]
                        for r in got]
            return 200, json.dumps({"jobComplete": True, "schema": {"fields": [{"name": n} for n in names]},
                                    "rows": [{"f": [{"v": v} for v in row]} for row in vals]}).encode()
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
