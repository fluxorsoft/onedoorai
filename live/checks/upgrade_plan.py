"""Requirement A, live: a 1.1.5 Google deployment planned with 1.1.6 and the same settings changes images only.

  terraform plan -out=p && terraform show -json p > plan.json
  python live/checks/upgrade_plan.py plan.json

Every change must be an in-place update whose only changed attributes are image references (a key named `image`).
Prints each change; exits 1 on any create, delete, replace or other changed attribute.
"""
import json
import sys


def changed_paths(before, after, path=()):
    """Leaf paths where before and after differ."""
    if isinstance(before, dict) and isinstance(after, dict):
        out = []
        for k in sorted(set(before) | set(after)):
            out += changed_paths(before.get(k), after.get(k), path + (k,))
        return out
    if isinstance(before, list) and isinstance(after, list) and len(before) == len(after):
        out = []
        for i, (b, a) in enumerate(zip(before, after)):
            out += changed_paths(b, a, path + (i,))
        return out
    return [] if before == after else [path]


# Status fields Cloud Run recomputes on any revision change (top level only); calibrated by the live run.
COMPUTED = {"etag", "update_time", "generation", "observed_generation", "reconciling", "conditions", "terminal_condition",
            "latest_ready_revision", "latest_created_revision", "uid"}


def is_image(path):
    return any(p == "image" for p in path if isinstance(p, str))


def images(value):
    """Every image reference in a resource's attributes."""
    if isinstance(value, dict):
        return [x for k, v in value.items() for x in ([v] if k == "image" and isinstance(v, str) else images(v))]
    if isinstance(value, list):
        return [x for v in value for x in images(v)]
    return []


def follows_image(path, after):
    """The migrate job's run_execution_token is the first 12 characters of its new image's digest (gateway.tf), so the
    migration runs again on a new image: it passes only when it is exactly that."""
    if path != ("run_execution_token",):
        return False
    token = (after or {}).get("run_execution_token")
    return bool(token) and any(i.split("@sha256:")[-1][:12] == token for i in images(after) if "@sha256:" in i)


def check(plan):
    """(lines, ok)."""
    lines, ok = [], True
    for rc in plan.get("resource_changes", []):
        actions = rc["change"]["actions"]
        if actions in (["no-op"], ["read"]):
            continue
        if actions != ["update"]:
            lines.append(f"REFUSED {rc['address']}: {'/'.join(actions)}")
            ok = False
            continue
        c = rc["change"]
        paths = changed_paths(c.get("before"), c.get("after"))
        unknown = [p for p in changed_paths({}, c.get("after_unknown") or {}) if p[0] not in COMPUTED]
        others = [p for p in paths + unknown if not is_image(p) and not follows_image(p, c.get("after"))]
        if others:
            ok = False
            lines.append(f"REFUSED {rc['address']}: " + ", ".join(".".join(map(str, p)) for p in others))
        else:
            lines.append(f"image   {rc['address']}: " + ", ".join(".".join(map(str, p)) for p in paths))
    return lines, ok


def main(argv):
    lines, ok = check(json.load(open(argv[1], encoding="utf-8")))
    print("\n".join(lines) or "no changes")
    print("PASS: images only" if ok else "FAIL: the upgrade changes more than images")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
