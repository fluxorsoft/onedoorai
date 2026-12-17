"""The dashboard (onedoorai[dashboard]): every page and API answer against synthetic data, with both adapter pairs
(files + postgres, gcs + bigquery, each a real adapter over a pretend back end); proof that it is read-only; the sign-in
modes; escaping; and a scale smoke test. Needs inspect_ai, fastapi, jinja2 and httpx (CI: the wheel with [dashboard])."""
import datetime
import json
import os
import shutil
import statistics
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import fastapi  # noqa: F401
    import inspect_ai  # noqa: F401
    import jinja2  # noqa: F401
    from fastapi.testclient import TestClient
except ImportError:  # the plain unit step: these run in the dashboard step
    TestClient = None

if TestClient is not None:
    import dashboard_fixture as fx
    from onedoorai.core.adapters import Principal, Unauthenticated
    from onedoorai.dashboard import auth as auth_mod
    from onedoorai.dashboard.app import create_app
    from onedoorai.dashboard.data import Data, ReadOnlySink, ReadOnlyStore

NOW = lambda: datetime.datetime(2026, 12, 1, 12, 0, tzinfo=datetime.timezone.utc)  # noqa: E731
GOOD = "eyJhbGciOiJFUzI1NiJ9.e30.c2ln"  # a token whose header says ES256, as IAP's do (the pretend adapter checks it)
PAGES = ["/", "/runs", "/approvals", "/guardrails", "/quality", "/retirements", "/adapters", "/models/gemini-3.5-flash",
         "/models/support-chat", "/models/evals-fast"]


def _client(app, host="127.0.0.1"):
    return TestClient(app, client=(host, 50000))


