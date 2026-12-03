"""onedoorai doctor (1.1.6): checks what the door depends on but does not check on each call.

  onedoorai doctor --settings settings/current

For each vLLM model in the catalogue: GET <endpoint>/v1/models answers, and lists the model's served name. A key is
sent when the model names one (key_env: the variable must be set where doctor runs; its value is never printed). One
JSON line per check; exit 1 when any fails. Nothing is changed. The door itself makes no health call on the request path:
LiteLLM's retries, cooldown and fallbacks handle an endpoint that stops answering.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def _get(url, key=None):
    headers = {"Accept": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=15) as r:
        return json.load(r)


def check_vllm(catalogue, get=None, environ=os.environ):
    """[(model, ok, why)] for each vllm model."""
    get = get or _get
    out = []
    for name, entry in sorted((catalogue.get("models") or {}).items()):
        if entry.get("provider") != "vllm":
            continue
        served = entry.get("served_name") or name
        url = str(entry.get("endpoint") or "").rstrip("/") + "/v1/models"
        key = environ.get(entry["key_env"]) if entry.get("key_env") else None
        if entry.get("key_env") and not key:
            out.append((name, False, f"{entry['key_env']} is not set here"))
            continue
        try:
            listed = [m.get("id") for m in (get(url, key).get("data") or [])]
        except urllib.error.HTTPError as e:
            out.append((name, False, f"{url}: HTTP {e.code}"))
            continue
        except Exception as e:
            out.append((name, False, f"{url}: {type(e).__name__}"))
            continue
        if served in listed:
            out.append((name, True, f"{url} serves {served}"))
        else:
            out.append((name, False, f"{url} does not serve {served} (it serves {', '.join(map(str, listed)) or 'nothing'})"))
    return out


def main(argv=None):
    import yaml

    p = argparse.ArgumentParser(prog="onedoorai doctor", description="Check what the door depends on (vLLM endpoints).")
    p.add_argument("--settings", default=os.environ.get("ONEDOORAI_SETTINGS", "settings/current"))
    a = p.parse_args(argv)
    with open(os.path.join(a.settings, "catalogue.yaml"), encoding="utf-8") as f:
        catalogue = yaml.safe_load(f) or {}
    results = check_vllm(catalogue)
    for model, ok, why in results:
        print(json.dumps({"message": "doctor", "check": "vllm", "model": model, "ok": ok, "why": why}), flush=True)
    if not results:
        print(json.dumps({"message": "doctor", "check": "vllm", "ok": True, "why": "no vllm models"}), flush=True)
    return 0 if all(ok for _, ok, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
