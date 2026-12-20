"""The dashboard's web app: server-rendered pages and a small JSON API, all GET, all read-only.

Every request but /healthz passes the front door's sign-in check (auth.py). Every page and answer carries security
headers; templates escape everything (Jinja2 autoescape); no inline script, so the content security policy allows
scripts from the dashboard itself only (htmx, vendored). Nothing here writes to the gateway, the settings, the evidence
store or the cost sink: the app holds read-only views of the store and the sink (data.ReadOnlyStore, ReadOnlySink), no
LiteLLM key and no master key.

Inspect View: /view/<alias>/<run id>/ serves a static, read-only Inspect View bundle of that run's .eval logs, made with
Inspect's own `bundle_log_dir` in the dashboard's cache folder (the store is only read). It has no server and so no Host
header check; it is behind the same sign-in as the pages. A bundle carries Inspect's own content security policy.
"""
import json
import math
import mimetypes
import shutil
import sys
import threading
from pathlib import Path

from .. import __version__
from .auth import Refused

HERE = Path(__file__).parent
mimetypes.add_type("font/woff2", ".woff2")  # the vendored fonts (not in every platform's table)
PAGE_CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; "
            "font-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
VIEW_CSP = "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"  # with the bundle's own policy (a meta tag)
HEADERS = {"X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer",
           "Cross-Origin-Opener-Policy": "same-origin", "Cross-Origin-Resource-Policy": "same-origin",
           "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
           "Strict-Transport-Security": "max-age=31536000"}


class Bundles:
    """Inspect View bundles of single runs, made on first use in the cache folder; the newest `keep` are kept."""

    def __init__(self, data, keep=10):
        self.data, self.keep = data, keep
        self.root = data.cache_dir / "view"
        self._lock = threading.Lock()
        self._order = []

    def path(self, alias, run_id):
        refs = {(r.alias, r.run_id): r for r in self.data.refs()}
        ref = refs.get((alias, run_id))
        if ref is None:
            return None
        out = self.root / f"{alias}__{run_id}"
        with self._lock:
            if not (out / "index.html").is_file():
                doc = self.data.doc(ref) or {}
                logs = [r.get("log") for r in doc.get("runs") or [] if r.get("log")]
                if not logs:
                    return None
                src = self.data.cache_dir / "viewsrc" / f"{alias}__{run_id}"
                shutil.rmtree(src, ignore_errors=True)
                src.mkdir(parents=True)
                for uri in logs:
                    name = uri.rsplit("/", 1)[-1]
                    if name.endswith(".eval") and "/" not in name and ".." not in name:
                        shutil.copyfile(self.data._local(uri), src / name)
                from inspect_ai.log import bundle_log_dir

                shutil.rmtree(out, ignore_errors=True)
                bundle_log_dir(str(src), str(out), overwrite=True)
                shutil.rmtree(src, ignore_errors=True)
            if out.name in self._order:
                self._order.remove(out.name)
            self._order.append(out.name)
            while len(self._order) > self.keep:
                shutil.rmtree(self.root / self._order.pop(0), ignore_errors=True)
        return out