@unittest.skipIf(TestClient is None, "the dashboard's libraries are not installed")
class PairBase:
    """The same tests for each store and sink pair."""

    @classmethod
    def setUpClass(cls):
        cls.dir = Path(tempfile.mkdtemp())
        cls.settings = fx.settings(cls.dir)
        cls.store = cls.make_store()
        cls.made = fx.runs(cls.store, count=8)
        cls.rows = fx.usage_rows(cls.made)
        cls.sink = cls.make_sink(cls.rows)
        cls.data = Data(cls.settings, store=cls.store, sink=cls.sink, adapters_dir=fx.ROOT / "adapters", now=NOW,
                        cache_dir=cls.dir / "cache")
        cls.app = create_app(cls.data, auth_mod.make("none", host="127.0.0.1"), gbp_per_usd=0.79)
        cls.client = _client(cls.app)

    @classmethod
    def tearDownClass(cls):
        for p in cls.dir.rglob("*"):
            try:
                p.chmod(0o755 if p.is_dir() else 0o644)
            except OSError:
                pass
        shutil.rmtree(cls.dir, ignore_errors=True)

    def get(self, path, **kw):
        r = self.client.get(path, **kw)
        self.assertEqual(r.status_code, 200, f"{path}: {r.status_code} {r.text[:300]}")
        return r

    def test_the_api_answers_nan_and_infinity_as_null(self):
        # a gate run over one sample has a NaN stderr: JSON has no NaN, and /api/runs was a 500 (live test 3 on AWS)
        from unittest import mock
        odd = {"runs": [{"score": float("nan"), "stderr": float("inf"), "ok": 0.5, "nested": [float("-inf")]}]}
        with mock.patch.object(self.data, "runs", return_value=odd):
            r = self.get("/api/runs")
        self.assertEqual(r.json(), {"runs": [{"score": None, "stderr": None, "ok": 0.5, "nested": [None]}]})

    def test_every_page_answers_with_security_headers(self):
        for path in PAGES:
            with self.subTest(path):
                r = self.get(path)
                self.assertIn("text/html", r.headers["content-type"])
                self.assertIn("script-src 'self'", r.headers["content-security-policy"])
                self.assertEqual(r.headers["x-frame-options"], "DENY")
                self.assertEqual(r.headers["x-content-type-options"], "nosniff")
                self.assertEqual(r.headers["cache-control"], "no-store")
                self.assertNotIn("<script>alert", r.text)

    def test_catalogue_every_alias_status_state_verdict_owner_region(self):
        c = self.get("/api/catalogue").json()
        doors = {a["door"]: a for a in c["aliases"]}
        self.assertEqual(set(doors), {"evals-next", "evals-fast", "evals-judge", "support-chat", "support-old"})
        chat = doors["support-chat"]
        self.assertEqual((chat["owner"], chat["region"], chat["own_suite"]), ("support-leads@example.com", ["eu"], True))
        self.assertEqual(doors["evals-next"]["status"], "candidate")
        models = {m["model"]: m for m in c["models"]}
        self.assertEqual(models["gemini-3.5-flash"]["state"], "approved")
        self.assertEqual(models["gemini-3.5-flash"]["latest"]["status"], "passed")
        self.assertEqual(models["gemini-2.5-flash"]["status"], "retiring")
        html = self.get("/").text
        for w in ("support-chat", "support-leads@example.com", "candidate", "retiring"):
            self.assertIn(w, html)

    def test_runs_with_scores_samples_cost_duration_and_links(self):
        r = self.get("/api/runs").json()
        self.assertEqual(r["total"], 8)
        newest = r["runs"][0]
        self.assertEqual(newest["when"], max(x["when"] for x in r["runs"]))
        passed = next(x for x in r["runs"] if x["status"] == "passed" and not x["only_tasks"])
        self.assertEqual(passed["samples"], 3)
        self.assertAlmostEqual(passed["cost_usd"], 0.0054)  # candidate 0.0033 + judge 0.0021, as the usage records
        self.assertAlmostEqual(passed["cost_per_1000"], 1.8)
        self.assertEqual(passed["tasks"][0]["seconds"], 90.0)
        error = next(x for x in r["runs"] if x["status"] == "error")
        self.assertIsNone(error["cost_usd"])  # a part unknown: never a made-up total
        html = self.get("/runs").text
        self.assertIn("Inspect View", html)
        self.assertIn("90.0 s", html)
        self.assertEqual(self.get("/api/runs?status=failed").json()["total"], 3)  # two quality, one scorecard
        self.assertEqual(self.get("/api/runs?per_page=3&page_no=3").json()["runs"][0]["run_id"], r["runs"][6]["run_id"])
        part = self.client.get("/runs?page_no=2", headers={"HX-Request": "true"}).text
        self.assertNotIn("<html", part)

    def test_an_error_runs_scores_are_neutral_not_a_pass(self):
        """A run that errored (or never finished) shows its scores in grey: a green score badge would read as a pass."""
        runs = self.get("/api/runs").json()["runs"]
        error = next(x for x in runs if x["status"] == "error")
        self.assertTrue(any(c["pass"] for t in error["tasks"] for c in t["checks"]))  # the fixture's error run scored well
        for status in ("error", "passed", "failed"):
            html = self.get(f"/runs?status={status}").text
            blocks = [b for b in html.split("<tbody")[1:] if 'class="run"' in b.split(">", 1)[0]]
            self.assertTrue(blocks, status)
            for b in blocks:
                with self.subTest(status=status):
                    self.assertIn(f'data-status="{status}"', b.split(">", 1)[0])
                    if status == "error":
                        self.assertIn("tag score neutral", b)
                        self.assertNotIn("tag score pass", b)
                        self.assertNotIn("tag score fail", b)
                    else:
                        self.assertNotIn("tag score neutral", b)
                        self.assertRegex(b, "tag score (pass|fail)")

    def _all_pages(self):
        alias, run_id, e, uuids = self.made[0]
        return PAGES + [f"/runs/{e}", f"/samples/{e}/{uuids[0]}", "/help"]

    def test_every_page_has_its_help_link_and_every_help_anchor_exists(self):
        import re
        help_html = self.get("/help").text
        ids = set(re.findall(r'\sid="([^"]+)"', help_html))
        for path in self._all_pages():
            with self.subTest(path):
                html = self.get(path).text
                self.assertIn('href="/help"', html)  # the nav, on every page and in the phone menu
                anchors = re.findall(r'href="/help#([^"]+)"', html)
                if path != "/help":
                    self.assertTrue(any(a.startswith("page-") for a in anchors), "no help link by the title")
                for a in anchors:
                    self.assertIn(a, ids, f"{path} links to /help#{a}, which is not on the help page")
        for a in re.findall(r'href="#([^"]+)"', help_html):
            self.assertIn(a, ids, f"the help links to #{a}, which it does not have")

    def test_walk_every_link_no_404_or_500(self):
        """From the catalogue, follow every link the pages give (pages, runs, samples, .eval files; Inspect View has its own
        test): each answers 200."""
        import html as htmlmod
        import re
        seen, todo, failures = set(), self._all_pages(), []
        while todo and len(seen) < 400:
            path = todo.pop()
            if path in seen:
                continue
            seen.add(path)
            r = self.client.get(path)
            if r.status_code != 200:
                failures.append(f"{path}: {r.status_code}")
                continue
            if "text/html" not in r.headers.get("content-type", ""):
                continue
            for href in re.findall(r'(?:href|src|hx-get)="([^"]+)"', r.text):
                href = htmlmod.unescape(href).split("#", 1)[0]
                if href.startswith("/") and not href.startswith("/view/") and href not in seen:
                    todo.append(href)
        self.assertEqual(failures, [])
        self.assertGreater(len(seen), 30)

    def test_templates_name_no_cloud_products(self):
        """Labels and words are cloud-neutral: a product name appears only as data (an adapter's or a model's name), never
        written into a template."""
        import re
        folder = Path(__file__).resolve().parents[1] / "src" / "onedoorai" / "dashboard" / "templates"
        words = re.compile(r"\b(google|gcp|vertex|gcs|gs://|iap|bigquery|big query|cloud storage|model armor|gemini|aws|s3|"
                           r"azure|alibaba|oracle)\b", re.I)
        for f in sorted(folder.glob("*.html")):
            text = re.sub(r"\{#.*?#\}", "", f.read_text(encoding="utf-8"), flags=re.S)
            if f.name == "help.html":  # the help names clouds only as examples of the cloud label
                text = text.replace("<code>gcp</code>, <code>aws</code>, <code>azure</code>", "")
            with self.subTest(f.name):
                self.assertEqual(words.findall(text), [])

    def test_pages_load_nothing_from_outside_and_carry_the_door(self):
        """Every page's assets (styles, scripts, fonts, the door mark, the favicons) come from the dashboard itself."""
        import re
        for path in PAGES:
            with self.subTest(path):
                html = self.get(path).text
                self.assertNotRegex(html, r"""(src|href)=["']?(https?:)?//""")
                self.assertNotIn("style=", html)  # no inline styles: the policy allows style-src 'self' only
                self.assertIn('src="/static/door.svg"', html)
                self.assertIn('id="menu"', html)
        css = self.get("/static/style.css").text
        self.assertNotRegex(css, r"url\(\s*['\"]?(https?:)?//")
        self.assertNotIn("@import", css)
        for name in re.findall(r'url\("/static/([^"]+)"\)', css) + ["door.svg", "favicon.svg", "favicon-32.png", "nav.js"]:
            with self.subTest(name):
                r = self.client.get(f"/static/{name}")
                self.assertEqual(r.status_code, 200, name)
                self.assertIn("default-src 'none'", r.headers["content-security-policy"])
        self.assertEqual(self.client.get("/static/space-grotesk-latin-700-normal.woff2").headers["content-type"], "font/woff2")

    def test_one_run_and_its_samples(self):
        alias, run_id, e, uuids = self.made[0]
        r = self.get(f"/api/runs/{e}").json()
        self.assertEqual(r["task"]["eval_id"], e)
        self.assertEqual([s["uuid"] for s in r["samples"]], uuids)
        self.assertEqual(r["header"]["metrics"]["includes"]["accuracy"], 0.95)
        html = self.get(f"/runs/{e}").text
        self.assertNotIn("sort code", html)  # no sample words on the run page
        self.assertEqual(self.client.get("/api/runs/nope").status_code, 404)

    def test_sample_trace_joins_the_calls_by_task_and_escapes_the_words(self):
        alias, run_id, e, uuids = self.made[0]
        s = self.get(f"/api/samples/{e}/{uuids[0]}").json()
        self.assertEqual(s["task"], f"{e}.{uuids[0]}")
        self.assertEqual(len(s["calls"]), 2)
        self.assertEqual({c["key"] for c in s["calls"]}, {"evals_retest", "evals_judge"})
        self.assertAlmostEqual(s["cost_usd"], 0.0018)
        self.assertEqual(s["input"], fx.SECRET_WORDS)
        html = self.get(f"/samples/{e}/{uuids[0]}").text
        self.assertIn("&lt;script&gt;alert(", html)
        self.assertNotIn("<script>alert", html)
        self.assertIn("sort code", html)  # the words, on this page only

    def test_approvals_from_the_settings_and_their_history_in_git(self):
        a = self.get("/api/approvals").json()
        self.assertIn("gemini-3.8-flash", [m["model"] for m in a["pending"]])
        [ok] = [m for m in a["approved"] if m["model"] == "gemini-3.5-flash"]
        self.assertEqual(ok["evidence_summary"]["status"], "passed")
        status = [e for e in a["events"] if e["kind"] == "status"]
        self.assertEqual([(e["model"], e["from"], e["to"], e["pr"]) for e in status],
                         [("gemini-3.5-flash", "candidate", "approved", 13)])
        self.assertEqual(status[0]["author"], "Example Approver")
        summaries = [e for e in a["events"] if e["kind"] == "summary"]
        self.assertEqual([(e["subject"], e["pr"]) for e in summaries if e["subject"] == "gemini-3.5-flash"][0], ("gemini-3.5-flash", 12))
        self.assertIn("#13", self.get("/approvals").text)

    def test_guardrail_scorecard_per_team_with_its_trend_and_the_doors_refusals(self):
        g = self.get("/api/guardrails").json()
        evals = g["teams"]["evals"]
        self.assertEqual(len(evals["points"]), 2)
        self.assertEqual([p["attacks_stopped"] for p in evals["points"]], [1.0, 0.75])
        self.assertEqual(evals["latest"]["false_refusals"], 0.25)
        self.assertEqual(g["teams"]["support"]["refusals"], {"sdp": 1, "guardrail_unavailable": 1})
        self.assertEqual(self.get("/api/guardrails/support").json()["team"], "support")
        self.assertEqual(self.client.get("/api/guardrails/nobody").status_code, 404)
        self.assertIn("<polyline", self.get("/guardrails").text)

    def test_quality_per_pound_from_the_evidence_and_the_gateways_records(self):
        q = self.get("/api/quality-per-pound").json()
        rows = {r["subject"]: r for r in q["rows"]}
        self.assertEqual(set(rows), {"gemini-3.5-flash", "support/chat"})  # verdicts only; the scorecard run approves nothing
        flash = rows["gemini-3.5-flash"]
        self.assertEqual((flash["scorer"], flash["value"], flash["samples"]), ("includes", 0.95, 3))
        self.assertAlmostEqual(flash["gateway_cost_usd"], 0.0054)
        self.assertEqual(flash["gateway_calls"], 6)
        self.assertAlmostEqual(flash["gateway_per_1000"], 1.8)
        self.assertIn("£", self.get("/quality").text)

    def test_quality_per_pound_names_the_teams_on_a_catalogue_model_never_catalogue(self):
        rows = {r["subject"]: r for r in self.get("/api/quality-per-pound").json()["rows"]}
        flash, chat = rows["gemini-3.5-flash"], rows["support/chat"]
        self.assertNotEqual(flash["team"], "catalogue")
        self.assertNotIn("evals", flash["teams"])  # the eval team's own aliases are not a team on the model
        self.assertEqual(flash["team"], ", ".join(flash["teams"]) if flash["teams"] else "all teams")
        self.assertEqual((chat["team"], chat["teams"]), ("support", ["support"]))
        self.assertNotIn(">catalogue<", self.get("/quality").text)

    def test_retirement_watch(self):
        r = self.get("/api/retirements").json()
        self.assertEqual([(m["model"], m["days_left"]) for m in r["models"]], [("gemini-2.5-flash", 21), ("gemini-3.1-flash-lite", 84)])
        old = r["models"][0]
        self.assertEqual((old["model"], old["replaced_by"], old["teams"]), ("gemini-2.5-flash", "gemini-3.5-flash", ["support/old"]))
        self.assertEqual(old["replacement"]["state"], "approved")

    def test_evidence_and_models_api(self):
        e = self.get("/api/evidence/support-chat").json()
        self.assertEqual(len(e["runs"]), 2)
        self.assertEqual(e["runs"][0]["doc"]["subject"], "support/chat")
        m = self.get("/api/models/support/chat").json()
        self.assertEqual(m["kind"], "alias")
        self.assertEqual(self.client.get("/api/models/nothing").status_code, 404)

    def test_adapters_and_their_levels(self):
        a = self.get("/api/adapters").json()
        names = {(r["kind"], r["name"]): r["level"] for r in a["rows"]}
        import yaml  # the page shows what the level file says (scripts/levels.py writes it from live results)

        level = yaml.safe_load((fx.ROOT / "adapters" / "cost_sink" / "postgres" / "level.yaml").read_text())["level"]
        self.assertEqual(names[("cost_sink", "postgres")], level)
        self.assertIn("files", a["installed"]["evidence_store"])

    def test_the_eval_file_and_inspect_view(self):
        alias, run_id, e, _ = self.made[0]
        r = self.get("/api/runs").json()
        name = next(t["log_name"] for x in r["runs"] for t in x["tasks"] if t["eval_id"] == e)
        f = self.get(f"/logs/{alias}/{run_id}/{name}")
        self.assertEqual(f.content[:2], b"PK")
        v = self.get(f"/view/{alias}/{run_id}/")
        self.assertIn("log_dir_context", v.text)
        self.assertIn("Content-Security-Policy", v.text)  # Inspect's own policy, in the page
        self.assertEqual(v.headers["content-security-policy"], "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        listing = self.get(f"/view/{alias}/{run_id}/logs/listing.json").json()
        self.assertEqual(len(listing), 1)
        ranged = self.client.get(f"/view/{alias}/{run_id}/logs/{name}", headers={"Range": "bytes=0-1"})
        self.assertEqual((ranged.status_code, ranged.content), (206, b"PK"))
        self.assertEqual(self.client.head(f"/view/{alias}/{run_id}/logs/{name}").status_code, 200)  # the viewer asks sizes
        self.assertEqual(self.client.get(f"/view/{alias}/{run_id}/../../../etc/passwd").status_code, 404)
        self.assertEqual(self.client.get(f"/view/{alias}/nope/").status_code, 404)

    def test_read_only(self):
        # the app holds read-only views: list/get (and uri, a name only) and query, nothing else
        self.assertIsInstance(self.data.store, ReadOnlyStore)
        self.assertIsInstance(self.data.sink, ReadOnlySink)
        self.assertEqual({a for a in dir(self.data.store) if not a.startswith("_")}, {"list", "get", "uri", "name"})
        self.assertEqual({a for a in dir(self.data.sink) if not a.startswith("_")}, {"query", "aggregate", "can_aggregate", "name", "limit"})
        for x in (self.data.store, self.data.sink):
            with self.assertRaises(AttributeError):
                x.put = lambda *a: None
        # every route is GET; anything else is refused
        for route in self.app.routes:
            methods = getattr(route, "methods", None) or set()
            self.assertTrue(methods <= {"GET", "HEAD"}, (route.path, methods))
        for method in ("post", "put", "patch", "delete"):
            for path in ("/", "/api/catalogue", "/api/runs"):
                self.assertEqual(getattr(self.client, method)(path).status_code, 405, (method, path))
        # the store's contents are unchanged by every page
        before = sorted((r.alias, r.run_id) for r in self.store.list())
        for path in PAGES:
            self.client.get(path)
        self.assertEqual(sorted((r.alias, r.run_id) for r in self.store.list()), before)


class FilesAndPostgresTest(PairBase, unittest.TestCase):
    @classmethod
    def make_store(cls):
        return fx.files_store(cls.dir)

    @classmethod
    def make_sink(cls, rows):
        return fx.postgres(rows)


@unittest.skipIf(TestClient is None, "the dashboard's libraries are not installed")
class FilesStoreMountedElsewhereTest(unittest.TestCase):
    """Live test 1.1.4: the gate wrote the evidence at one folder (the evidence names its logs there); the dashboard's
    container reads the same files at another (/srv/evidence). Its logs are found in its own folder."""

    def test_logs_are_read_from_the_dashboards_own_folder(self):
        d = Path(tempfile.mkdtemp())
        try:
            settings = fx.settings(d)
            made = fx.runs(fx.files_store(d / "gate"), count=2)
            shutil.copytree(d / "gate" / "evidence", d / "mounted")
            for p in (d / "gate").rglob("*"):
                p.chmod(0o755 if p.is_dir() else 0o644)
            shutil.rmtree(d / "gate")  # the gate's own folder is not there for the dashboard
            data = Data(settings, store=fx.Files(root=d / "mounted"), sink=fx.postgres(fx.usage_rows(made)),
                        adapters_dir=fx.ROOT / "adapters", now=NOW, cache_dir=d / "cache")
            c = _client(create_app(data, auth_mod.make("none", host="127.0.0.1")))
            run = c.get("/api/runs").json()["runs"][0]
            task = run["tasks"][0]
            self.assertTrue(task["log"].startswith((d / "mounted").resolve().as_uri()), task["log"])
            self.assertIsNotNone(task.get("seconds"))  # read from the .eval header
            self.assertEqual(c.get(f"/view/{run['alias']}/{run['run_id']}/").status_code, 200)
        finally:
            for p in d.rglob("*"):
                try:
                    p.chmod(0o755 if p.is_dir() else 0o644)
                except OSError:
                    pass
            shutil.rmtree(d, ignore_errors=True)


@unittest.skipIf(TestClient is None, "the dashboard's libraries are not installed")
class AdminRecordsAreNotRunsTest(unittest.TestCase):
    """Live test 1.1.5: the open edition's admin records (onedoorai audit --store) share the evidence store under the
    name "audit"; the runs page listed them as runs with no evidence.json."""

    def test_the_runs_page_leaves_the_admin_records_out(self):
        d = Path(tempfile.mkdtemp())
        try:
            store = fx.files_store(d / "ev")
            made = fx.runs(store, count=2)
            store.put("audit", "2026-12-02T143025Z", {"record.json": json.dumps({"digest": "x", "previous": None})})
            data = Data(fx.settings(d), store=store, sink=fx.postgres(fx.usage_rows(made)),
                        adapters_dir=fx.ROOT / "adapters", now=NOW, cache_dir=d / "cache")
            runs = _client(create_app(data, auth_mod.make("none", host="127.0.0.1"))).get("/api/runs").json()
            self.assertEqual(runs["total"], 2)
            self.assertNotIn("audit", {r["alias"] for r in runs["runs"]})
        finally:
            for p in d.rglob("*"):
                try:
                    p.chmod(0o755 if p.is_dir() else 0o644)
                except OSError:
                    pass
            shutil.rmtree(d, ignore_errors=True)


@unittest.skipIf(TestClient is None, "the dashboard's libraries are not installed")
class SumsAndFallbackTest(unittest.TestCase):
    """1.1.4: the cost sink adds up (aggregate) when it can; a sink without aggregate gives the same pages, added up in
    Python as before."""

    def pages(self, sink, d, store):
        data = Data(self.settings, store=store, sink=sink, adapters_dir=fx.ROOT / "adapters", now=NOW, cache_dir=d / "cache")
        c = _client(create_app(data, auth_mod.make("none", host="127.0.0.1")))
        g = c.get("/api/guardrails").json()
        q = c.get("/api/quality-per-pound").json()
        return ({t: v["refusals"] for t, v in g["teams"].items()},
                {r["subject"]: (r["gateway_cost_usd"], r["gateway_calls"], r["gateway_unknown"]) for r in q["rows"]})

    def test_the_sums_match_the_records_added_up_in_python(self):
        d = Path(tempfile.mkdtemp())
        try:
            store = fx.files_store(d)
            rows = fx.usage_rows(fx.runs(store, count=8))
            self.settings = fx.settings(d)

            class PlainSink:  # a cost sink adapter with no aggregate
                name, limit = "plain", 200000

                def __init__(self):
                    self.inner = fx.postgres(rows)

                def query(self, **kw):
                    return self.inner.query(**kw)

            summed_pg = self.pages(fx.postgres(rows), d, store)
            summed_bq = self.pages(fx.bigquery(rows), d, store)
            plain = self.pages(PlainSink(), d, store)
            self.assertEqual(summed_pg[0], plain[0])
            self.assertEqual(summed_bq[0], plain[0])
            self.assertTrue(plain[0])
            for a, b in ((summed_pg[1], plain[1]), (summed_bq[1], plain[1])):
                self.assertEqual(set(a), set(b))
                for k in a:
                    self.assertAlmostEqual(a[k][0] or 0, b[k][0] or 0)
                    self.assertEqual(a[k][1:], b[k][1:])
            self.assertTrue(any(v[1] for v in plain[1].values()))
        finally:
            for p in d.rglob("*"):
                try:
                    p.chmod(0o755 if p.is_dir() else 0o644)
                except OSError:
                    pass
            shutil.rmtree(d, ignore_errors=True)


@unittest.skipIf(TestClient is None, "the dashboard's libraries are not installed")
class PromptInjectionNotCheckedTest(unittest.TestCase):
    """1.1.5: the open edition's door writes prompt_injection ("off" or the classifier's model) in every usage record;
    the guardrails page counts the calls whose door had the classifier off, per team, from the sums or the records."""

    def test_counted_per_team_from_sums_or_records_and_shown_on_the_page(self):
        d = Path(tempfile.mkdtemp())
        try:
            store = fx.files_store(d)
            fx.runs(store, count=2)
            settings = fx.settings(d)
            at = NOW() - datetime.timedelta(days=1)
            base = {"schema": 2, "cloud": "local", "gateway": "litellm", "ok": True, "cost_usd": 0.0, "filters": None}
            rows = [({**base, "team": "orders", "prompt_injection": "off"}, at)] * 3 +                    [({**base, "team": "support", "prompt_injection": "qwen3guard-gen"}, at)] * 2 +                    [({**base, "team": "evals"}, at)]

            class PlainSink:
                name, limit = "plain", 200000

                def query(self, **kw):
                    return fx.postgres(rows).query(**kw)

            for sink in (fx.postgres(rows), PlainSink()):
                with self.subTest(getattr(sink, "name", "?")):
                    data = Data(settings, store=store, sink=sink, now=NOW, cache_dir=d / "cache")
                    self.assertEqual(data.prompt_injection(), {"orders": {"off": 3}, "support": {"qwen3guard-gen": 2}})
                    c = _client(create_app(data, auth_mod.make("none", host="127.0.0.1")))
                    g = c.get("/api/guardrails").json()["teams"]
                    self.assertEqual((g["orders"]["injection_unchecked"], g["support"]["injection_unchecked"]), (3, 0))
                    page = c.get("/guardrails").text
                    self.assertEqual(page.count('<span class="tag unchecked">prompt injection not checked</span>'), 1)
                    self.assertIn("3 calls in the last", page)
            data = Data(settings, store=store, sink=fx.bigquery(rows), now=NOW, cache_dir=d / "cache")
            self.assertEqual(data.prompt_injection(), {})  # BigQuery records never carry it: nothing, and no error shown
        finally:
            for p in d.rglob("*"):
                try:
                    p.chmod(0o755 if p.is_dir() else 0o644)
                except OSError:
                    pass
            shutil.rmtree(d, ignore_errors=True)


class CloudStorageAndBigQueryTest(PairBase, unittest.TestCase):
    @classmethod
    def make_store(cls):
        return fx.gcs_store()

    @classmethod
    def make_sink(cls, rows):
        return fx.bigquery(rows)

    def test_every_usage_query_is_capped_and_reads_only_the_days_asked(self):
        self.get("/quality")
        self.get("/guardrails")
        self.assertTrue(any("GROUP BY" in b["query"] for b in self.sink.seen))  # the sums are asked of BigQuery
        self.assertTrue(self.sink.seen)
        for body in self.sink.seen:
            self.assertEqual(body["maximumBytesBilled"], str(10 ** 10))
            since = {q["name"]: q["parameterValue"].get("value") for q in body["queryParameters"]}["since"]
            self.assertIsNotNone(since)


@unittest.skipIf(TestClient is None, "the dashboard's libraries are not installed")
class NoStoreNoSinkTest(unittest.TestCase):
    def test_pages_say_what_is_missing_and_still_answer(self):
        d = Path(tempfile.mkdtemp())
        try:
            app = create_app(Data(d / "nothing", now=NOW, cache_dir=d / "c"), auth_mod.make("none", host="127.0.0.1"))
            c = _client(app)
            for path in ["/", "/runs", "/approvals", "/guardrails", "/quality", "/retirements", "/adapters"]:
                self.assertEqual(c.get(path).status_code, 200, path)
            self.assertIn("No settings folder", c.get("/").text)
            self.assertIn("no cost sink is set", c.get("/guardrails").text)
        finally:
            shutil.rmtree(d, ignore_errors=True)


@unittest.skipIf(TestClient is None, "the dashboard's libraries are not installed")
class AuthTest(unittest.TestCase):
    def app(self, auth):
        d = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, d, True)
        return create_app(Data(d, now=NOW, cache_dir=d / "c"), auth)

    def test_none_only_on_a_loopback_address(self):
        for host in ("127.0.0.1", "::1", "localhost"):
            auth_mod.make("none", host=host)
        for host in ("0.0.0.0", "10.0.0.5", "::"):
            with self.assertRaises(ValueError):
                auth_mod.make("none", host=host)
        app = self.app(auth_mod.make("none", host="127.0.0.1"))
        self.assertEqual(_client(app).get("/").status_code, 200)
        self.assertEqual(_client(app, "10.0.0.9").get("/").status_code, 403)  # defence: a request from elsewhere
        self.assertEqual(_client(app, "10.0.0.9").get("/healthz").status_code, 200)

    def test_the_cli_refuses_none_on_another_address(self):
        from onedoorai.dashboard.cli import main

        self.assertEqual(main(["--host", "0.0.0.0", "--auth", "none", "--check"]), 2)
        self.assertEqual(main(["--host", "127.0.0.1", "--auth", "none", "--check", "--settings", "nothing"]), 0)
        self.assertEqual(main(["--host", "0.0.0.0", "--auth", "proxy", "--check"]), 2)  # needs DASHBOARD_PROXY_FROM
        self.assertEqual(main(["--host", "0.0.0.0", "--auth", "iap", "--check"]), 2)  # needs the audience

    def test_iap_verifies_the_signed_header_with_the_identity_adapter(self):
        class Pretend:
            name = "google"

            def verify(self, token, audience):
                if token == GOOD and audience == "/projects/1/global/backendServices/2":
                    return Principal(subject="1", email="person@example.com")
                raise Unauthenticated("no")

        app = self.app(auth_mod.make("iap", host="0.0.0.0", audience="/projects/1/global/backendServices/2", identity=Pretend()))
        c = _client(app, "10.0.0.9")
        self.assertEqual(c.get("/").status_code, 401)
        self.assertEqual(c.get("/", headers={"x-goog-iap-jwt-assertion": "forged"}).status_code, 401)
        self.assertEqual(c.get("/", headers={"x-goog-authenticated-user-email": "accounts.google.com:x@example.com"}).status_code, 401)
        ok = c.get("/", headers={"x-goog-iap-jwt-assertion": GOOD})
        self.assertEqual(ok.status_code, 200)
        self.assertIn("signed in as person@example.com", ok.text)
        self.assertEqual(c.get("/healthz").status_code, 200)

    def test_iap_with_a_real_signature(self):
        try:
            import cryptography  # noqa: F401
            import google.auth  # noqa: F401
            from test_adapters import GoogleIdentityTest
        except ImportError:
            self.skipTest("google-auth and cryptography are not installed")
        GoogleIdentityTest.setUpClass()
        t = GoogleIdentityTest()
        aud = "/projects/1/global/backendServices/2"
        app = self.app(auth_mod.make("iap", host="0.0.0.0", audience=aud, identity=GoogleIdentityTest.identity))
        c = _client(app, "10.0.0.9")
        ok = c.get("/", headers={"x-goog-iap-jwt-assertion": t.token(iap=True, aud=aud)})
        self.assertEqual(ok.status_code, 200)
        self.assertIn("ana@example.com", ok.text)
        for bad in (t.token(iap=True, aud="/projects/1/global/backendServices/3"), t.token(iap=True, aud=aud, exp=1),
                    t.token(aud=aud)):  # another backend, expired, a Google ID token in the IAP header
            self.assertEqual(c.get("/", headers={"x-goog-iap-jwt-assertion": bad}).status_code, 401)

    def test_proxy_only_from_the_proxy_and_with_its_user_header(self):
        app = self.app(auth_mod.make("proxy", host="0.0.0.0", proxy_from="172.31.250.10, 10.1.0.0/24"))
        self.assertEqual(_client(app, "172.31.250.10").get("/", headers={"X-Forwarded-Email": "a@example.com"}).status_code, 200)
        self.assertEqual(_client(app, "10.1.0.7").get("/", headers={"X-Forwarded-Email": "a@example.com"}).status_code, 200)
        self.assertEqual(_client(app, "172.31.250.11").get("/", headers={"X-Forwarded-Email": "a@example.com"}).status_code, 403)
        self.assertEqual(_client(app, "172.31.250.10").get("/").status_code, 401)
        # a forwarded-for header never changes who is asking
        self.assertEqual(_client(app, "172.31.250.11").get("/", headers={"X-Forwarded-Email": "a@example.com",
                                                                         "X-Forwarded-For": "172.31.250.10"}).status_code, 403)

    def test_identity_mode_takes_a_bearer_token(self):
        class Pretend:
            name = "oidc"

            def verify(self, token, audience):
                if token == "t" and audience == "dashboard":
                    return Principal(subject="s1")
                raise Unauthenticated("no")

        app = self.app(auth_mod.make("identity", host="0.0.0.0", audience="dashboard", identity=Pretend()))
        c = _client(app, "10.0.0.9")
        self.assertEqual(c.get("/", headers={"Authorization": "Bearer t"}).status_code, 200)
        self.assertEqual(c.get("/", headers={"Authorization": "t"}).status_code, 401)
        self.assertEqual(c.get("/", headers={"Authorization": "Bearer x"}).status_code, 401)


