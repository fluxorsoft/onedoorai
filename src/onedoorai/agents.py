"""onedoorai agents stop: the kill switch for one agent (1.1.6, D1).

  onedoorai agents stop  --team payments --agent billing-bot     (the runner, or an operator with the admin service)
  onedoorai agents start --team payments --agent billing-bot

Blocks (or unblocks) the agent's own LiteLLM key at once, without waiting for a deploy. LiteLLM keeps the block in its
database, so every instance of the door refuses the key within its key cache time (30 s, general_settings
user_api_key_cache_ttl). Put `stopped: true` on the agent in its team file in the same change window: the key step leaves
a blocked key blocked while the team file says stopped, and would unblock it otherwise. One JSON line, never a key value.
"""
import argparse
import json
import os
import sys

from .keys import AGENT, Admin


def main(argv=None):
    p = argparse.ArgumentParser(prog="onedoorai agents")
    p.add_argument("action", choices=["stop", "start"])
    p.add_argument("--team", required=True)
    p.add_argument("--agent", required=True)
    p.add_argument("--admin", default=os.environ.get("ADMIN_PROXY", "http://127.0.0.1:9000"))
    a = p.parse_args(argv)
    alias = f"{a.team}~{a.agent}"
    if not AGENT.match(alias):
        raise SystemExit(f"{alias}: not an agent's key name (team~agent)")
    master = os.environ.get("TF_VAR_master_key") or os.environ.get("LITELLM_MASTER_KEY")
    if not master:
        raise SystemExit("the master key is needed: TF_VAR_master_key or LITELLM_MASTER_KEY")
    return run(Admin(a.admin, master), a.team, a.agent, a.action == "stop")


def run(admin, team, agent, stop=True, say=print):
    alias = f"{team}~{agent}"
    teams = admin.teams()
    line = {"message": "agents", "event": "agent.stopped" if stop else "agent.started", "team": team, "agent": agent}
    if team not in teams:
        say(json.dumps({**line, "action": "refused", "why": "no such team"}), flush=True)
        return 2
    key = admin.keys(teams[team]["team_id"]).get(alias)
    if not key:
        say(json.dumps({**line, "action": "refused", "why": "no such agent key"}), flush=True)
        return 2
    if bool(key.get("blocked")) == stop:
        say(json.dumps({**line, "action": "already " + ("stopped" if stop else "started")}), flush=True)
        return 0
    admin.block(key["token"], stop)
    say(json.dumps({**line, "action": "stopped" if stop else "started",
                    "note": "refused everywhere within 30 s; set stopped in the team file in the same change window"
                    if stop else "the team file must not say stopped, or the next key step blocks it again"}), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
