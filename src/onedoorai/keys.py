"""Team keys: made and adopted by name, written only to the team's own secret.

The settings list each team's key numbers (`keys: [1, 2]`); key `n` of team `orders` is called `orders-n` in LiteLLM. This step
makes the keys that are missing, keeps those that exist (including keys an older version made), and deletes the team keys that
are no longer listed. A key's value is written to the team's secret and nowhere else: never to Terraform state, files or logs.

Who chooses the value (`key_maker` in the catalogue):
  litellm     LiteLLM makes it (the default for settings schema 2 and later)
  terraform   we make it, as 1.0.0 did (the default for schema 1 files, until the platform team switches)

  onedoorai keys --wanted wanted.json [--apply]     wanted.json is the settings step's `keys` output
Without --apply it only reports what it would do, and exits 2 when anything differs (the drift check).

Teams (since 1.1.5, the open edition): `--teams teams.json` (clouds/vm's runner/teams.json) first makes the teams that
are missing and updates those whose models, budget or limits differ from the settings, as gateways/litellm/config does
with Terraform on Google Cloud. A team that is not in the settings is reported, never deleted.

Where values are written (since 1.1.5): the key store adapter named by --key-store (KEY_STORE): secret-manager (the
default, as before: the team's `project` in Secret Manager) or files (the open edition: <KEY_STORE_DIR>/<project>/<secret>,
folders 0700, files 0600). The step calls the store's write, read and retire, nothing else.

Eval keys (settings schema 3, the eval team's `eval_keys`): `<team>_<role>` (candidate, judge, redteam, retest), each with its own
models and monthly budget, written to the team's secret `llm-eval-key-<role>`. A key whose models change (a candidate
added or approved) is updated; one with no models left is deleted, never left calling every model of the team. A team's
candidate models are only on its candidate and red-team eval keys: never on team, person or agent keys. The retest key
calls approved models only (the settings rules); its model list in LiteLLM is what keeps it there.

Withdrawn models (settings schema 3 with an evals block: `withdrawn` in wanted.json): a team model past its stale or
rejected deadline is no longer deployed. The step takes it off the model lists of the team's existing team, person and
agent keys, notes it in the key's metadata (`withdrawn`), and gives it back when it is served again, so a caller is
refused by its key ("key not allowed to access model") rather than told there is no such model. Eval keys get their lists
from the settings, which leave such a model out. No key ever gets an empty list (LiteLLM reads it as every model): a key
whose every model is withdrawn is left as it is (it names only models that are not deployed), and a new key with no
model to call is never made (the step stops with an error).

Keys follow the team file (catalogue `keys_follow_team: true`, off by default; `follow` in wanted.json): the step also
keeps every existing team, person and agent key's model list in step with the team's models (never its candidates, never
a withdrawn model): a model given to the team (say, by an approval) is added, one taken away is removed. The rules above
hold: withdrawn models stay off and come back when served, an agent key's metadata is kept, and no key gets an empty
list (a key the team file leaves with no model to call is left as it is). Off, a key keeps the models it was made with,
as in 1.1.
"""
import base64
import hashlib
import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.request

MANAGED = re.compile(r"^[a-z][a-z0-9-]{1,19}-[0-9]+$")  # team-n
PERSON = re.compile(r"^[a-z][a-z0-9-]{1,19}\.[a-z0-9-]{1,30}$")  # team.handle: a member's own key
# team.handle.n: a key-desk member's next key (1.1.6, D2): made 2 days before the current one expires, at most two live
PERSON_NEXT = re.compile(r"^[a-z][a-z0-9-]{1,19}\.[a-z0-9-]{1,30}\.[0-9]{1,6}$")
RENEW_DAYS = 2
AGENT = re.compile(r"^[a-z][a-z0-9-]{1,19}~[a-z][a-z0-9-]{1,29}$")  # team~agent: an agent's own key
# team_role: an eval key. "_" is not in a team's name, is valid in LiteLLM's key alias pattern (when an operator turns
# that check on; "+" and "~" are not) and in the request filter's characters, so the name cannot mean anything else.
EVAL = re.compile(r"^[a-z][a-z0-9-]{1,19}_(candidate|judge|redteam|retest)$")
# any other key (made by hand, or by an agent's step) is never touched here


def person_base(alias):
    """team.handle for a member's key, whichever generation (team.handle or team.handle.n)."""
    return alias.rsplit(".", 1)[0] if PERSON_NEXT.match(alias) else alias


def _expires(key):
    """A key's expiry as an aware datetime, or None (no expiry)."""
    import datetime

    v = key.get("expires")
    if not v:
        return None
    try:
        t = datetime.datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=datetime.timezone.utc)