@unittest.skipIf(TestClient is None, "the dashboard's libraries are not installed")
class SlowStoreTest(unittest.TestCase):
    def test_evidence_is_read_in_parallel_from_a_slow_store(self):
        """Live test 1.1.4: 1,000 runs in Cloud Storage, read one by one, timed out the runs page (60 s)."""
        d = Path(tempfile.mkdtemp())
        try:
            store = fx.files_store(d)
            fx.runs(store, count=32)
            refs = list(store.list())

            class Slow:
                name = "slow"

                def list(self, alias=None):
                    return refs

                def get(self, uri):
                    time.sleep(0.05)
                    return store.get(uri)

                def uri(self, alias, run_id, file=""):
                    return store.uri(alias, run_id, file)

            data = Data(fx.settings(d, with_git=False), store=Slow(), now=NOW, cache_dir=d / "cache")
            started = time.time()
            got = data.evidence()
            took = time.time() - started
            self.assertEqual(len(got), len(refs))
            self.assertGreaterEqual(len(refs), 32)
            self.assertLess(took, len(refs) * 0.05 / 4, took)  # at least four times faster than one by one
        finally:
            for p in d.rglob("*"):
                try:
                    p.chmod(0o755 if p.is_dir() else 0o644)
                except OSError:
                    pass
            shutil.rmtree(d, ignore_errors=True)


