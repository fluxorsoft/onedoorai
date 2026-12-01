"""The dashboard's screenshots for the README and docs/DASHBOARD.md, from the demo fixture (synthetic data only:
example.com people, example locations, dates relative to the fixture's fixed day, so the pictures do not change from
one run to the next).

    python scripts/dashboard_screenshots.py --server-python <a Python with onedoorai[dashboard] and uvicorn>

The script's own Python needs Playwright with a browser (`pip install playwright pillow && playwright install chromium`,
or `--channel chrome` for an installed Chrome). It starts the fixture dashboard on 127.0.0.1 (no cloud, no network:
pretend storage and a pretend cost sink), takes each page in a 1,440 x 900 window, light theme, device scale 2, and one
phone view, and writes optimised PNGs to docs/images/dashboard/ (256 colours with Pillow; each under about 300 KB).
Run it again after any change to the dashboard's look.
"""
import argparse
import datetime
import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "images" / "dashboard"
USER = "platform.lead@example.com"
CONTACT = "The AI platform team: ai-platform@example.com"


def serve(port):
    """The fixture dashboard (run in the server's Python)."""
    import tempfile

    sys.path.insert(0, str(ROOT / "tests"))
    import dashboard_fixture as fx
    import uvicorn
    from onedoorai.dashboard import auth
    from onedoorai.dashboard.app import create_app
    from onedoorai.dashboard.data import Data

    d = Path(tempfile.mkdtemp(prefix="onedoorai-shots-"))
    settings = fx.settings(d, today=fx.TODAY)
    store = fx.gcs_store()  # the example bucket: gs://your-evidence-bucket/...
    made = fx.runs(store, count=8)
    noon = datetime.datetime.combine(fx.TODAY, datetime.time(12, 0), tzinfo=datetime.timezone.utc)
    data = Data(settings, store=store, sink=fx.postgres(fx.usage_rows(made)), adapters_dir=fx.ROOT / "adapters",
                cache_dir=d / "cache", now=lambda: noon)
    (d / "made.txt").write_text(f"{made[0][2]} {made[0][3][1]}\n", encoding="utf-8")
    print(d / "made.txt", flush=True)
    app = create_app(data, auth.make("proxy", host="127.0.0.1", proxy_from="127.0.0.1"), gbp_per_usd=0.79,
                     help_contact=CONTACT)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def shoot(base, made, channel):
    from playwright.sync_api import sync_playwright

    eval_id, uuid = made
    pages = [("catalogue", "/"), ("run", f"/runs/{eval_id}"), ("runs", "/runs"), ("approvals", "/approvals"),
             ("guardrails", "/guardrails"), ("quality", "/quality"), ("sample", f"/samples/{eval_id}/{uuid}"),
             ("adapters", "/adapters"), ("help", "/help#lifecycle")]
    OUT.mkdir(parents=True, exist_ok=True)
    written = []
    with sync_playwright() as p:
        browser = p.chromium.launch(**({"channel": channel} if channel else {}))
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=2, color_scheme="light",
                                  extra_http_headers={"X-Forwarded-Email": USER})
        page = ctx.new_page()
        for name, path in pages:
            page.goto(base + path, wait_until="networkidle")
            page.evaluate("document.fonts.ready")
            target = OUT / f"{name}.png"
            page.screenshot(path=str(target))
            written.append(target)
        ctx.close()
        phone = browser.new_context(viewport={"width": 375, "height": 812}, device_scale_factor=2, color_scheme="light",
                                    is_mobile=True, has_touch=True, extra_http_headers={"X-Forwarded-Email": USER})
        page = phone.new_page()
        page.goto(base + "/runs", wait_until="networkidle")
        page.evaluate("document.fonts.ready")
        page.screenshot(path=str(OUT / "phone-runs.png"))
        page.locator("#menu").click()
        page.screenshot(path=str(OUT / "phone-menu.png"))
        written += [OUT / "phone-runs.png", OUT / "phone-menu.png"]
        phone.close()
        browser.close()
    return written


def optimise(files):
    try:
        from PIL import Image
    except ImportError:
        print("Pillow is not installed: the PNGs are left as Chrome wrote them", file=sys.stderr)
        return
    for f in files:
        with Image.open(f) as im:
            small = im.convert("RGB").quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
            small.save(f, optimize=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--server-python", default=sys.executable, help="a Python with onedoorai[dashboard] and uvicorn")
    ap.add_argument("--port", type=int, default=8767)
    ap.add_argument("--channel", default=None, help="a browser channel (chrome, msedge); default Playwright's Chromium")
    ap.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.serve:
        return serve(a.port)
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "CLOUDSDK_CONFIG": str(ROOT / ".dashboard" / "no-gcloud"),
           "GCE_METADATA_HOST": "127.0.0.1:9", "GCE_METADATA_IP": "127.0.0.1:9", "NO_GCE_CHECK": "True"}
    server = subprocess.Popen([a.server_python, __file__, "--serve", "--port", str(a.port)], env=env,
                              stdout=subprocess.PIPE, text=True)
    try:
        made_file = Path(server.stdout.readline().strip())
        base = f"http://127.0.0.1:{a.port}"
        for _ in range(120):
            try:
                urllib.request.urlopen(base + "/healthz", timeout=2)
                break
            except OSError:
                time.sleep(0.5)
        files = shoot(base, made_file.read_text(encoding="utf-8").split(), a.channel)
        optimise(files)
        for f in files:
            print(f"{f.relative_to(ROOT)}  {f.stat().st_size // 1024} KB")
        too_big = [f.name for f in files if f.stat().st_size > 300 * 1024]
        if too_big:
            print(f"over 300 KB: {', '.join(too_big)}", file=sys.stderr)
            return 1
        return 0
    finally:
        server.terminate()
        server.wait(timeout=10)


if __name__ == "__main__":
    sys.exit(main())
