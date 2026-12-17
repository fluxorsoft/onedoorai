"""What the dashboard shows, read through the adapter interfaces only, and never written.

Sources:
- the settings folder (catalogue and team files, the evidence summaries), read with onedoorai.gate.plan.Settings;
- the settings' history in Git (onedoorai.dashboard.history);
- the evidence store, through `list` and `get` only (ReadOnlyStore): evidence JSON and .eval logs;
- the cost sink, through `query` only (ReadOnlySink): usage records, joined to Inspect samples by `task`;
- adapters/<kind>/<name>/level.yaml.

Evidence is write-once, so an evidence JSON or an .eval header read once is kept in memory (bounded); listings, the
settings and usage records are kept for a short time (`ttl`, 60 s by default).

Words: the usage record holds none. .eval logs hold the suites' samples (synthetic or approved data, by rule); a sample's
input, target and answer are shown on the sample page only.
"""
import datetime
import hashlib
import json
import os
import tempfile
import threading
import time
from collections import OrderedDict
from pathlib import Path

from .. import evidence as ev
from ..core.adapters import cloud_of
from ..inspect.ids import correlation_id
from . import history as hist

UTC = datetime.timezone.utc
SCORECARD = "onedoorai/scorecard"


# ---- read-only views of the adapters ------------------------------------------------------------------------------------
class ReadOnlyStore:
    """An evidence store as the dashboard may use it: list and get, and uri (a name, worked out without touching the
    store). Nothing else is reachable from the pages."""
    __slots__ = ("_list", "_get", "_uri", "name")

    def __init__(self, store):
        self._list, self._get, self.name = store.list, store.get, getattr(store, "name", "?")
        self._uri = getattr(store, "uri", None)

    def list(self, alias=None):
        return self._list(alias)

    def get(self, uri):
        return self._get(uri)

    def uri(self, alias, run_id, file=""):
        if self._uri is None:
            raise AttributeError("this store does not name its files")
        return self._uri(alias, run_id, file)


class ReadOnlySink:
    """A cost sink as the dashboard may use it: query, and aggregate when the adapter has it (both only read). Nothing
    else is reachable from the pages."""
    __slots__ = ("_query", "_aggregate", "name", "limit")

    def __init__(self, sink):
        self._query, self.name = sink.query, getattr(sink, "name", "?")
        self._aggregate = getattr(sink, "aggregate", None)
        self.limit = getattr(sink, "limit", None)

    def query(self, *, team=None, task_prefix=None, since=None):
        return self._query(team=team, task_prefix=task_prefix, since=since)

    @property
    def can_aggregate(self):
        return callable(self._aggregate)

    def aggregate(self, kind, *, team=None, since=None, prefixes=None):
        if not callable(self._aggregate):
            raise AttributeError("this cost sink adds nothing up itself")
        return self._aggregate(kind, team=team, since=since, prefixes=prefixes)


class _Lru(OrderedDict):
    def __init__(self, size):
        super().__init__()
        self.size = size

    def put(self, key, value):
        self[key] = value
        self.move_to_end(key)
        while len(self) > self.size:
            self.popitem(last=False)
        return value


def _parse_time(value):
    if not value:
        return None
    try:
        t = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=UTC)
    except ValueError:
        return None


def _total(cost):
    """The cost of a run in USD, or None when any part is unknown (never a made-up 0)."""
    if not isinstance(cost, dict) or not cost:
        return None
    if any(v is None for v in cost.values()):
        return None
    return round(sum(float(v) for v in cost.values()), 6)


def _primary(checks):
    """(scorer, value) a run is judged on first: its first check."""
    for c in checks or []:
        if c.get("value") is not None:
            return c.get("scorer"), c.get("value")
    return None, None