def create_app(data, auth, *, title="OneDoorAI dashboard", gbp_per_usd=None, view=True, help_contact=None):
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
    from jinja2 import Environment, FileSystemLoader, select_autoescape

    app = FastAPI(title=title, docs_url=None, redoc_url=None, openapi_url=None)
    env = Environment(loader=FileSystemLoader(str(HERE / "templates")), autoescape=select_autoescape(["html"]))
    # 1.1.9: the open edition runs on any machine; its records say cloud "vm" (the contract), shown as "open"
    env.filters["cloud_label"] = lambda v: {"vm": "open"}.get(v, v)
    env.filters["usd"] = lambda v: "unknown" if v is None else f"${v:,.4f}"
    env.filters["gbp"] = lambda v: "" if v is None or not gbp_per_usd else f"£{v * gbp_per_usd:,.4f}"
    env.filters["num"] = lambda v, n=3: "-" if v is None else (f"{v:.{n}f}" if isinstance(v, float) else str(v))
    env.filters["short"] = lambda v, n=12: "" if v is None else str(v)[:n]
    env.filters["spark"] = _spark
    env.filters["grade"] = _grade
    env.filters["when"] = _when
    env.globals.update(version=__version__, title=title, gbp=bool(gbp_per_usd), view=view)
    bundles = Bundles(data)
    app.state.data, app.state.auth = data, auth

    @app.middleware("http")
    async def front_door(request: Request, call_next):
        if request.url.path != "/healthz":
            try:
                request.state.user = auth.who(request.headers, request.client.host if request.client else None)
            except Refused as e:
                response = PlainTextResponse(e.why, status_code=e.status)
                return _secure(response, request)
        response = await call_next(request)
        return _secure(response, request)

    def _secure(response, request):
        for k, v in HEADERS.items():
            response.headers.setdefault(k, v)
        response.headers["Content-Security-Policy"] = VIEW_CSP if request.url.path.startswith("/view/") else PAGE_CSP
        if not request.url.path.startswith(("/static/", "/view/")):
            response.headers["Cache-Control"] = "no-store"
        return response

    def page(request, template, **values):
        nav = [("/", "Catalogue"), ("/runs", "Eval runs"), ("/approvals", "Approvals"), ("/guardrails", "Guardrails"),
               ("/quality", "Quality per pound"), ("/retirements", "Retirement watch"), ("/adapters", "Adapters"),
               ("/help", "Help")]
        html = env.get_template(template).render(request=request, user=getattr(request.state, "user", None), nav=nav,
                                             path=request.url.path, **values)
        return HTMLResponse(html)

    def api(value):
        # NaN and infinity are not JSON: an eval's stderr over one sample is NaN (live test 3 on AWS: /api/runs was a 500)
        return JSONResponse(_finite(json.loads(json.dumps(value, default=str))))

    # ---- pages ------------------------------------------------------------------------------------------------------------
    @app.get("/healthz")
    def healthz():
        return {"ok": True, "version": __version__}

    @app.get("/", response_class=HTMLResponse)
    def catalogue_page(request: Request):
        return page(request, "catalogue.html", c=data.catalogue())

    @app.get("/models/{name:path}", response_class=HTMLResponse)
    def model_page(request: Request, name: str):
        m = data.model(name)
        if m is None:
            raise HTTPException(404, "no such model or team model")
        return page(request, "model.html", m=m, name=name)

    @app.get("/runs", response_class=HTMLResponse)
    def runs_page(request: Request, page_no: int = 1, subject: str = None, status: str = None, cloud: str = None):
        r = data.runs(page_no, subject=subject, status=status, cloud=cloud)
        name = "runs_rows.html" if request.headers.get("hx-request") == "true" else "runs.html"
        return page(request, name, r=r, subject=subject or "", status=status or "", cloud=cloud or "")

    @app.get("/runs/{eval_id}", response_class=HTMLResponse)
    def run_page(request: Request, eval_id: str):
        r = data.run(eval_id)
        if r is None:
            raise HTTPException(404, "no such eval")
        return page(request, "run.html", r=r)

    @app.get("/approvals", response_class=HTMLResponse)
    def approvals_page(request: Request):
        return page(request, "approvals.html", a=data.approvals())

    @app.get("/guardrails", response_class=HTMLResponse)
    def guardrails_page(request: Request):
        return page(request, "guardrails.html", g=data.scorecard())

    @app.get("/quality", response_class=HTMLResponse)
    def quality_page(request: Request):
        return page(request, "quality.html", q=data.quality_per_pound())

    @app.get("/retirements", response_class=HTMLResponse)
    def retirements_page(request: Request):
        return page(request, "retirements.html", r=data.retirements())

    @app.get("/samples/{eval_id}/{uuid}", response_class=HTMLResponse)
    def sample_page(request: Request, eval_id: str, uuid: str):
        s = data.sample(eval_id, uuid)
        if s is None:
            raise HTTPException(404, "no such sample")
        return page(request, "sample.html", s=s)

    @app.get("/help", response_class=HTMLResponse)
    def help_page(request: Request):
        """Plain-words help for someone new to OneDoorAI, LiteLLM, Inspect and evals: a fixed page (nothing read)."""
        return page(request, "help.html", contact=help_contact)

    @app.get("/adapters", response_class=HTMLResponse)
    def adapters_page(request: Request):
        return page(request, "adapters.html", a=data.adapters())

    @app.api_route("/static/{name}", methods=["GET", "HEAD"])
    def static(name: str):
        path = HERE / "static" / name
        if "/" in name or "\\" in name or name.startswith(".") or not path.is_file():
            raise HTTPException(404)
        return FileResponse(path, media_type=mimetypes.guess_type(name)[0] or "application/octet-stream")

    @app.api_route("/view/{alias}/{run_id}/{rest:path}", methods=["GET", "HEAD"])
    def inspect_view(alias: str, run_id: str, rest: str = ""):
        if not view:
            raise HTTPException(404, "Inspect View is off: download the .eval file and open it with `inspect view`")
        try:
            root = bundles.path(alias, run_id)
        except Exception as e:  # said in the log (the type only: no path or word of a sample)
            print(json.dumps({"message": "dashboard: the Inspect View bundle could not be made", "severity": "ERROR",
                              "alias": alias, "run_id": run_id, "error": type(e).__name__}), file=sys.stderr, flush=True)
            raise HTTPException(503, "the Inspect View bundle could not be made") from None
        if root is None:
            raise HTTPException(404, "no such run, or no .eval logs in it")
        target = (root / (rest or "index.html")).resolve()
        if root.resolve() not in target.parents or not target.is_file():
            raise HTTPException(404)
        return FileResponse(target, media_type=mimetypes.guess_type(target.name)[0] or "application/octet-stream")

    @app.api_route("/logs/{alias}/{run_id}/{name}", methods=["GET", "HEAD"])
    def eval_file(alias: str, run_id: str, name: str):
        """The .eval file itself, to open with `inspect view` (read from the store; the store is not changed)."""
        refs = {(r.alias, r.run_id): r for r in data.refs()}
        ref = refs.get((alias, run_id))
        logs = [r.get("log") for r in (data.doc(ref) or {}).get("runs") or []] if ref else []
        uri = next((u for u in logs if u and u.rsplit("/", 1)[-1] == name), None)
        if uri is None:
            raise HTTPException(404)
        return FileResponse(data._local(uri), media_type="application/octet-stream", filename=name)

    # ---- the JSON API -----------------------------------------------------------------------------------------------------
    @app.get("/api/catalogue")
    def api_catalogue():
        return api(data.catalogue())

    @app.get("/api/models/{name:path}")
    def api_model(name: str):
        m = data.model(name)
        if m is None:
            raise HTTPException(404, "no such model or team model")
        return api(m)

    @app.get("/api/runs")
    def api_runs(page_no: int = 1, per_page: int = 50, subject: str = None, status: str = None, cloud: str = None):
        return api(data.runs(page_no, min(max(per_page, 1), 500), subject=subject, status=status, cloud=cloud))

    @app.get("/api/runs/{eval_id}")
    def api_run(eval_id: str):
        r = data.run(eval_id)
        if r is None:
            raise HTTPException(404, "no such eval")
        return api(r)

    @app.get("/api/approvals")
    def api_approvals():
        return api(data.approvals())

    @app.get("/api/guardrails")
    def api_guardrails():
        return api(data.scorecard())

    @app.get("/api/guardrails/{team}")
    def api_guardrails_team(team: str):
        g = data.scorecard()
        if team not in g["teams"]:
            raise HTTPException(404, "no scorecard for this team")
        return api({"team": team, **g["teams"][team], "days": g["days"]})

    @app.get("/api/quality-per-pound")
    def api_quality():
        return api(data.quality_per_pound())

    @app.get("/api/retirements")
    def api_retirements():
        return api(data.retirements())

    @app.get("/api/samples/{eval_id}/{uuid}")
    def api_sample(eval_id: str, uuid: str):
        s = data.sample(eval_id, uuid)
        if s is None:
            raise HTTPException(404, "no such sample")
        return api(s)

    @app.get("/api/evidence/{alias}")
    def api_evidence(alias: str):
        return api({"alias": alias, "runs": data.evidence_for(alias)})

    @app.get("/api/adapters")
    def api_adapters():
        return api(data.adapters())

    return app