def desk_steps(team, base, have, now):
    """A key-desk member's keys (1.1.6, D2): expired ones deleted, live ones kept, the next one made when none is live or
    the newest expires within RENEW_DAYS, and never more than two live (the oldest deleted first)."""
    import datetime

    live = {a: k for a, k in have.items() if not (_expires(k) and _expires(k) <= now)}
    far = datetime.datetime.max.replace(tzinfo=datetime.timezone.utc)
    order = sorted(live, key=lambda a: (_expires(live[a]) or far, a))
    steps = [("delete", team, a) for a in sorted(set(have) - set(live))]
    new = None
    newest = _expires(live[order[-1]]) if order else None
    if not order or (newest is not None and newest - now <= datetime.timedelta(days=RENEW_DAYS)):
        used = [int(a.rsplit(".", 1)[1]) for a in have if PERSON_NEXT.match(a)]
        new = base if base not in have else f"{base}.{max(used + [0]) + 1}"
    total = len(order) + (1 if new else 0)
    drop = order[:max(0, total - 2)]
    steps += [("keep", team, a) for a in order if a not in drop]
    steps += [("delete", team, a) for a in drop]
    if new:
        steps.append(("create", team, new))
    return steps


def plan(wanted, existing, now=None):
    """What to do. wanted: {team: {"keys": [n], ...}}; existing: {team: {alias: key}}. Returns a list of (action, team, alias)."""
    import datetime

    now = now or datetime.datetime.now(datetime.timezone.utc)
    steps = []
    for team, w in sorted(wanted.items()):
        have = {a for a in existing.get(team, {}) if MANAGED.match(a) and a.rsplit("-", 1)[0] == team}
        want = {f"{team}-{n}" for n in w["keys"]}
        steps += [("keep", team, a) for a in sorted(want & have)]
        steps += [("create", team, a) for a in sorted(want - have, key=lambda a: int(a.rsplit("-", 1)[1]))]
        steps += [("delete", team, a) for a in sorted(have - want)]
        desk = {f"{team}.{m['handle']}" for m in w.get("members") or [] if m.get("keydesk")}
        people = {a for a in existing.get(team, {}) if PERSON.match(a) and a.split(".", 1)[0] == team and a not in desk}
        wanted_people = {f"{team}.{m['handle']}" for m in w.get("members") or []} - desk
        steps += [("keep", team, a) for a in sorted(wanted_people & people)]
        steps += [("create", team, a) for a in sorted(wanted_people - people)]
        steps += [("delete", team, a) for a in sorted(people - wanted_people)]
        generations = {a for a in existing.get(team, {}) if PERSON_NEXT.match(a) and a.split(".", 1)[0] == team}
        steps += [("delete", team, a) for a in sorted(generations) if person_base(a) not in desk]
        for base in sorted(desk):
            have = {a: k for a, k in existing.get(team, {}).items() if a in (base,) or (a in generations and person_base(a) == base)}
            steps += desk_steps(team, base, have, now)
        agents = {a for a in existing.get(team, {}) if AGENT.match(a) and a.split("~", 1)[0] == team}
        wanted_agents = {f"{team}~{g['name']}": g for g in w.get("agents") or []}
        for a in sorted(set(wanted_agents) & agents):
            blocked, stop = bool(existing[team][a].get("blocked")), bool(wanted_agents[a].get("stopped"))
            steps.append(("stop" if stop and not blocked else "start" if blocked and not stop else "keep", team, a))
        steps += [("create", team, a) for a in sorted(set(wanted_agents) - agents)]
        steps += [("delete", team, a) for a in sorted(agents - set(wanted_agents))]
        evals = {a for a in existing.get(team, {}) if EVAL.match(a) and a.rsplit("_", 1)[0] == team}
        wanted_evals = {k["name"]: k for k in (w.get("eval_keys") or {}).values() if k.get("models")}  # none: no key
        for a in sorted(set(wanted_evals) & evals):
            have, want = existing[team][a], wanted_evals[a]
            same = sorted(have.get("models") or []) == sorted(want["models"]) and have.get("max_budget") == want.get("budget_usd")
            steps.append(("keep" if same else "update", team, a))
        steps += [("create", team, a) for a in sorted(set(wanted_evals) - evals)]
        steps += [("delete", team, a) for a in sorted(evals - set(wanted_evals))]
    return steps


def eval_key(w, alias):
    """The wanted eval key with this name: {name, models, budget_usd}, and its role."""
    return next((r, k) for r, k in (w.get("eval_keys") or {}).items() if k["name"] == alias)


