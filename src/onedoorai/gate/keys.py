"""Where the gate's eval keys come from. Never from settings, never written anywhere, never printed.

  env              EVAL_KEY_CANDIDATE, EVAL_KEY_RETEST, EVAL_KEY_JUDGE (a self-hosted runner, or a test)
  secret-manager   the secrets llm-eval-key-<role> in the eval team's project, read with the runner's own identity (the
                   only identity allowed to read them; clouds/gcp/team), through the metadata server; only the roles a run
                   needs (the candidate key for candidates, the retest key for approved models, and the judge's)
  files            (since 1.1.5) the files key store: <KEY_STORE_DIR>/<the eval team's project>/llm-eval-key-<role>,
                   written there by the key step; any key store adapter is read the same way (from_key_store)
"""
import base64
import json
import os

from ..adapters import _google

ROLES = ("candidate", "retest", "judge")


def from_env(environ=None):
    environ = os.environ if environ is None else environ
    return {r: environ.get(f"EVAL_KEY_{r.upper()}") for r in ROLES if environ.get(f"EVAL_KEY_{r.upper()}")}


def from_secret_manager(project, http=None, token=None, endpoint="https://secretmanager.googleapis.com", roles=ROLES):
    call = _google.authed(http or _google.request, token or _google.token)
    out = {}
    for r in roles:
        url = f"{endpoint}/v1/projects/{project}/secrets/llm-eval-key-{r}/versions/latest:access"
        try:
            answer = json.loads(call("GET", url, timeout=10)[1])
            out[r] = base64.b64decode(answer["payload"]["data"]).decode().strip()
        except _google.HttpError as e:  # the status only: never the answer, which could hold a value
            raise RuntimeError(f"the {r} eval key could not be read (secret llm-eval-key-{r}: HTTP {e.code})") from None
    return out


def from_key_store(store, where, roles=ROLES):
    """The eval keys from a key store adapter (onedoorai.core.adapters, kind key_store): llm-eval-key-<role> in `where`."""
    out = {}
    for r in roles:
        try:
            value = store.read(where, f"llm-eval-key-{r}")
        except Exception as e:  # the kind of failure only: never what the store answered
            raise RuntimeError(f"the {r} eval key could not be read (secret llm-eval-key-{r}: {type(e).__name__})") from None
        if not value:
            raise RuntimeError(f"the {r} eval key could not be read (secret llm-eval-key-{r}: not stored)")
        out[r] = value.strip()
    return out