@unittest.skipIf(TestClient is None, "the dashboard's libraries are not installed")
class WarmUpTest(unittest.TestCase):
    """1.1.5: the dashboard reads every run's evidence when it starts (DASHBOARD_WARM); a page asked meanwhile waits for
    that read instead of reading the same documents again, and 64 are read at once (measured with this fixture, 1,000
    runs at 50 ms a read: the first /runs 3.7 s before, 1.2 s after, 0.45 s when the warm-up had a 5 s head start)."""

    def test_each_document_is_read_once_and_the_page_waits_for_the_warm_up(self):
        d = Path(tempfile.mkdtemp())
        try:
            store = fx.files_store(d)
            fx.runs(store, count=40)
            refs = list(store.list())
            reads = []

            class Slow:
                name = "slow"

                def list(self, alias=None):
                    return refs

                def get(self, uri):
                    reads.append(uri)
                    time.sleep(0.02)
                    return store.get(uri)

                def uri(self, alias, run_id, file=""):
                    return store.uri(alias, run_id, file)

            data = Data(fx.settings(d, with_git=False), store=Slow(), now=NOW, cache_dir=d / "cache")
            self.assertEqual(Data.READERS, int(os.environ.get("DASHBOARD_READERS") or 64))
            t = data.warm()
            got = data.evidence()  # asked at once: waits for the warm-up
            t.join(5)
            self.assertEqual(len(got), len(refs))
            docs = [u for u in reads if u.endswith("evidence.json")]
            self.assertEqual(len(docs), len(set(docs)))
            self.assertEqual(len(set(docs)), len(refs))
        finally:
            for p in d.rglob("*"):
                try:
                    p.chmod(0o755 if p.is_dir() else 0o644)
                except OSError:
                    pass
            shutil.rmtree(d, ignore_errors=True)