def usual_models(models, w):
    """A team's models for its team, person and agent keys: never its candidates (those are for eval keys only), never a
    model past its deadline (withdrawn)."""
    out = [m for m in models if m not in set(w.get("candidates") or []) | set(w.get("withdrawn") or [])]
    if not out:  # LiteLLM reads an empty list as "every model of the team": never that
        raise RuntimeError("no model of the team may be on its team, person and agent keys (every one is a candidate or "
                           "past its deadline): a key with an empty list would call every model, so none is made")
    return out


def agent_wanted(w, agent):
    """The team's wanted entry as an agent's key sees it (1.1.6): with the agent's own `models`, only those of the team's
    models, so keys_follow_team and withdrawn models act on that list and never widen it. An agent without `models` (a
    Google agent, as in 1.1.5) gets the team's."""
    if not agent or agent.get("models") is None:
        return w
    own = set(agent["models"])
    return {**w, "models": [m for m in w.get("models") or [] if m in own]}


def key_models(key, w):
    """The model list and metadata an existing team, person or agent key should have now: some of the team's models are
    withdrawn (past their deadline) or served again, and with `follow` (keys_follow_team) the team file gave or took away
    models. Returns (models, metadata, removed, restored, added, taken_away), "empty" when the key would be left with no
    model (it is left as it is: an empty list would call every model), or None when nothing changes. `removed` and
    `restored` are the withdrawn models; only what this step took off (the key's metadata `withdrawn`) is given back."""
    follow = bool(w.get("follow"))
    if "withdrawn" not in w and not follow:  # no evals block, not following: as in 1.1, a key's models never change
        return None
    have = list(key.get("models") or [])
    if not have:  # an empty list is LiteLLM's "every model"; not one this step makes, so not one it changes
        return None
    gone, served = set(w.get("withdrawn") or []), set(w.get("models") or [])
    meta = dict(key.get("metadata") or {})
    taken = [m for m in meta.get("withdrawn") or [] if isinstance(m, str)]
    removed = [m for m in have if m in gone]
    if follow:  # the team's models for its keys, as a new key would get them (usual_models), in the team file's order
        want = [m for m in w.get("models") or [] if m not in set(w.get("candidates") or []) | gone]
        restored = [m for m in taken if m not in gone and m in want and m not in have]
        added = [m for m in want if m not in have and m not in restored]
        taken_away = [m for m in have if m not in gone and m not in want]
        models = [m for m in have if m in want] + restored + added
    else:
        restored = [m for m in taken if m not in gone and m in served and m not in have]
        added, taken_away = [], []
        models = [m for m in have if m not in gone] + restored
    still = sorted({m for m in taken if m in gone} | set(removed))
    if models == have and still == sorted(taken):
        return None
    if not models:
        return "empty"
    if still:
        meta["withdrawn"] = still
    else:
        meta.pop("withdrawn", None)
    return models, meta, removed, restored, added, taken_away


