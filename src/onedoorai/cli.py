"""The onedoorai command."""
import argparse
import sys

from . import __version__


def main(argv=None):
    p = argparse.ArgumentParser(prog="onedoorai", description="OneDoorAI: tools for the gateway.")
    p.add_argument("--version", action="version", version=f"onedoorai {__version__}")
    sub = p.add_subparsers(dest="command", required=True)
    a = sub.add_parser("admin", help="open a local door to the gateway's admin service (adds your Google identity)")
    a.add_argument("--url", help="the admin service's address (default: ADMIN_URL)")
    a.add_argument("--port", type=int, help="local port (default 9000)")
    sub.add_parser("models", help="catalogue models near their review date, and who uses them", add_help=False)
    sub.add_parser("audit", help="write today's admin record (run by the runner)", add_help=False)
    sub.add_parser("spend", help="your own spend and daily limit on the developers' door", add_help=False)
    sub.add_parser("key", help="print your own key for the developers' door, using your Google sign-in", add_help=False)
    sub.add_parser("rotate", help="propose the next key-rotation step as edits to the team files", add_help=False)
    sub.add_parser("pricecheck", help="the gateway's cost figures against Google's bill (run by the runner)", add_help=False)
    sub.add_parser("budgets", help="one line per team: how much of its budget is spent (run by the runner)")
    sub.add_parser("keys", help="make, keep and delete team keys (run by the runner)", add_help=False)
    sub.add_parser("agents", help="stop or start one agent's key at once (the runner, or an operator)", add_help=False)
    sub.add_parser("login", help="your own key from the key desk, through your identity provider, kept in your keychain",
                   add_help=False)
    sub.add_parser("run", help="run a tool with your key in its environment only: onedoorai run -- <tool>", add_help=False)
    sub.add_parser("doctor", help="check what the door depends on: each vLLM endpoint answers and serves its model",
                   add_help=False)
    sub.add_parser("jwks", help="publish allow-listed issuers' signing keys for the Google gateway (run by its own job)",
                   add_help=False)
    sub.add_parser("gate", help="run the catalogue's eval suites through the door; evidence, summaries (onedoorai[inspect])",
                   add_help=False)
    sub.add_parser("dashboard", help="the read-only dashboard (onedoorai[dashboard]); 'dashboard history' writes the "
                   "settings' Git history as a file", add_help=False)
    sub.add_parser("words", help="the open edition's kept words: keep (buckets, deletion), access (identities), read",
                   add_help=False)
    sub.add_parser("retest", help="the retirement re-test of a model's replacement (replaced_by): plan, propose, report",
                   add_help=False)
    if argv is None:
        argv = sys.argv[1:]
    if argv[:1] == ["models"]:
        from .models import main as models
        return models(argv[1:])
    if argv[:1] == ["audit"]:
        from .audit import main as audit
        return audit(argv[1:])
    if argv[:1] == ["spend"]:
        from .spend import main as spend
        return spend(argv[1:])
    if argv[:1] == ["key"]:
        from .key import main as key
        return key(argv[1:])
    if argv[:1] == ["rotate"]:
        from .rotate import main as rotate
        return rotate(argv[1:])
    if argv[:1] == ["pricecheck"]:
        from .pricecheck import main as pricecheck
        return pricecheck(argv[1:])
    if argv[:1] == ["budgets"]:
        from .budgets import main as budgets
        return budgets(argv[1:])
    if argv[:1] == ["keys"]:
        from .keys import main as keys
        return keys(argv[1:])
    if argv[:1] == ["login"]:
        from .login import login
        return login(argv[1:])
    if argv[:1] == ["run"]:
        from .login import run
        return run(argv[1:])
    if argv[:1] == ["doctor"]:
        from .doctor import main as doctor
        return doctor(argv[1:])
    if argv[:1] == ["jwks"]:
        from .jwks import main as jwks
        return jwks(argv[1:])
    if argv[:1] == ["agents"]:
        from .agents import main as agents
        return agents(argv[1:])
    if argv[:1] == ["words"]:
        from .words import main as words
        return words(argv[1:])
    if argv[:1] == ["retest"]:
        from .retire import main as retest
        return retest(argv[1:])
    if argv[:1] == ["dashboard"]:
        from .dashboard.cli import main as dashboard
        return dashboard(argv[1:])
    if argv[:1] == ["gate"]:
        from .gate.cli import main as gate
        return gate(argv[1:])
    args = p.parse_args(argv)
    if args.command == "admin":
        from .admin import main as admin
        admin(args.url, args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
