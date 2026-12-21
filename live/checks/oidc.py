"""The OIDC identity adapter (1.1.6, D1 to D3) against a real issuer: the agent path at the door and the key desk.

Run through live/run.py (`--edition open oidc`, or a group such as `authentication`), from the runner's image so the
agents check can reach the admin service. LIVE_AGAINST says which issuer (for example keycloak-26.4).

One settings file, LIVE_OIDC_FILE (JSON, made by the person running the test, never printed):

  {"token_url": "https://idp.example.com/realms/acme/protocol/openid-connect/token",
   "agents": {"agent":     {"id": "...", "secret": "..."},    the agent in the map, the door's audience
              "outsider":  {...},                             a client of the same issuer, not in the agents' map (S2)
              "wrong_aud": {...},                             a client whose token has the key desk's audience (S3)
              "short":     {...},                             access token lifespan 60 s (S4: waited out)
              "long":      {...}},                            access token lifespan 2 hours (S5)
   "persons": {"client": {"id": "...", "secret": "..."},       a test-only client with direct access grants
               "member":     {"username": "...", "password": "..."},    a key desk member, verified email
               "unverified": {...},                                     a member's email, not verified (S7)
               "outsider":   {...}}}                                    signs in, is no member (403)

Optional, for issuers that need them (Entra ID): an agent's "scope" (client credentials there need one, e.g.
"api://<door app>/.default"), "persons": {"token": "id_token"} (the key desk's audience is the sign-in app: the ID
token carries it), and "tokens": {"agent": "<token>"} (made just before by the person running the test, for a check
run where the issuer cannot be reached, such as the stop check from a network with no way out).

  LIVE_DOOR (http://door:8080/v1), LIVE_KEYDESK (http://keydesk:8080), LIVE_AGENT_TEAM, LIVE_AGENT_NAME,
  LIVE_AGENT_MODEL (a model of that team), ADMIN_PROXY and the master key (the runner's own, for the stop check)

The logs check (S18, `oidc-logs`, run on its own after everything else): LIVE_LOG_FILES, the door's and the key desk's
logs for the whole live run (os.pathsep separated, `docker compose logs --no-color door keydesk > ...`), searched for
anything shaped like a signed token (three base64url parts, the first two JSON) or a LiteLLM key (sk-...). Nothing here
prints a token or a key; the logs check prints counts only.
"""
import base64
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

TOKEN = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")
KEY = re.compile(r"\bsk-[A-Za-z0-9_-]{16,}")


def _settings():
    return json.load(open(os.environ["LIVE_OIDC_FILE"], encoding="utf-8"))


def _context():
    """The system's roots (the issuer), plus the platform's own CA when given (LLM_CA_PEM: a cloud door's address)."""
    import ssl

    ctx = ssl.create_default_context()
    if os.environ.get("LLM_CA_PEM"):
        ctx.load_verify_locations(cadata=os.environ["LLM_CA_PEM"])
    return ctx


def _post(url, data=None, token=None, form=False, timeout=60):
    headers = {"Content-Type": "application/x-www-form-urlencoded" if form else "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = urllib.parse.urlencode(data).encode() if form else json.dumps(data or {}).encode()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, data=body, headers=headers), timeout=timeout,
                                    context=_context()) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read() or b"{}")
        except ValueError:
            return e.code, {}


def _token(form, field="access_token"):
    code, out = _post(_settings()["token_url"], form, form=True)
    if code != 200 or field not in out:
        raise RuntimeError(f"the issuer gave no token ({code}, {out.get('error')})")
    return out[field]


def agent_token(which="agent"):
    made = _settings().get("tokens", {}).get(which)
    if made:
        return made
    c = _settings()["agents"][which]
    form = {"grant_type": "client_credentials", "client_id": c["id"], "client_secret": c["secret"]}
    if c.get("scope"):
        form["scope"] = c["scope"]
    return _token(form)


def person_token(which="member"):
    s = _settings()["persons"]
    return _token({"grant_type": "password", "client_id": s["client"]["id"], "client_secret": s["client"]["secret"],
                   "username": s[which]["username"], "password": s[which]["password"],
                   "scope": s.get("scope", "openid email profile")},  # as onedoorai login asks (Entra: oid needs profile)
                  s.get("token", "access_token"))


def foreign_token():
    """Signed by a key no approved issuer has, claiming an unknown issuer and the door's own audience (S1, S9)."""
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    real = _claims(agent_token())
    now = int(time.time())
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    t = jwt.encode({"iss": "https://unknown-issuer.example.com/realms/acme", "sub": real["sub"], "aud": real["aud"],
                    "iat": now, "exp": now + 300}, key, algorithm="RS256", headers={"kid": "live-foreign"})
    return t


def _claims(token):
    part = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def door(token, model=None):
    base = os.environ.get("LIVE_DOOR", "http://door:8080/v1")
    return _post(f"{base}/chat/completions", {
        "model": model or os.environ["LIVE_AGENT_MODEL"], "max_tokens": 20,
        "messages": [{"role": "user", "content": "Say hello in three words."}]}, token=token, timeout=300)