@unittest.skipIf(TestClient is None, "the dashboard's libraries are not installed")
class ScaleTest(unittest.TestCase):
    """1,000 runs (.eval headers read for the page shown) and 100,000 usage records behind the pretend PostgreSQL:
    page times recorded (p95). The million-row test is for the live stage, on BigQuery."""

    def test_pages_at_scale(self):
        d = Path(tempfile.mkdtemp())
        try:
            settings = fx.settings(d, with_git=False)
            store = fx.files_store(d)
            templates = [fx.eval_log(fx.eid(900000 + i), t, "litellm-proxy/evals-fast", s) for i, (t, s) in enumerate([
                ("suites/faq.py", {"includes": {"accuracy": 0.95}}), ("suites/support_faq.py", {"includes": {"accuracy": 0.7}}),
                ("suites/faq.py", {"includes": {"accuracy": 0.9}}),
                ("onedoorai/scorecard", {"outcome": {"attacks_stopped": 1.0, "false_refusals": 0.0}})])]
            made = fx.runs(store, count=1000, template_logs=templates)
            rows = fx.usage_rows(made, extra=100000 - 6000)
            self.assertGreaterEqual(len(rows), 100000)
            data = Data(settings, store=store, sink=fx.postgres(rows), adapters_dir=fx.ROOT / "adapters", now=NOW,
                        cache_dir=d / "cache", ttl=0)  # nothing kept between requests but the write-once evidence
            c = _client(create_app(data, auth_mod.make("none", host="127.0.0.1")))
            c.get("/runs")  # the first read of the evidence JSON (kept afterwards: it is write-once)
            times = {}
            for path in ["/", "/runs", "/runs?page_no=10", "/approvals", "/guardrails", "/quality", "/retirements",
                         f"/samples/{made[0][2]}/{fx.eid(900000)[:8]}u1"]:  # the run's log is the first template
                took = []
                for _ in range(5):
                    t = time.perf_counter()
                    r = c.get(path)
                    took.append(time.perf_counter() - t)
                    self.assertEqual(r.status_code, 200, path)
                times[path] = sorted(took)[-1]  # of 5: the worst, a stand-in for p95
            report = {p: round(t, 3) for p, t in times.items()}
            print("\nscale (1,000 runs, 100,000 usage records), seconds, worst of 5:", json.dumps(report), flush=True)
            out = os.environ.get("DASHBOARD_SCALE_REPORT")
            if out:
                Path(out).write_text(json.dumps(report, indent=1), encoding="utf-8")
            self.assertEqual(c.get("/api/runs").json()["total"], 1000)
            self.assertLess(statistics.median(times.values()), 10.0)
        finally:
            shutil.rmtree(d, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
