"""onedoorai login and onedoorai run (1.1.6, D2): your own key from the key desk, through your identity provider.

  onedoorai login [--team orders] [--settings login.json] [--device]
  onedoorai run [--team orders] -- <tool> [arguments]

`login` signs you in through the browser (authorisation code with PKCE, a redirect to 127.0.0.1 only), asks the key
desk for your own key, and stores it in your operating system's keychain (Windows Credential Manager, macOS Keychain,
Secret Service on Linux; with `pip install onedoorai[login]`), or, where there is none, in a file only you can read. It
never prints the key and never puts it on a command line, so it is never in your shell history. It keeps no OAuth token.

`run` starts a tool with your key in its environment only (LLM_KEY, and OPENAI_API_KEY unless already set): never as an
argument. Tools keep a fixed key; they never refresh OAuth tokens (docs/DEVELOPERS.md).

The login settings come from your platform team (a JSON file, --settings or ONEDOORAI_LOGIN, or the same names as
flags): desk (the key desk's https:// address), issuer, client_id, and as your provider needs, audience (Auth0), scope
(Entra ID: api://.../.default), device_flow. `--device` (the device authorisation grant, for a machine with no browser)
works only when the settings say device_flow: true: device codes can be phished, and many organisations block them.
"""
import base64
import hashlib
import http.server
import json
import os
import secrets
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser

SERVICE = "onedoorai"


# ---- settings ----
def load_settings(path=None, overrides=None):
    data = {}
    path = path or os.environ.get("ONEDOORAI_LOGIN")
    if path:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    data.update({k: v for k, v in (overrides or {}).items() if v is not None})
    for need in ("desk", "issuer", "client_id"):
        if not data.get(need):
            raise SystemExit(f"login needs {need}: in the settings file your platform team gives you, or --{need.replace('_', '-')}")
    for url in ("desk", "issuer"):
        if not str(data[url]).startswith("https://") and not _loopback(data[url]):
            raise SystemExit(f"{url} must be an https:// address")
    return data


def _loopback(url):
    return urllib.parse.urlparse(str(url)).hostname in ("127.0.0.1", "localhost", "::1")


def _get_json(url, data=None, headers=None):
    body = urllib.parse.urlencode(data).encode() if isinstance(data, dict) else data
    r = urllib.request.Request(url, data=body, headers={"Accept": "application/json", **(headers or {})})
    with urllib.request.urlopen(r, timeout=30) as a:
        return json.load(a)


# ---- PKCE (RFC 7636) ----
def pkce_pair():
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def authorize_url(endpoint, settings, redirect_uri, challenge, state):
    q = {"response_type": "code", "client_id": settings["client_id"], "redirect_uri": redirect_uri,
         "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
         "scope": settings.get("scope") or "openid email profile"}
    if settings.get("audience"):
        q["audience"] = settings["audience"]
    return endpoint + ("&" if "?" in endpoint else "?") + urllib.parse.urlencode(q)


class _Callback(http.server.BaseHTTPRequestHandler):
    result = None

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path != "/callback":  # a browser's other requests (a favicon) are not the answer
            self.send_response(404)
            self.end_headers()
            return
        type(self).result = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"OneDoorAI: you are signed in. You can close this tab.")

    def log_message(self, *a):  # nothing about the request on the terminal
        pass


def browser_token(settings, discovery, opener=webbrowser.open, wait=300):
    """The access token through the browser: PKCE S256, state checked, redirect to 127.0.0.1 only."""
    _Callback.result = None
    server = http.server.HTTPServer(("127.0.0.1", 0), _Callback)
    redirect = f"http://127.0.0.1:{server.server_address[1]}/callback"
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(24)
    url = authorize_url(discovery["authorization_endpoint"], settings, redirect, challenge, state)
    print("Signing you in through your browser. If it does not open, visit:\n  " + url, file=sys.stderr, flush=True)
    opener(url)
    deadline = time.time() + wait
    while time.time() < deadline and _Callback.result is None:
        server.timeout = max(1, deadline - time.time())
        server.handle_request()
    server.server_close()
    got = _Callback.result or {}
    if got.get("state") != state:
        raise SystemExit("sign-in refused: the answer's state does not match this login")
    if "code" not in got:
        raise SystemExit("sign-in refused: " + got.get("error_description", got.get("error", "no answer")))
    answer = _get_json(discovery["token_endpoint"], {"grant_type": "authorization_code", "code": got["code"],
                                                     "redirect_uri": redirect, "client_id": settings["client_id"],
                                                     "code_verifier": verifier})
    return answer["access_token"]