def _finite(value):
    """The value with every NaN or infinite float as None (null), as JSON allows."""
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {k: _finite(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_finite(v) for v in value]
    return value


GRADES = {"C": "correct", "I": "incorrect", "P": "partial", "N": "no answer"}  # Inspect's letter scores


def _grade(value):
    """A sample's score in words with Inspect's letter kept: "correct (C)"; any other value as it is."""
    v = str(value) if value is not None else ""
    return f"{GRADES[v]} ({v})" if v in GRADES else v


def _when(value):
    """A time as every page shows it: "2026-11-20 16:00 UTC" (ISO times with an offset are turned to UTC)."""
    if not value:
        return ""
    import datetime

    try:
        t = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return str(value)
    if t.tzinfo is not None:
        t = t.astimezone(datetime.timezone.utc)
    return t.strftime("%Y-%m-%d %H:%M UTC")


def _spark(points, key, width=160, height=28):
    """An SVG polyline's points for values between 0 and 1 (numbers only; nothing from a log is put in the picture)."""
    values = [p.get(key) for p in points or [] if isinstance(p.get(key), (int, float))]
    if not values:
        return ""
    if len(values) == 1:
        values = values * 2
    step = width / (len(values) - 1)
    return " ".join(f"{i * step:.1f},{height - 2 - max(0.0, min(1.0, float(v))) * (height - 4):.1f}" for i, v in enumerate(values))