def desk(token, body=None):
    return _post(os.environ.get("LIVE_KEYDESK", "http://keydesk:8080") + "/keydesk/v1/key", body or {}, token=token)


def _say(**kw):
    print(json.dumps(kw), flush=True)


def _expect(name, got, allowed):
    ok = got in allowed
    _say(check=name, status=got, expected=sorted(allowed), result="pass" if ok else "fail")
    return ok


# the agent path (D1)
def check_agent_answer():
    return _expect("agent answers", door(agent_token())[0], {200})


def check_unknown_issuer():  # S1
    return _expect("S1 unknown issuer", door(foreign_token())[0], {401})


def check_not_in_map():  # S2
    return _expect("S2 subject not in the map", door(agent_token("outsider"))[0], {401})


def check_wrong_audience():  # S3, and S16: a person's token (the key desk's audience) on the agent path
    return all([_expect("S3 wrong audience", door(agent_token("wrong_aud"))[0], {401}),
                _expect("S16 person's token at the door", door(person_token())[0], {401})])


def check_expired():  # S4: a 60 s token, waited out past the issuer's clock leeway (LIVE_LEEWAY, 60 s by default)
    t = agent_token("short")
    wait = max(0, _claims(t)["exp"] - time.time()) + int(os.environ.get("LIVE_LEEWAY", "60")) + 5
    time.sleep(min(wait, 600))
    return _expect("S4 expired", door(t)[0], {401})


def check_long_lived():  # S5
    t = agent_token("long")
    c = _claims(t)
    if c["exp"] - c.get("iat", c["exp"]) <= 3600:
        _say(check="S5 lifetime over one hour", result="fail", why="the issuer's long client gives one hour or less")
        return False
    return _expect("S5 lifetime over one hour", door(t)[0], {401})


def check_stopped():  # S6: refused within 30 s after agents stop, answers again after start
    from onedoorai.agents import run
    from onedoorai.keys import Admin

    master = os.environ.get("TF_VAR_master_key") or os.environ.get("LITELLM_MASTER_KEY")
    admin = Admin(os.environ.get("ADMIN_PROXY", "http://door-admin:8080"), master)
    team, agent = os.environ["LIVE_AGENT_TEAM"], os.environ["LIVE_AGENT_NAME"]
    t = agent_token()
    quiet = lambda *a, **k: None
    if run(admin, team, agent, stop=True, say=quiet) != 0:
        _say(check="S6 stopped agent", result="fail", why="agents stop refused")
        return False
    try:
        start, code = time.time(), None
        while time.time() - start < 45:
            code = door(t)[0]
            if code in (401, 403):
                break
            time.sleep(3)
        took = round(time.time() - start, 1)
        refused = code in (401, 403) and took <= 33
        _say(check="S6 stopped agent", status=code, seconds=took, result="pass" if refused else "fail")
    finally:
        run(admin, team, agent, stop=False, say=quiet)
    time.sleep(35)
    return refused and _expect("S6 started again", door(agent_token())[0], {200})


# the key desk (D2, D3)
def check_desk_member():
    code, out = desk(person_token())
    ok = code == 200 and bool(out.get("key")) and set(out) == {"key", "team", "member"}
    _say(check="key desk gives the member's own key", status=code, fields=sorted(out), result="pass" if ok else "fail")
    return ok


def check_desk_unverified():  # S7
    return _expect("S7 unverified email", desk(person_token("unverified"))[0], {403})


def check_desk_outsider():
    return _expect("key desk outsider", desk(person_token("outsider"))[0], {403})


def check_desk_unknown_issuer():  # S9
    return _expect("S9 unapproved issuer at the key desk", desk(foreign_token())[0], {401})


def check_desk_other_member():  # S12: naming another member changes nothing
    t = person_token()
    _, own = desk(t)
    code, out = desk(t, {"member": "someone-else", "handle": "someone-else", "name": "x.someone-else"})
    ok = code == 200 and out.get("key") == own.get("key")
    _say(check="S12 another member's key", status=code, same_key=out.get("key") == own.get("key"),
         result="pass" if ok else "fail")
    return ok


def check_desk_agent_token():  # S17
    return _expect("S17 agent token at the key desk", desk(agent_token())[0], {401, 403})


def check_logs():  # S18, run on its own after the whole live run, its logs saved to files
    files = [f for f in os.environ.get("LIVE_LOG_FILES", "").split(os.pathsep) if f]
    if not files:
        _say(check="S18 no secrets in the logs", result="fail", why="LIVE_LOG_FILES not set")
        return False
    tokens = keys = lines = 0
    for f in files:
        for line in open(f, encoding="utf-8", errors="replace"):
            lines += 1
            tokens += len(TOKEN.findall(line))
            keys += len(KEY.findall(line))
    ok = lines > 0 and tokens == 0 and keys == 0
    _say(check="S18 no secrets in the logs", files=len(files), lines=lines, tokens_found=tokens, keys_found=keys,
         result="pass" if ok else "fail")
    return ok