def device_token(settings, discovery, sleep=time.sleep):
    """The device authorisation grant (RFC 8628): only when the settings allow it."""
    if settings.get("device_flow") is not True:
        raise SystemExit("--device is not allowed: your platform team has not turned on the device flow "
                         "(device codes can be phished; use the browser sign-in)")
    endpoint = discovery.get("device_authorization_endpoint")
    if not endpoint:
        raise SystemExit("your identity provider offers no device flow")
    q = {"client_id": settings["client_id"], "scope": settings.get("scope") or "openid email profile"}
    if settings.get("audience"):
        q["audience"] = settings["audience"]
    try:
        start = _get_json(endpoint, q)
    except urllib.error.HTTPError as e:  # the provider's client does not allow the device flow (live test 1.1.6, S20)
        try:
            reason = json.loads(e.read() or b"{}").get("error") or f"HTTP {e.code}"
        except ValueError:
            reason = f"HTTP {e.code}"
        raise SystemExit(f"your identity provider refused the device flow for this client: {reason}") from None
    print(f"Visit {start.get('verification_uri_complete') or start['verification_uri']} and enter {start['user_code']}",
          file=sys.stderr, flush=True)
    interval = int(start.get("interval", 5))
    for _ in range(int(start.get("expires_in", 600)) // max(interval, 1)):
        sleep(interval)
        try:
            return _get_json(discovery["token_endpoint"], {"grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                                                           "device_code": start["device_code"],
                                                           "client_id": settings["client_id"]})["access_token"]
        except urllib.error.HTTPError as e:
            reason = json.loads(e.read() or b"{}").get("error")
            if reason == "slow_down":
                interval += 5
            elif reason != "authorization_pending":
                raise SystemExit(f"sign-in refused: {reason}") from None
    raise SystemExit("sign-in timed out")


# ---- where the key is kept ----
def _account(desk, team):
    return f"{desk}|{team or '-'}"


def _file(desk, team):
    base = os.path.join(os.path.expanduser("~"), ".config", "onedoorai", "keys")
    return os.path.join(base, hashlib.sha256(_account(desk, team).encode()).hexdigest()[:32])


def store_key(desk, team, value, keyring_module=None):
    """'keychain' or 'file'. The file is 0600 in a 0700 folder."""
    kr = keyring_module if keyring_module is not None else _keyring()
    if kr is not None:
        try:
            kr.set_password(SERVICE, _account(desk, team), value)
            return "keychain"
        except Exception:
            pass
    path = _file(desk, team)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, stat.S_IRUSR | stat.S_IWUSR)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(value)
    os.chmod(path, 0o600)
    return "file"


def read_key(desk, team, keyring_module=None):
    kr = keyring_module if keyring_module is not None else _keyring()
    if kr is not None:
        try:
            v = kr.get_password(SERVICE, _account(desk, team))
            if v:
                return v
        except Exception:
            pass
    try:
        with open(_file(desk, team), encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def _keyring():
    try:
        import keyring

        return keyring
    except Exception:
        return None


# ---- the commands ----
def login(argv=None, *, get_token=None, ask_desk=None, keyring_module=None):
    import argparse
    p = argparse.ArgumentParser(prog="onedoorai login", description="Your own key from the key desk, kept in your keychain.")
    p.add_argument("--settings", help="the login settings file from your platform team (or ONEDOORAI_LOGIN)")
    p.add_argument("--team", help="your team, if you are in more than one")
    p.add_argument("--device", action="store_true", help="sign in on another device (only if your platform team allows it)")
    for f in ("desk", "issuer", "client-id", "audience", "scope"):
        p.add_argument("--" + f)
    a = p.parse_args(argv)
    s = load_settings(a.settings, {"desk": a.desk, "issuer": a.issuer, "client_id": a.client_id, "audience": a.audience,
                                   "scope": a.scope})
    if get_token is None:
        discovery = _get_json(s["issuer"].rstrip("/") + "/.well-known/openid-configuration")
        token = device_token(s, discovery) if a.device else browser_token(s, discovery)
    else:
        token = get_token(s, a.device)
    body = json.dumps({"team": a.team} if a.team else {}).encode()
    try:
        answer = (ask_desk or _ask_desk)(s["desk"], token, body)
    finally:
        token = None  # no OAuth token is kept
    where = store_key(s["desk"], a.team, answer["key"], keyring_module)
    print(json.dumps({"message": "onedoorai login", "team": answer.get("team"), "member": answer.get("member"),
                      "stored": where}), flush=True)
    return 0


def _ask_desk(desk, token, body):
    r = urllib.request.Request(desk.rstrip("/") + "/keydesk/v1/key", data=body, method="POST",
                               headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(r, timeout=30) as a:
            return json.load(a)
    except urllib.error.HTTPError as e:
        why = json.loads(e.read() or b"{}").get("error", "")
        raise SystemExit(f"the key desk refused: {e.code} {why}") from None


def run(argv=None, *, keyring_module=None, runner=subprocess.call):
    import argparse
    if argv is None:
        argv = sys.argv[1:]
    if "--" not in argv:
        raise SystemExit("usage: onedoorai run [--team T] [--settings F] -- <tool> [arguments]")
    i = argv.index("--")
    p = argparse.ArgumentParser(prog="onedoorai run")
    p.add_argument("--settings")
    p.add_argument("--team")
    p.add_argument("--desk")
    a = p.parse_args(argv[:i])
    command = argv[i + 1:]
    if not command:
        raise SystemExit("name the tool to run after --")
    desk = a.desk or load_settings(a.settings, {}).get("desk")
    key = read_key(desk, a.team, keyring_module)
    if not key:
        raise SystemExit("no key stored: run onedoorai login first")
    env = {**os.environ, "LLM_KEY": key}
    env.setdefault("OPENAI_API_KEY", key)
    return runner(command, env=env)