class Admin:
    """LiteLLM's admin API, through `onedoorai admin` inside the network."""

    def __init__(self, url, master_key):
        self.url, self.key = url.rstrip("/"), master_key

    def call(self, method, path, body=None):
        r = urllib.request.Request(self.url + path, json.dumps(body).encode() if body is not None else None,
                                   {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"}, method=method)
        try:
            with urllib.request.urlopen(r, timeout=60) as a:
                return json.load(a)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"{method} {path}: {e.code} {e.read().decode(errors='replace')[:200]}") from None

    def teams(self):
        return {t["team_alias"]: t for t in self.call("GET", "/team/list")}

    def keys(self, team_id):
        out, page = {}, 1
        while True:
            r = self.call("GET", f"/key/list?team_id={team_id}&return_full_object=true&size=100&page={page}")
            for k in r.get("keys", []):
                if k.get("key_alias"):
                    out[k["key_alias"]] = k
            if page >= int(r.get("total_pages") or 1):
                return out
            page += 1

    def create(self, team_id, alias, models, days, value=None, user_id=None, daily_usd=None, aliases=None):
        body = {"team_id": team_id, "key_alias": alias, "models": models, "duration": f"{days}d"}
        if aliases:
            body["aliases"] = aliases
        if value:
            body["key"] = value
        if user_id:
            body["user_id"] = user_id
        if daily_usd:
            body.update(max_budget=daily_usd, budget_duration="1d")
        return self.call("POST", "/key/generate", body)["key"]

    def ensure_member(self, team_id, user_id):
        """The person exists, and is a member of the team, so the team's member budget applies to them."""
        for path, body in (("/user/new", {"user_id": user_id, "user_email": user_id, "user_role": "internal_user"}),
                           ("/team/member_add", {"team_id": team_id, "member": {"role": "user", "user_id": user_id}})):
            try:
                self.call("POST", path, body)
            except RuntimeError as e:
                if "exist" not in str(e).lower() and "already" not in str(e).lower():
                    raise

    def delete(self, alias):
        self.call("POST", "/key/delete", {"key_aliases": [alias]})

    def create_eval(self, team_id, alias, models, days, budget_usd, value=None):
        body = {"team_id": team_id, "key_alias": alias, "models": models, "duration": f"{days}d",
                "max_budget": budget_usd, "budget_duration": "1mo", "metadata": {"eval_key": alias.rsplit("_", 1)[1]}}
        if value:
            body["key"] = value
        return self.call("POST", "/key/generate", body)["key"]

    def set_key_models(self, token, models, metadata):
        """A team, person or agent key's model list, with its metadata (all of it: the key's own fields are kept)."""
        self.call("POST", "/key/update", {"key": token, "models": models, "metadata": metadata})

    def update_eval(self, token, models, budget_usd):
        self.call("POST", "/key/update", {"key": token, "models": models, "max_budget": budget_usd, "budget_duration": "1mo"})

    def servers(self):
        """{name: server_id} of the tool servers LiteLLM knows."""
        try:
            got = self.call("GET", "/v1/mcp/server")
        except RuntimeError:
            return {}
        return {s.get("server_name") or s.get("alias"): s["server_id"] for s in (got if isinstance(got, list) else got.get("data", []))}

    def set_team_servers(self, team_id, permission):
        self.call("POST", "/team/update", {"team_id": team_id, "object_permission": permission})

    def set_key_aliases(self, token, aliases):
        self.call("POST", "/key/update", {"key": token, "aliases": aliases})

    def set_key_permission(self, token, permission):
        self.call("POST", "/key/update", {"key": token, "object_permission": permission})

    def block(self, token, blocked=True):
        self.call("POST", "/key/block" if blocked else "/key/unblock", {"key": token})

    def create_agent(self, team_id, alias, models, days, agent, value=None):
        body = {"team_id": team_id, "key_alias": alias, "models": models, "duration": f"{days}d",
                "metadata": {"agent": agent["name"], "identity": agent["identity"]}}
        if value:
            body["key"] = value
        if agent.get("daily_usd"):
            body.update(max_budget=agent["daily_usd"], budget_duration="1d")
        if agent.get("rpm"):
            body["rpm_limit"] = agent["rpm"]
        if agent.get("permission"):
            body["object_permission"] = agent["permission"]
        return self.call("POST", "/key/generate", body)["key"]


def _metadata_token():
    r = urllib.request.Request("http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token",
                               headers={"Metadata-Flavor": "Google"})
    return json.load(urllib.request.urlopen(r, timeout=10))["access_token"]


def write_secret(project, value, secret="llm-gateway-key", token=_metadata_token):  # a person's: llm-key-<handle>
    """Adds the value as the newest version of the team's secret (Google Cloud Secret Manager). Returns the version."""
    r = urllib.request.Request(
        f"https://secretmanager.googleapis.com/v1/projects/{project}/secrets/{secret}:addVersion",
        json.dumps({"payload": {"data": base64.b64encode(value.encode()).decode()}}).encode(),
        {"Authorization": "Bearer " + token(), "Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(r, timeout=30))["name"].rsplit("/", 1)[-1]


def read_secret(project, secret, token=_metadata_token):
    """The newest version of a secret, or None when it has none yet."""
    r = urllib.request.Request(f"https://secretmanager.googleapis.com/v1/projects/{project}/secrets/{secret}/versions/latest:access",
                               headers={"Authorization": "Bearer " + token()})
    try:
        return base64.b64decode(json.load(urllib.request.urlopen(r, timeout=30))["payload"]["data"]).decode()
    except urllib.error.HTTPError as e:
        if e.code in (400, 404):  # no version yet
            return None
        raise


def retire_versions(project, secret, gone, token=_metadata_token):
    """Disables each enabled version of the secret whose value is a deleted key (LiteLLM keeps a key as its SHA-256, so
    `gone` is those hashes): a removed key's value is no longer readable. Returns the versions disabled."""
    base = f"https://secretmanager.googleapis.com/v1/projects/{project}/secrets/{secret}/versions"
    def call(url, body=None):
        r = urllib.request.Request(url, json.dumps(body).encode() if body is not None else None,
                                   {"Authorization": "Bearer " + token(), "Content-Type": "application/json"})
        return json.load(urllib.request.urlopen(r, timeout=30))
    done = []
    for v in call(base + "?filter=state:ENABLED").get("versions", []):
        value = base64.b64decode(call(f"https://secretmanager.googleapis.com/v1/{v['name']}:access")["payload"]["data"])
        if hashlib.sha256(value).hexdigest() in gone:
            call(f"https://secretmanager.googleapis.com/v1/{v['name']}:disable", {})
            done.append(v["name"].rsplit("/", 1)[-1])
    return sorted(done, key=int)


def permission(servers, ids):
    """LiteLLM's object_permission for {server: [tools]}: the servers, and the tools of each ("*": all of them)."""
    return {"mcp_servers": sorted(servers), "mcp_tool_permissions": {ids[s]: sorted(t) for s, t in servers.items() if "*" not in t and s in ids}}


def run(wanted, admin, write=write_secret, apply=False, say=print, agents_secret=None, read=read_secret, retire=retire_versions,
        desk_copy=None, now=None):
    """Returns how many steps change something. Each step is reported as one JSON line, without any key's value."""
    teams = admin.teams()
    existing = {t: admin.keys(teams[t]["team_id"]) for t in wanted if t in teams}
    changes = 0
    # the agents' map: identity -> {key, team, agent}; the gateway reads it to accept an agent's Google identity
    project, secret = (agents_secret or "/").split("/", 1)
    agent_map = json.loads(read(project, secret) or "{}") if agents_secret and apply else {}
    map_changed = False
    if agents_secret and apply:
        # an agent whose key exists but whose identity is not in the map (the map was lost or never written): LiteLLM
        # keeps only the key's hash, so the map cannot be rebuilt from it. The key is replaced; the agent gets a new one
        # and its map entry below (found live, AWS: a map secret deleted by hand left the agent locked out for good).
        for team, w in sorted(wanted.items()):
            for g in w.get("agents") or []:
                alias = f"{team}~{g['name']}"
                if alias in existing.get(team, {}) and g["identity"] not in agent_map:
                    admin.delete(alias)
                    del existing[team][alias]
                    say(json.dumps({"message": "keys", "team": team, "alias": alias, "action": "replace",
                                    "why": "not in the agents' map"}), flush=True)
                    changes += 1
    gone = {}  # (project, secret) -> hashes of the keys deleted from it
    ids = admin.servers() if any(w.get("servers") for w in wanted.values()) else {}
    for team, w in sorted(wanted.items()):  # each team's tool servers, every time (it is cheap and keeps LiteLLM in step)
        if w.get("servers") and team in teams and apply:
            admin.set_team_servers(teams[team]["team_id"], permission(w["servers"], ids))
        for g in w.get("agents") or []:
            g["permission"] = permission(g.get("tools") or {}, ids) if g.get("tools") else {"mcp_servers": []}
    for action, team, alias in plan(wanted, existing, now):
        w, line = wanted[team], {"message": "keys", "team": team, "alias": alias, "action": action}
        if action in ("keep", "stop", "start") and AGENT.match(alias) and apply:  # an agent's tools and cap can change
            agent = next(g for g in w["agents"] if f"{team}~{g['name']}" == alias)
            entry = agent_map.get(agent["identity"])
            if entry is not None and entry.get("calls_per_task") != agent.get("calls_per_task"):
                entry["calls_per_task"] = agent.get("calls_per_task")
                map_changed = True
            if entry is not None and bool(entry.get("stopped")) != bool(agent.get("stopped")):  # 1.1.6: the door refuses too
                if agent.get("stopped"):
                    entry["stopped"] = True
                else:
                    entry.pop("stopped", None)
                map_changed = True
            if (existing[team][alias].get("object_permission") or {}).get("mcp_servers", []) != agent["permission"]["mcp_servers"] or agent["permission"].get("mcp_tool_permissions"):
                admin.set_key_permission(existing[team][alias]["token"], agent["permission"])
        if action == "keep" and apply and "." in alias and team in teams and                 (existing[team][alias].get("aliases") or {}) != (w.get("aliases") or {}):  # a person's key: the tools' names
            admin.set_key_aliases(existing[team][alias]["token"], w.get("aliases") or {})
            line["aliases"] = "updated"
        if action in ("keep", "stop", "start") and not EVAL.match(alias):  # withdrawn models leave the key and come back;
            # with keys_follow_team the key also follows the team file
            moved = key_models(existing[team][alias], agent_wanted(w, next((g for g in w.get("agents") or [] if f"{team}~{g['name']}" == alias), None)) if AGENT.match(alias) else w)
            if moved == "empty":
                line["models"] = ("left as they are: the team file leaves this key no model it may call (an empty list "
                                  "would call every model)" if w.get("follow") else
                                  "left as they are: every model on this key is past its deadline (an empty list would call every model)")
            elif moved is not None:
                models, meta, removed, restored, added, taken_away = moved
                changes += 1
                line.update(models=models, withdrawn=removed, restored=restored)
                if w.get("follow"):  # keys_follow_team: what the team file gave and took away
                    line.update(added=added, taken_away=taken_away)
                if not apply:
                    line["models_action"] = "would update"
                elif team in teams:
                    admin.set_key_models(existing[team][alias]["token"], models, meta)
        if action != "keep":
            changes += 1
        if action == "keep":
            line["expires"] = existing[team][alias].get("expires")
        elif not apply:
            line["action"] = "would " + action
        elif team not in teams:
            line["action"], line["why"] = "skipped", "the team is not in LiteLLM yet"
        elif action in ("stop", "start"):
            admin.block(existing[team][alias]["token"], action == "stop")
        elif action == "update":  # an eval key's models or budget
            _, k = eval_key(w, alias)
            admin.update_eval(existing[team][alias]["token"], k["models"], k.get("budget_usd"))
            line["models"] = k["models"]
        elif action == "create" and EVAL.match(alias):
            role, k = eval_key(w, alias)
            value = "sk-" + secrets.token_urlsafe(36) if w.get("maker", "litellm") == "terraform" else None
            made = admin.create_eval(teams[team]["team_id"], alias, k["models"], w["days"], k.get("budget_usd"), value)
            line["models"] = k["models"]
            try:
                line["secret_version"] = write(w["project"], made, "llm-eval-key-" + role)
            except Exception as e:  # no key that nobody can use
                admin.delete(alias)
                line["action"], line["why"] = "create failed: the secret could not be written, the key was deleted", type(e).__name__
        elif action == "create" and AGENT.match(alias):
            agent = next(g for g in w["agents"] if f"{team}~{g['name']}" == alias)
            value = "sk-" + secrets.token_urlsafe(36) if w.get("maker", "litellm") == "terraform" else None
            team_models = teams[team].get("models") or w.get("models") or []
            if agent.get("models") is not None:  # 1.1.6: the agent's own models, within the team's
                team_models = [m for m in team_models if m in set(agent["models"])]
            made = admin.create_agent(teams[team]["team_id"], alias, usual_models(team_models, w), w["days"], agent, value)
            if agent.get("stopped"):
                admin.block(admin.keys(teams[team]["team_id"])[alias]["token"])
            agent_map[agent["identity"]] = {"key": made, "team": team, "agent": agent["name"], "calls_per_task": agent.get("calls_per_task")}
            if agent.get("stopped"):
                agent_map[agent["identity"]]["stopped"] = True
            map_changed = True
        elif action == "create":
            value = "sk-" + secrets.token_urlsafe(36) if w.get("maker", "litellm") == "terraform" else None
            person = next((m for m in w.get("members") or [] if f"{team}.{m['handle']}" == person_base(alias)), None)
            models = usual_models(teams[team].get("models") or w.get("models") or [], w)
            if person:
                # a key-desk member's keys are short-lived (key_desk.key_days, default 7); a member known only by an
                # OIDC identity is a LiteLLM user named by the key's base name
                days = w.get("key_desk_days", 7) if person.get("keydesk") else w["days"]
                user = person["id"] or person_base(alias)
                admin.ensure_member(teams[team]["team_id"], user)
                made = admin.create(teams[team]["team_id"], alias, models, days, value, user, person.get("daily_usd"),
                                    w.get("aliases") or None)
                if person.get("keydesk"):
                    line["days"] = days
            else:
                made = admin.create(teams[team]["team_id"], alias, models, w["days"], value)
            try:
                line["secret_version"] = (write(w["project"], made, "llm-key-" + person["handle"]) if person
                                          else write(w["project"], made))
                if person and person.get("keydesk") and desk_copy:  # the VM's members folder, read by the key desk
                    desk_copy(made, team, person["handle"])
            except Exception as e:  # no key that nobody can use
                admin.delete(alias)
                line["action"], line["why"] = "create failed: the secret could not be written, the key was deleted", type(e).__name__
        elif action == "delete":
            admin.delete(alias)
            if existing[team][alias].get("token") and not AGENT.match(alias):
                where = (w["project"], "llm-eval-key-" + alias.rsplit("_", 1)[1] if EVAL.match(alias)
                         else "llm-key-" + person_base(alias).split(".", 1)[1] if "." in alias else "llm-gateway-key")
                gone.setdefault(where, set()).add(existing[team][alias]["token"])
                if desk_copy and "." in alias and not EVAL.match(alias):  # its copy in the VM's members folder too
                    gone.setdefault(("members", person_base(alias)), set()).add(existing[team][alias]["token"])
            if AGENT.match(alias):
                agent_map = {i: v for i, v in agent_map.items() if f"{v['team']}~{v['agent']}" != alias}
                map_changed = True
        say(json.dumps(line), flush=True)
    # a team's own keys get the team's tools: LiteLLM shows a key no tool server without its own grant
    # (require_key_mcp_access_defined), so without this only agents could use them
    for team, w in sorted(wanted.items()):
        if not apply or team not in teams or not (w.get("servers") or ids):
            continue
        want = permission(w.get("servers") or {}, ids) if w.get("servers") else {"mcp_servers": []}
        for alias, k in sorted(admin.keys(teams[team]["team_id"]).items()):
            if not (MANAGED.match(alias) and alias.rsplit("-", 1)[0] == team):
                continue
            have = k.get("object_permission") or {}
            if sorted(have.get("mcp_servers") or []) != want["mcp_servers"] or                     (have.get("mcp_tool_permissions") or {}) != (want.get("mcp_tool_permissions") or {}):
                admin.set_key_permission(k["token"], want)
                say(json.dumps({"message": "keys", "team": team, "alias": alias, "action": "tools granted",
                                "servers": want["mcp_servers"]}), flush=True)
    for (p, sec), hashes in sorted(gone.items()):
        try:
            say(json.dumps({"message": "keys", "action": "old values disabled", "secret": sec, "project": p,
                            "versions": retire(p, sec, hashes)}), flush=True)
        except Exception as e:  # the key is already dead; the value staying readable is untidy, not unsafe
            say(json.dumps({"message": "keys", "action": "old values not disabled", "secret": sec, "project": p, "why": type(e).__name__}), flush=True)
    if apply and agents_secret and map_changed:
        version = write(project, json.dumps(agent_map), secret)
        say(json.dumps({"message": "keys", "action": "agents map written", "agents": len(agent_map), "secret_version": version}), flush=True)
    return changes


def revoke(admin, team, member, say=print):
    """Blocks every key of one member at once (team.member and its key-desk generations): for an urgent case, before
    the key step removes them (docs/KEY-STORE.md, the leaver runbook). Never prints a key."""
    teams = admin.teams()
    if team not in teams:
        say(json.dumps({"message": "keys", "action": "revoke refused", "why": "no such team", "team": team}), flush=True)
        return 2
    base = f"{team}.{member}"
    found = {a: k for a, k in admin.keys(teams[team]["team_id"]).items() if a == base or (PERSON_NEXT.match(a) and person_base(a) == base)}
    if not found:
        say(json.dumps({"message": "keys", "action": "revoke refused", "why": "no key for that member", "team": team,
                        "member": member}), flush=True)
        return 2
    for alias, k in sorted(found.items()):
        if not k.get("blocked"):
            admin.block(k["token"], True)
    say(json.dumps({"message": "keys", "event": "member.revoked", "team": team, "member": member, "keys": sorted(found),
                    "note": "blocked now; remove the member from the team file and run the key step to delete them"}),
        flush=True)
    return 0


def revoke_main(argv):
    import argparse
    p = argparse.ArgumentParser(prog="onedoorai keys revoke")
    p.add_argument("--team", required=True)
    p.add_argument("--member", required=True, help="the member's handle (their key is <team>.<handle>)")
    p.add_argument("--admin", default=os.environ.get("ADMIN_PROXY", "http://127.0.0.1:9000"))
    a = p.parse_args(argv)
    master = os.environ.get("TF_VAR_master_key") or os.environ.get("LITELLM_MASTER_KEY")
    if not master:
        raise SystemExit("the master key is needed: TF_VAR_master_key or LITELLM_MASTER_KEY")
    return revoke(Admin(a.admin, master), a.team, a.member)


TEAM_FIELDS = ("models", "max_budget", "budget_duration", "rpm_limit", "tpm_limit", "team_member_budget", "model_aliases")


def sync_teams(wanted, admin, apply=False, say=print):
    """The teams as the settings say (clouds/vm's teams.json: {team: {models, max_budget, budget_duration, rpm_limit,
    tpm_limit, metadata, team_member_budget, model_aliases}}): missing ones made, changed ones updated, others reported.
    Returns how many steps change something."""
    have = admin.teams()
    changes = 0
    for name, w in sorted(wanted.items()):
        body = {k: v for k, v in w.items() if v is not None}
        line = {"message": "teams", "team": name}
        if name not in have:
            action, differ = "create", sorted(body)
        else:
            t = have[name]
            differ = [k for k in TEAM_FIELDS if k in body and (sorted(t.get(k) or []) != sorted(body[k]) if k == "models" else t.get(k) != body[k])]
            if (t.get("metadata") or {}).get("owner") != (body.get("metadata") or {}).get("owner"):
                differ.append("metadata")
            action = "update" if differ else "keep"
        line["action"] = action if apply or action == "keep" else "would " + action
        if differ and action == "update":
            line["fields"] = differ
        if action != "keep":
            changes += 1
            if apply and action == "create":
                admin.call("POST", "/team/new", {"team_alias": name, **body})
            elif apply:
                admin.call("POST", "/team/update", {"team_id": have[name]["team_id"], **body})
        say(json.dumps(line), flush=True)
    for name in sorted(set(have) - set(wanted)):
        say(json.dumps({"message": "teams", "team": name, "action": "not in the settings: left as it is"}), flush=True)
    return changes


def probe(admin):
    """True when LiteLLM still accepts a key value we choose. Makes one short-lived key and deletes it."""
    team = next(iter(admin.teams().values()), None)
    if team is None:
        return True
    alias = "probe-" + secrets.token_hex(4)
    try:
        admin.create(team["team_id"], alias, team.get("models") or [], 1, "sk-" + secrets.token_urlsafe(36))
    except RuntimeError as e:
        if "403" in str(e) or "disabled" in str(e).lower():
            return False
        raise
    admin.delete(alias)
    return True


def main(argv=None):
    import argparse
    if argv is None:
        argv = sys.argv[1:]
    if argv[:1] == ["revoke"]:
        return revoke_main(argv[1:])
    p = argparse.ArgumentParser(prog="onedoorai keys")
    p.add_argument("--wanted", required=True, help="JSON: {team: {keys, days, project, maker}}")
    p.add_argument("--probe", action="store_true", help="only check that LiteLLM accepts the keys' way of making values")
    p.add_argument("--apply", action="store_true", help="make the changes (default: report only)")
    p.add_argument("--admin", default=os.environ.get("ADMIN_PROXY", "http://127.0.0.1:9000"))
    p.add_argument("--teams", help="JSON: the teams (clouds/vm's teams.json); made or updated first (the open edition)")
    p.add_argument("--key-store", default=os.environ.get("KEY_STORE") or "secret-manager",
                   help="the key store adapter: secret-manager (default) or files (KEY_STORE_DIR)")
    a = p.parse_args(argv)
    master = os.environ.get("TF_VAR_master_key") or os.environ.get("LITELLM_MASTER_KEY")
    if not master:
        raise SystemExit("the master key is needed: TF_VAR_master_key or LITELLM_MASTER_KEY")
    wanted = json.load(open(a.wanted))
    admin = Admin(a.admin, master)
    if a.probe:
        if any(w.get("maker") == "terraform" for w in wanted.values()) and not probe(admin):
            print(json.dumps({"message": "keys", "action": "refused", "why": "this LiteLLM no longer accepts key values we choose: set key_maker: litellm first"}), flush=True)
            return 3
        print(json.dumps({"message": "keys", "action": "probe passed"}), flush=True)
        return 0
    team_changes = 0
    if a.teams:
        with open(a.teams, encoding="utf-8") as f:
            team_changes = sync_teams(json.load(f), admin, apply=a.apply)
        if team_changes and not a.apply:  # the keys cannot be planned against teams that do not exist yet
            return 2
    if a.key_store == "secret-manager":  # as before 1.1.5: the functions above, called directly
        changes = run(wanted, admin, apply=a.apply, agents_secret=os.environ.get("AGENTS_SECRET"))
    else:
        from .core.adapters import load

        store = load("key_store", a.key_store)
        desk = None
        if a.key_store == "files" and any(m.get("keydesk") for w in wanted.values() for m in w.get("members") or []):
            def desk(value, team, handle):  # 1.1.6 (D2): the only folder the key desk mounts, read-only
                return store.write("members", value, f"{team}.{handle}")
        changes = run(wanted, admin, write=store.write, read=store.read, retire=store.retire, apply=a.apply,
                      agents_secret=os.environ.get("AGENTS_SECRET"), desk_copy=desk)
    return 2 if changes and not a.apply else 0


if __name__ == "__main__":
    sys.exit(main())