class Data:
    def __init__(self, settings_dir=None, *, store=None, sink=None, history_file=None, adapters_dir=None, days=90,
                 ttl=60.0, cache_dir=None, now=None):
        self.settings_dir = Path(settings_dir) if settings_dir else None
        self.store = ReadOnlyStore(store) if store is not None else None
        self.sink = ReadOnlySink(sink) if sink is not None else None
        self.history_file, self.days, self.ttl = history_file, int(days), float(ttl)
        self.adapters_dir = Path(adapters_dir) if adapters_dir else None
        self.cache_dir = Path(cache_dir or tempfile.mkdtemp(prefix="onedoorai-dashboard-"))
        self.now = now or (lambda: datetime.datetime.now(UTC))
        self._lock = threading.RLock()
        self._timed = {}
        self._docs = _Lru(20000)     # evidence uri -> evidence JSON (write-once: kept)
        self._headers = _Lru(5000)   # log uri -> header facts (write-once: kept)

    # ---- small caches ---------------------------------------------------------------------------------------------------
    def _cached(self, key, make):
        with self._lock:
            hit = self._timed.get(key)
            if hit and time.monotonic() - hit[0] < self.ttl:
                return hit[1]
        value = make()
        with self._lock:
            self._timed[key] = (time.monotonic(), value)
        return value

    # ---- the settings ---------------------------------------------------------------------------------------------------
    def settings(self):
        def read():
            from ..gate.plan import Settings

            if self.settings_dir is None or not (self.settings_dir / "catalogue.yaml").is_file():
                return None
            return Settings.read(self.settings_dir)
        return self._cached("settings", read)

    def history(self):
        return self._cached("history", lambda: hist.load(self.settings_dir, self.history_file))

    def model_cloud(self, model, settings=None):
        """The cloud a catalogue model runs in: its own `cloud:` in the catalogue, else its model provider adapter's cloud
        (core.adapters.cloud_of); None when the model is not in the catalogue or its adapter does not say."""
        s = settings or self.settings()
        e = ((s.catalogue.get("models") or {}).get(model) if s and model else None)
        if e is None:
            return None
        return (e or {}).get("cloud") or cloud_of("model_provider", (e or {}).get("provider") or ev.DEFAULT_PROVIDER)

    def _latest(self, found):
        values = [(p, v) for p, v, _ in found if ev.is_summary(v)]
        return dict(values[-1][1], path=values[-1][0]) if values else None

    def _summaries(self, s, rel):
        return [(p, v, h) for p, v, h in s.summaries(rel) if ev.is_summary(v)]

    def _deadline(self, s, **k):
        try:
            d = s.deadline(**k)
        except Exception:
            return None
        return d.strftime("%Y-%m-%d") if d else None

    def catalogue(self):
        s = self.settings()
        if s is None:
            return {"settings": False, "models": [], "aliases": []}
        models, aliases = [], []
        users = {}
        for team, f in sorted(s.teams.items()):
            for alias, e in sorted(((f or {}).get("models") or {}).items()):
                users.setdefault((e or {}).get("model"), []).append(f"{team}/{alias}")
        for m, e in (s.catalogue.get("models") or {}).items():
            e = e or {}
            found = self._summaries(s, ev.summary_dir(m))
            try:
                state = s.model_state(m)
            except Exception:
                state = None
            models.append({"model": m, "status": s.status(m), "state": state, "latest": self._latest(found),
                           "review_by": e.get("review_by"), "replaced_by": e.get("replaced_by"),
                           "locations": list(e.get("locations") or []), "suites": list(e.get("suites") or []),
                           "teams": users.get(m, []), "deadline": self._deadline(s, model=m),
                           "provider": e.get("provider") or ev.DEFAULT_PROVIDER, "cloud": self.model_cloud(m, s)})
        for team, f in sorted(s.teams.items()):
            f = f or {}
            for alias, e in sorted((f.get("models") or {}).items()):
                e = e or {}
                model = e.get("model")
                own = bool(e.get("suite"))
                found = self._summaries(s, ev.summary_dir(team=team, alias=alias)) if own else []
                try:
                    state = s.team_state(team, alias) if own else s.model_state(model)
                except Exception:
                    state = None
                latest = self._latest(found) or self._latest(self._summaries(s, ev.summary_dir(model)))
                aliases.append({"team": team, "alias": alias, "door": f"{team}-{alias}", "model": model,
                                "status": s.status(model) if model in (s.catalogue.get("models") or {}) else "unknown",
                                "state": state, "own_suite": own, "latest": latest, "owner": f.get("owner"),
                                "region": list(e.get("locations") or []) or ([f["residency"]] if f.get("residency") else []),
                                "eval_team": team == s.eval_team, "cloud": self.model_cloud(model, s),
                                "deadline": self._deadline(s, team=team, alias=alias) if own else self._deadline(s, model=model)})
        from ..core.adapters import chosen

        return {"settings": True, "models": models, "aliases": aliases, "eval_team": s.eval_team,
                "adapters": {k: n for k, (n, _) in chosen(s.catalogue.get("adapters")).items()}}

    def model(self, name):
        """A catalogue model, or a team model by its door name (<team>-<alias>) or <team>/<alias>: its rows, every summary
        (oldest first), and its evidence in the store."""
        s = self.settings()
        if s is None:
            return None
        cat = self.catalogue()
        row = next((m for m in cat["models"] if m["model"] == name), None)
        if row is not None:
            found = self._summaries(s, ev.summary_dir(name))
            kind, store_alias = "model", name
        else:
            row = next((a for a in cat["aliases"] if name in (a["door"], f"{a['team']}/{a['alias']}")), None)
            if row is None:
                return None
            found = self._summaries(s, ev.summary_dir(team=row["team"], alias=row["alias"])) if row["own_suite"] else []
            kind, store_alias = "alias", row["door"]
        return {"kind": kind, "row": row, "summaries": [dict(v, path=p, sha256=h) for p, v, h in found],
                "evidence": self.evidence_for(store_alias)}

    # ---- the evidence store ---------------------------------------------------------------------------------------------
    def refs(self):
        if self.store is None:
            return []
        # the open edition's admin records share the store under the name "audit" (onedoorai audit --store): they are
        # not evaluation runs (live test, 1.1.5: they were listed as runs with no evidence.json)
        return self._cached("refs", lambda: [r for r in self.store.list() if r.alias != "audit"])

    def doc(self, ref):
        uri = ref.uri + "evidence.json"
        with self._lock:
            if uri in self._docs:
                return self._docs[uri]
        try:
            value = json.loads(self.store.get(uri))
            value = value if isinstance(value, dict) else None
        except Exception:
            value = None  # a run that stored no evidence.json (exit 2 before it): listed, with what the store has
        for r in (value or {}).get("runs") or []:
            if isinstance(r, dict) and isinstance(r.get("log"), str):
                r["log"] = self._own_uri(ref, r["log"])
        with self._lock:
            return self._docs.put(uri, value)

    def _own_uri(self, ref, uri):
        """A run's log as this store names it: the file of that name in the run's own folder. The evidence names each log
        by the address the gate wrote it to; a files store mounted elsewhere (the dashboard's container reads the
        gate's folder at /srv/evidence) has another address for the same file (live test 1.1.4). Same for gcs."""
        name = uri.rsplit("/", 1)[-1]
        if not name or name in (".", "..") or not name.endswith(".eval"):
            return uri
        try:
            return self.store.uri(ref.alias, ref.run_id, name)
        except Exception:
            return uri

    # parallel reads of the evidence store (live test 1.1.4: 1,000 runs read one by one took over 60 s; 16 at a time, 7 to
    # 15 s on a new instance's first request; since 1.1.5, 64 by default: DASHBOARD_READERS)
    READERS = int(os.environ.get("DASHBOARD_READERS") or 64)

    def _all(self, fn, items):
        """fn over items, READERS at a time (the store's reads wait on the network, not on this machine)."""
        items = list(items)
        if len(items) < 2:
            return [fn(i) for i in items]
        from concurrent.futures import ThreadPoolExecutor

        with ThreadPoolExecutor(max_workers=min(self.READERS, len(items))) as pool:
            return list(pool.map(fn, items))

    def warm(self):
        """Starts reading every run's evidence in the background (since 1.1.5: DASHBOARD_WARM, on by default in `onedoorai
        dashboard`), so a new instance's first page finds it read or being read. A page that needs it meanwhile waits for
        it rather than reading the same documents again. Returns the thread."""
        done = self._warmed = threading.Event()

        def read():
            try:
                self.evidence(_warming=True)
            except Exception:  # a page reads again, and says what is wrong
                pass
            finally:
                done.set()
        t = threading.Thread(target=read, name="onedoorai-dashboard-warm", daemon=True)
        t.start()
        return t

    def evidence(self, _warming=False):
        """[(ref, evidence JSON or None)], newest first. Documents not yet read are read in parallel, once each."""
        warmed = getattr(self, "_warmed", None)
        if warmed is not None and not _warming:
            warmed.wait(timeout=300)
        refs = self.refs()
        pairs = list(zip(refs, self._all(self.doc, refs)))
        pairs.sort(key=lambda p: ((p[1] or {}).get("when") or "", p[0].run_id), reverse=True)
        return pairs

    def evidence_for(self, store_alias):
        out = []
        for ref, doc in self.evidence():
            if ref.alias == store_alias:
                out.append({"alias": ref.alias, "run_id": ref.run_id, "uri": ref.uri, "evidence": ref.uri + "evidence.json",
                            "doc": doc})
        return out

    def _local(self, uri):
        """A local copy of a stored file (the dashboard's own cache folder; the store is only read)."""
        name = hashlib.sha256(uri.encode()).hexdigest()[:32] + ".eval"
        path = self.cache_dir / "logs" / name
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            data = self.store.get(uri)
            tmp = path.with_suffix(".part")
            tmp.write_bytes(data)
            os.replace(tmp, path)
        return path

    def header(self, uri):
        """Facts from an .eval log's header: status, times, every scorer's metrics, model usage. None if unreadable."""
        with self._lock:
            if uri in self._headers:
                return self._headers[uri]
        try:
            from inspect_ai.log import read_eval_log

            h = read_eval_log(str(self._local(uri)), header_only=True)
            started, done = _parse_time(h.stats.started_at), _parse_time(h.stats.completed_at)
            value = {"status": h.status, "task": h.eval.task, "model": h.eval.model, "eval_id": h.eval.eval_id,
                     "started": h.stats.started_at, "completed": h.stats.completed_at,
                     "seconds": round((done - started).total_seconds(), 1) if started and done else None,
                     "metrics": {s.name: {k: (round(float(m.value), 6) if isinstance(m.value, (int, float)) else None)
                                          for k, m in (s.metrics or {}).items()} for s in (h.results.scores if h.results else [])},
                     "samples": h.results.completed_samples if h.results else 0,
                     "usage": {m: {"input": u.input_tokens, "output": u.output_tokens, "cost": u.total_cost}
                               for m, u in (h.stats.model_usage or {}).items()}}
        except Exception:
            value = None
        with self._lock:
            return self._headers.put(uri, value)

    def _run_rows(self, ref, doc, with_headers):
        doc = doc or {}
        tasks = []
        for r in doc.get("runs") or []:
            h = self.header(r.get("log")) if with_headers and r.get("log") else None
            scorer, value = _primary(r.get("checks"))
            tasks.append({"task": r.get("task"), "suite": r.get("suite"), "eval_id": r.get("eval_id"), "log": r.get("log"),
                          "log_name": (r.get("log") or "").rsplit("/", 1)[-1], "samples": r.get("samples"),
                          "status": r.get("status"), "checks": r.get("checks") or [], "scorer": scorer, "value": value,
                          "seconds": (h or {}).get("seconds"), "metrics": (h or {}).get("metrics")})
        samples = sum(int(t["samples"] or 0) for t in tasks)
        cost = _total(doc.get("cost_usd"))
        return {"alias": ref.alias, "run_id": ref.run_id, "evidence": ref.uri + "evidence.json", "subject": doc.get("subject"),
                "cloud": doc.get("cloud") or self.model_cloud(doc.get("model")),
                "model": doc.get("model"), "when": doc.get("when"), "status": doc.get("status") or "no evidence.json",
                "evaluation_type": doc.get("evaluation_type"), "trigger": doc.get("trigger"), "why": doc.get("why"),
                "cost_usd": cost, "cost_parts": doc.get("cost_usd"), "samples": samples,
                "cost_per_1000": round(cost / samples * 1000, 4) if cost is not None and samples else None,
                "tasks": tasks, "judge": doc.get("judge"), "guardrail": doc.get("guardrail"),
                "gateway_version": doc.get("gateway_version"), "litellm_version": doc.get("litellm_version"),
                "inspect_version": doc.get("inspect_version"), "keys": doc.get("keys"), "commit": doc.get("commit"),
                "suite_digest": doc.get("suite_digest"), "only_tasks": doc.get("tasks")}

    def runs(self, page=1, per_page=50, subject=None, status=None, cloud=None):
        pairs = self.evidence()
        settings = self.settings()

        def where(doc):
            return (doc or {}).get("cloud") or self.model_cloud((doc or {}).get("model"), settings)
        clouds = sorted({c for c in (where(d) for _, d in pairs) if c})
        if cloud:
            pairs = [(r, d) for r, d in pairs if where(d) == cloud]
        if subject:
            pairs = [(r, d) for r, d in pairs if (d or {}).get("subject") == subject or r.alias == subject]
        if status:
            pairs = [(r, d) for r, d in pairs if ((d or {}).get("status") or "no evidence.json") == status]
        total = len(pairs)
        page = max(1, int(page))
        chunk = pairs[(page - 1) * per_page: page * per_page]
        self._all(self.header, [r["log"] for _, d in chunk for r in (d or {}).get("runs") or [] if r.get("log")])
        return {"total": total, "page": page, "per_page": per_page, "pages": max(1, -(-total // per_page)), "clouds": clouds,
                "runs": [self._run_rows(r, d, with_headers=True) for r, d in chunk]}

    def run(self, eval_id):
        """The gate run holding this eval id (a task's Inspect eval), with its samples (ids only: no words here)."""
        for ref, doc in self.evidence():
            for r in (doc or {}).get("runs") or []:
                if r.get("eval_id") == eval_id:
                    row = self._run_rows(ref, doc, with_headers=True)
                    task = next(t for t in row["tasks"] if t["eval_id"] == eval_id)
                    return {"run": row, "task": task, "header": self.header(r.get("log")) if r.get("log") else None,
                            "samples": self.sample_list(r.get("log"), eval_id)}
        return None

    def sample_list(self, uri, eval_id):
        if not uri:
            return []
        key = ("samples", uri)
        with self._lock:
            if key in self._headers:
                return self._headers[key]
        try:
            from inspect_ai.log import read_eval_log_sample_summaries

            out = [{"id": s.id, "epoch": s.epoch, "uuid": s.uuid, "task": correlation_id(eval_id, s.uuid),
                    "scores": {k: str(v.value) for k, v in (s.scores or {}).items()}, "error": bool(s.error)}
                   for s in read_eval_log_sample_summaries(str(self._local(uri)))]
        except Exception:
            out = []
        with self._lock:
            return self._headers.put(key, out)

    # ---- the cost sink --------------------------------------------------------------------------------------------------
    def since(self, days=None):
        return (self.now() - datetime.timedelta(days=days or self.days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def usage(self, team=None, task_prefix=None, since=None):
        """{"rows": [...], "truncated": bool, "error": str or None}."""
        if self.sink is None:
            return {"rows": [], "truncated": False, "error": "no cost sink is set"}

        def read():
            try:
                rows = list(self.sink.query(team=team, task_prefix=task_prefix, since=since or self.since()))
                return {"rows": rows, "truncated": bool(self.sink.limit) and len(rows) >= int(self.sink.limit), "error": None}
            except Exception as e:
                return {"rows": [], "truncated": False, "error": f"the cost sink could not be read ({type(e).__name__})"}
        return self._cached(("usage", team, task_prefix, since), read)

    def summed(self, kind, team=None, prefixes=None):
        """The cost sink's own sums (aggregate, since 1.1.4), or None when it has none: then the pages add up the records
        themselves, as before. {"rows": [...], "error": str or None}."""
        if self.sink is None or not getattr(self.sink, "can_aggregate", False):
            return None
        key = ("summed", kind, team, tuple(sorted(prefixes)) if prefixes is not None else None)

        def read():
            try:
                return {"rows": self.sink.aggregate(kind, team=team, since=self.since(), prefixes=prefixes), "error": None}
            except Exception as e:
                return {"rows": [], "error": f"the cost sink could not be read ({type(e).__name__})"}
        return self._cached(key, read)

    # ---- approvals ------------------------------------------------------------------------------------------------------
    def approvals(self):
        s = self.settings()
        cat = self.catalogue()
        h = self.history()
        pending = [m for m in cat["models"] if m["status"] == "candidate" or m["state"] in ("stale", "rejected", "pending")]
        approved = []
        if s is not None:
            for m in cat["models"]:
                if m["state"] == "approved" and m["suites"]:
                    found = self._summaries(s, ev.summary_dir(m["model"]))
                    digest = s.digest(m["model"])
                    ok = [dict(v, path=p) for p, v, _ in found if v.get("status") == "passed" and v.get("suite_digest") == digest
                          and v.get("model") == m["model"]]
                    approved.append({**m, "evidence_summary": ok[-1] if ok else None})
        events = []
        for c in h.get("commits") or []:
            for ch in c.get("changes") or []:
                events.append({**ch, "sha": c["sha"], "when": c["when"], "author": c["author"], "message": c["subject"],
                               "pr": c.get("pr")})
        return {"pending": pending, "approved": approved, "events": events, "history_why": h.get("why"),
                "head": h.get("head")}

    # ---- the guardrail scorecard ----------------------------------------------------------------------------------------
    def _team_of(self, subject, eval_team):
        if subject and "/" in subject:
            return subject.split("/", 1)[0]
        return eval_team or "platform"

    def scorecard(self):
        """{team: {"points": [{when, subject, run_id, eval_id, attacks_stopped, false_refusals, caught_by_gateway,
        refused_by_model, rule_set}], "latest": point, "refusals": {filter: count}, "prompt_injection": {value: calls},
        "injection_unchecked": calls}} from the scorecard's .eval logs and the usage records (last `days`)."""
        s = self.settings()
        eval_team = s.eval_team if s else None
        teams = {}
        for ref, doc in self.evidence():
            for r in (doc or {}).get("runs") or []:
                if str(r.get("task") or "").split("@")[0] != SCORECARD:
                    continue
                h = self.header(r.get("log")) if r.get("log") else None
                metrics = {}
                for vals in ((h or {}).get("metrics") or {}).values():
                    metrics.update({k: v for k, v in vals.items() if v is not None})
                for c in r.get("checks") or []:
                    metrics.setdefault(c.get("scorer"), c.get("value"))
                team = self._team_of(doc.get("subject"), eval_team)
                teams.setdefault(team, {"points": [], "refusals": {}})["points"].append({
                    "when": doc.get("when"), "subject": doc.get("subject"), "run_id": ref.run_id, "alias": ref.alias,
                    "eval_id": r.get("eval_id"), "status": doc.get("status"),
                    "rule_set": (doc.get("guardrail") or {}).get("rule_set"),
                    "adapter": (doc.get("guardrail") or {}).get("adapter"),
                    **{k: metrics.get(k) for k in ("attacks_stopped", "false_refusals", "caught_by_gateway",
                                                    "refused_by_model", "gateway_refused")}})
        summed = self.summed("refusals")
        if summed is not None:  # added up by the cost sink (a small answer, whatever the number of records)
            usage = {"error": summed["error"], "truncated": False}
            for row in summed["rows"]:
                t = teams.setdefault(row.get("team") or "unknown", {"points": [], "refusals": {}})
                t["refusals"][row["filter"]] = t["refusals"].get(row["filter"], 0) + int(row["calls"])
        else:
            usage = self.usage()
            for row in usage["rows"]:
                fs = row.get("filters") or []
                if row.get("ok") is False and (fs or str(row.get("error_code")) == "503"):
                    t = teams.setdefault(row.get("team") or "unknown", {"points": [], "refusals": {}})
                    for f in fs or ["guardrail_unavailable"]:
                        t["refusals"][f] = t["refusals"].get(f, 0) + 1
        for team, counts in self.prompt_injection().items():
            teams.setdefault(team, {"points": [], "refusals": {}})["prompt_injection"] = counts
        for t in teams.values():
            t["points"].sort(key=lambda p: p.get("when") or "")
            t["latest"] = t["points"][-1] if t["points"] else None
            t.setdefault("prompt_injection", {})
            t["injection_unchecked"] = int(t["prompt_injection"].get("off") or 0)
        return {"teams": dict(sorted(teams.items())), "usage_error": usage["error"], "truncated": usage["truncated"],
                "days": self.days}

    def prompt_injection(self):
        """{team: {"off" | classifier model: calls}} from the usage records of the last `days` (since 1.1.5: the open
        edition's door writes `prompt_injection` in every record). A sink that cannot add it up (BigQuery, whose records
        never carry it) gives nothing; one with no sums at all is read record by record."""
        out = {}
        summed = self.summed("prompt_injection")
        if summed is not None:
            rows = [] if summed["error"] else summed["rows"]
        else:
            rows = [{"team": r.get("team"), "value": r.get("prompt_injection"), "calls": 1}
                    for r in self.usage()["rows"] if r.get("prompt_injection")]
        for r in rows:
            t = out.setdefault(r.get("team") or "unknown", {})
            t[str(r.get("value"))] = t.get(str(r.get("value")), 0) + int(r.get("calls") or 0)
        return out

    # ---- quality per pound ----------------------------------------------------------------------------------------------
    def quality_per_pound(self):
        """Per subject, its newest verdict (passed or failed): the score it is judged on, and the cost per 1,000 samples,
        from the evidence (Inspect's figure) and from the cost sink (the gateway's own records of those samples)."""
        s = self.settings()
        newest = {}
        for ref, doc in self.evidence():
            if not doc or doc.get("status") not in ev.VERDICTS or doc.get("tasks"):
                continue
            if doc.get("subject") not in newest:
                newest[doc["subject"]] = (ref, doc)
        wanted = sorted({str(r.get("eval_id") or "")[:22] for _, d in newest.values() for r in (d.get("runs") or [])} - {""})
        summed = self.summed("by_task_prefix", team=s.eval_team if s else None, prefixes=wanted)
        by_prefix = {}
        if summed is not None:  # added up by the cost sink, only for the runs shown
            usage = {"error": summed["error"], "truncated": False, "rows": []}
            for row in summed["rows"]:
                by_prefix[row["prefix"]] = {"cost": float(row["cost_usd"]), "calls": int(row["calls"]),
                                            "unknown": int(row["unknown"]), "clouds": set(row.get("clouds") or [])}
        else:
            usage = self.usage(team=s.eval_team if s else None)
        for row in usage["rows"]:
            prefix = str(row.get("task") or "").split(".", 1)[0]
            if prefix:
                b = by_prefix.setdefault(prefix, {"cost": 0.0, "calls": 0, "unknown": 0, "clouds": set()})
                b["calls"] += 1
                if row.get("cloud"):
                    b["clouds"].add(row["cloud"])
                if row.get("cost_usd") is None or row.get("usage_known") is False:
                    b["unknown"] += 1
                else:
                    b["cost"] += float(row.get("cost_usd") or 0)
        on_model = {}  # catalogue model -> the teams with an alias on it (the eval team's own aliases left out)
        for m in (self.catalogue()["models"] if s is not None else []):
            names = sorted({u.split("/", 1)[0] for u in m["teams"]} - {s.eval_team})
            on_model[m["model"]] = names
        rows = []
        for subject, (ref, doc) in sorted(newest.items()):
            row = self._run_rows(ref, doc, with_headers=False)
            scorer, value = None, None
            for t in row["tasks"]:
                scorer, value = t["scorer"], t["value"]
                if value is not None:
                    break
            gw = {"cost": 0.0, "calls": 0, "unknown": 0}
            gw_clouds = set()
            for t in row["tasks"]:
                b = by_prefix.get(str(t["eval_id"] or "")[:22])
                if b:
                    for k in gw:
                        gw[k] += b[k]
                    gw_clouds |= b["clouds"]
            if "/" in subject:  # a team's own suite: that team
                team, teams = subject.split("/", 1)[0], [subject.split("/", 1)[0]]
            else:  # a catalogue model's verdict holds for every team on it: the teams using it, else all teams
                teams = on_model.get(subject, [])
                team = ", ".join(teams) if teams else "all teams"
            rows.append({"subject": subject, "team": team, "teams": teams, "model": doc.get("model"), "status": doc.get("status"),
                         "cloud": row["cloud"], "gateway_clouds": sorted(gw_clouds),
                         "when": doc.get("when"), "scorer": scorer, "value": value, "samples": row["samples"],
                         "cost_usd": row["cost_usd"], "cost_per_1000": row["cost_per_1000"],
                         "gateway_cost_usd": round(gw["cost"], 6) if gw["calls"] else None, "gateway_calls": gw["calls"],
                         "gateway_unknown": gw["unknown"],
                         "gateway_per_1000": round(gw["cost"] / row["samples"] * 1000, 4) if gw["calls"] and row["samples"] else None,
                         "run_id": ref.run_id, "alias": ref.alias})
        return {"rows": rows, "usage_error": usage["error"], "truncated": usage["truncated"]}

    # ---- retirement watch -----------------------------------------------------------------------------------------------
    def retirements(self, days=90):
        s = self.settings()
        if s is None:
            return {"models": []}
        cat = {m["model"]: m for m in self.catalogue()["models"]}
        today = self.now().date()
        out = []
        for m, row in cat.items():
            review = row.get("review_by")
            try:
                when = datetime.date.fromisoformat(str(review)) if review else None
            except ValueError:
                when = None
            if when is None and row["status"] != "retiring" and not row.get("replaced_by"):
                continue
            left = (when - today).days if when else None
            if left is not None and left > days and row["status"] != "retiring" and not row.get("replaced_by"):
                continue
            new = row.get("replaced_by")
            replacement = cat.get(new) if new else None
            team_tests = []
            for user in row["teams"]:
                team, alias = user.split("/", 1)
                found = [v for _, v, _ in self._summaries(s, ev.summary_dir(team=team, alias=alias)) if v.get("model") == new]
                if new:
                    team_tests.append({"team_model": user, "latest": found[-1] if found else None})
            out.append({"model": m, "status": row["status"], "review_by": review, "days_left": left, "teams": row["teams"],
                        "replaced_by": new, "replacement": replacement, "team_tests": team_tests})
        out.sort(key=lambda r: (r["days_left"] is None, r["days_left"] if r["days_left"] is not None else 0))
        return {"models": out, "window": days}

    # ---- the sample trace -----------------------------------------------------------------------------------------------
    def sample(self, eval_id, uuid):
        found = self.run(eval_id)
        if found is None:
            return None
        log = found["task"]["log"]
        try:
            from inspect_ai.log import read_eval_log_sample

            s = read_eval_log_sample(str(self._local(log)), uuid=uuid)
        except Exception:
            return None
        task = correlation_id(eval_id, uuid)

        def text(value):
            if isinstance(value, str):
                return value
            if isinstance(value, list):
                return "\n\n".join(text(getattr(m, "text", None) or getattr(m, "content", "")) for m in value)
            return str(value) if value is not None else ""

        events = [e for e in s.events or [] if getattr(e, "event", None) == "model"]
        when = _parse_time(found["run"]["when"])
        since = (when - datetime.timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ") if when else None
        usage = self.usage(task_prefix=task, since=since)
        calls = [{k: r.get(k) for k in ("_at", "team", "key", "name", "model", "ok", "input_tokens", "output_tokens",
                                        "cost_usd", "seconds", "error", "error_code", "filters", "usage_known", "door", "cloud")}
                 for r in usage["rows"] if r.get("task") == task]
        known = [c["cost_usd"] for c in calls if c.get("cost_usd") is not None]
        return {"run": found["run"], "eval_id": eval_id, "uuid": uuid, "task": task, "id": s.id, "epoch": s.epoch,
                "input": text(s.input), "target": text(s.target), "answer": s.output.completion if s.output else "",
                "scores": {k: {"value": str(v.value), "explanation": v.explanation} for k, v in (s.scores or {}).items()},
                "model_calls": len(events), "calls": calls, "cost_usd": round(sum(known), 6) if known else None,
                "seconds": round(sum(float(c.get("seconds") or 0) for c in calls), 3),
                "refused": [c for c in calls if c.get("filters") or str(c.get("error_code")) in ("400", "503")],
                "usage_error": usage["error"]}

    # ---- adapters -------------------------------------------------------------------------------------------------------
    def adapters(self):
        from ..core.adapters import KINDS, installed

        files = sorted(self.adapters_dir.glob("*/*/level.yaml")) if self.adapters_dir and self.adapters_dir.is_dir() else []
        rows = []
        for f in files:
            try:
                import yaml

                value = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            except Exception:
                value = {}
            records = value.get("records") or []
            passes = [r for r in records if r.get("result") == "pass" and not r.get("carried_from")]  # real live passes
            rows.append({"kind": f.parent.parent.name, "name": f.parent.name, "level": value.get("level") or "community",
                         "cloud": cloud_of(f.parent.parent.name, f.parent.name) if f.parent.parent.name in KINDS else None,
                         "last_pass": passes[-1] if passes else None, "records": records})
        chosen = (self.catalogue().get("adapters") or {})
        have = {k: sorted(installed(k)) for k in KINDS}
        clouds = {k: {n: cloud_of(k, n) for n in names} for k, names in have.items()}
        kinds = list(KINDS) + sorted({r["kind"] for r in rows} - set(KINDS))
        return {"rows": rows, "chosen": chosen, "installed": have, "installed_clouds": clouds, "kinds": kinds,
                "folder": bool(files)}
