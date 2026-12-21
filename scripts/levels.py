"""Adapter levels: adapters/<kind>/<name>/level.yaml, the record of each adapter's live tests.

  certified   a live pass for this release (the mark goes with a release whose live test failed or did not run)
  tested      a live pass for some release (the docs show its date and release)
  community   documented and unit-tested against the provider's published behaviour, with no live guarantee
              (conformance tests with pretend services, which every adapter here passes on every change)

The level is never typed by hand: it follows from the records, and `check` fails when a file says more than its records
show. Records are added only from a live run's results, by `record`:

  python3 scripts/levels.py check [--release 1.1.7]
  python3 scripts/levels.py record --results live-results.json
  python3 scripts/levels.py table      README.md's adapter table, between its markers, from the level files

`check` also fails when README.md's table is not what `table` writes from the level files.

live-results.json, written by the live test run (never by hand):
  {"live": true, "release": "1.1.3", "date": "2026-12-15", "region": "europe-west1", "run": "<the run's URL>",
   "adapters": [{"kind": "guardrail", "name": "model-armor", "test": "live/test_model_armor.py", "result": "pass"}]}

An adapter's entry may carry its own "run", "date" and "region" (an adapter tested in a later run of the same release);
the file's own are used otherwise. A result already in the level file (same release, run, test and result) is not
recorded again, so a results file that grows by one adapter can be recorded again without repeating the others.
A results file without "live": true, a run, a release, or with a result other than pass or fail is refused.

From 1.1.6 (live/run.py, D9): every adapter entry says `mode` (live or simulated) and `edition`; a file with any
simulated entry is refused whole, as is, from release 1.1.6 on, an entry without `mode` (1.1.3 to 1.1.5 files record
as before). identity/oidc and model_provider/vllm entries say `against` (the provider and version they were tested
against, for example keycloak-26.4 or vllm-0.34.0-cpu): refused without it. `against` and `edition` are kept in the
record, and the table shows `against`.

Carried forward (founder decision, 1.1.8): `carry --to 1.1.8` adds, for each adapter with no pass for 1.1.8 whose source
(src/onedoorai/adapters/<kind>/<name>.py) is byte for byte the one at the tag of its last live pass (v1.1.7, or v1.1.6
for the Google adapters; `--from` limits it to one release), a record {"release": "1.1.8", "result": "pass",
"carried_from": "<that release>", "source_sha256": ...}. It counts as a
pass for 1.1.8 only while the source still has that hash: change the adapter and `check` fails until a new live pass.
Tables and the dashboard show the level and the release it is for (1.1.8); the dates, runs and `against` of the real live
passes stay in the level files.

`check --release` also fails when an adapter that the release relies on is not Certified for it (MUST_BE_CERTIFIED):
from 1.1.6 the open edition lets agents in by OIDC (D1), so identity/oidc must have that release's live pass.
"""
import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
KINDS = ("model_provider", "guardrail", "identity", "cost_sink", "evidence_store", "key_store")
START, END = "<!-- adapter-levels:start -->", "<!-- adapter-levels:end -->"
NEEDS_AGAINST = {("identity", "oidc"), ("model_provider", "vllm")}
MODE_FROM = (1, 1, 6)  # entries without `mode` are refused from this release on
# adapters a release relies on, from the release that started relying on them: a release is not published without them
MUST_BE_CERTIFIED = {("identity", "oidc"): (1, 1, 6)}  # the VM lets OIDC agents in (clouds/vm, D1)


def version(release):
    """(1, 1, 6) for "1.1.6" or "v1.1.6"; (0,) when it is not a version."""
    try:
        return tuple(int(x) for x in str(release).lstrip("v").split("."))
    except ValueError:
        return (0,)


def files(root=ROOT):
    return sorted((root / "adapters").glob("*/*/level.yaml"))


def source(path, root=ROOT):
    """The adapter's source file for its level file adapters/<kind>/<name>/level.yaml."""
    return root / "src" / "onedoorai" / "adapters" / path.parent.parent.name / (path.parent.name.replace("-", "_") + ".py")


def digest(data):
    import hashlib

    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()  # the same on every checkout (CRLF or LF)


def live(records):
    """The real live passes: carried records left out (what the tables show as the last live pass)."""
    return [r for r in records if r.get("result") == "pass" and not r.get("carried_from")]


def valid(records, path, root=ROOT, release=None):
    """The records with each carried one kept only while the adapter's source still has the hash it was carried with.
    With a release, only that release's carried records are judged: an older release's carry was true when it shipped."""
    src = source(path, root)
    now = digest(src.read_bytes()) if src.exists() else None
    return [r for r in records if not r.get("carried_from") or r.get("source_sha256") == now
            or (release is not None and str(r.get("release")) != str(release))]


def read(path):
    import yaml

    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def write(path, value):
    lines = [f"# {path.parent.parent.name}/{path.parent.name}: written by scripts/levels.py from live results; never by hand",
             f"level: {value['level']}", "records:" + ("" if value["records"] else " []")]
    for r in value["records"]:
        lines.append("  - " + json.dumps(r, separators=(", ", ": ")))
    path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))  # LF on every system


def level(records, release):
    passes = [r for r in records if r.get("result") == "pass"]
    if release and any(r.get("release") == release for r in passes) and not any(
            r.get("release") == release and r.get("result") == "fail" for r in records):
        return "certified"
    return "tested" if passes else "community"


def check(release=None, root=ROOT):
    """Every built-in adapter has its file, and each file's level follows from its records: for `release` when given (the
    publish workflow passes the tag, so nothing is Certified for a release without its own live pass), else for the
    package's own version (src/onedoorai/__init__.py), so the plain check and the release check agree (1.1.7: a patch
    release that live-tests some adapters only), else for the newest release in its records."""
    problems = []
    release = str(release).lstrip("v") if release else release  # the publish workflow passes the tag, v1.1.6
    named = release  # MUST_BE_CERTIFIED is checked only for a release named on the command line (the publish step)
    if not release:
        init = root / "src" / "onedoorai" / "__init__.py"
        if init.exists():
            import re as _re
            m = _re.search(r'^__version__ = "([^"]+)"', init.read_text(encoding="utf-8"), _re.M)
            release = m.group(1) if m else None
    found = {(p.parent.parent.name, p.parent.name) for p in files(root)}
    sys.path.insert(0, str(root / "src"))
    from onedoorai.core.adapters import BUILT_IN

    for kind, names in BUILT_IN.items():
        for name in names:
            if (kind, name) not in found:
                problems.append(f"adapters/{kind}/{name}/level.yaml is missing")
    for p in files(root):
        v = read(p)
        records = valid(v.get("records") or [], p, root, release)
        stale = len(v.get("records") or []) - len(records)
        if stale:
            problems.append(f"{p.relative_to(root).as_posix()}: its code changed after it was carried forward; it needs a new live pass")
        for_release = release or (records[-1].get("release") if records else None)
        want = level(records, for_release)
        if v.get("level") != want:
            problems.append(f"{p.relative_to(root).as_posix()}: says '{v.get('level')}', its records show '{want}' for {for_release}")
        adapter = (p.parent.parent.name, p.parent.name)
        if named and adapter in MUST_BE_CERTIFIED and version(release) >= MUST_BE_CERTIFIED[adapter] and want != "certified":
            problems.append(f"{p.relative_to(root).as_posix()}: release {release} relies on {'/'.join(adapter)}, which has no live pass for it")
    readme = root / "README.md"
    if readme.exists():
        text = readme.read_text(encoding="utf-8")
        try:
            stale = readme_with_table(text, root) != text
        except ValueError as e:
            problems.append(f"README.md: {e}")
        else:
            if stale:
                problems.append("README.md: the adapter table is not what the level files say (run: python3 scripts/levels.py table)")
    return problems


def table(root=ROOT):
    """The Markdown table of every adapter's level, from its level file only."""
    rows = ["| Kind | Adapter | Level | Release |", "|---|---|---|---|"]
    order = {k: i for i, k in enumerate(KINDS)}
    for p in sorted(files(root), key=lambda p: (order.get(p.parent.parent.name, 99), p.parent.name)):
        v = read(p)
        # the release the level is for (a live or carried pass); the dates, runs and `against` stay in the level file
        passes = [r for r in v.get("records") or [] if r.get("result") == "pass"]
        last = passes[-1].get("release") if passes else "none"
        rows.append(f"| {p.parent.parent.name} | `{p.parent.name}` | {str(v.get('level', '')).capitalize()} | {last} |")
    return "\n".join(rows)


def readme_with_table(text, root=ROOT):
    """README.md's text with the table between its markers written from the level files."""
    if START not in text or END not in text:
        raise ValueError(f"no {START} ... {END} markers")
    head, rest = text.split(START, 1)
    _, tail = rest.split(END, 1)
    return head + START + "\n" + table(root) + "\n" + END + tail


def record(results, root=ROOT):
    if results.get("live") is not True or not results.get("run") or not results.get("release"):
        raise ValueError("not a live run's results: live: true, run and release are needed")
    done = []
    entries = results.get("adapters") or []
    # checked whole before anything is written: a refused file changes no level file
    for a in entries:
        if a.get("result") not in ("pass", "fail") or a.get("kind") not in KINDS:
            raise ValueError(f"not a result: {a}")
        if a.get("mode") == "simulated":
            raise ValueError(f"{a['kind']}/{a.get('name')}: a simulated result is never recorded (pretend services certify nothing)")
        if a.get("mode") not in (None, "live"):
            raise ValueError(f"{a['kind']}/{a.get('name')}: mode is live or simulated, not {a.get('mode')!r}")
        if a.get("mode") is None and version(results["release"]) >= MODE_FROM:
            raise ValueError(f"{a['kind']}/{a.get('name')}: from 1.1.6 every entry says its mode (live/run.py writes it)")
        if (a["kind"], a.get("name")) in NEEDS_AGAINST and not a.get("against"):
            raise ValueError(f"{a['kind']}/{a.get('name')}: says no 'against' (the provider and version it was tested against)")
    for a in entries:
        path = root / "adapters" / a["kind"] / a["name"] / "level.yaml"
        if not path.exists():
            raise ValueError(f"{path} does not exist")
        v = read(path)
        records = list(v.get("records") or [])
        new = {"release": results["release"], "date": a.get("date") or results.get("date"), "result": a["result"],
               "test": a.get("test"), "region": a.get("region") or results.get("region"), "run": a.get("run") or results["run"]}
        new.update({k: a[k] for k in ("edition", "against") if a.get(k)})
        if any(all(r.get(k) == new[k] for k in ("release", "run", "test", "result")) for r in records):
            continue  # already recorded from this run
        records = [r for r in records if not (r.get("carried_from") and str(r.get("release")) == str(new["release"]))]
        records.append(new)  # a live pass replaces a carry for the same release
        write(path, {"level": level(records, results["release"]), "records": records})
        done.append(path)
    return done


def carry(frm, to, root=ROOT, show=None, today=None):
    """Carries 1.1.7's live passes to 1.1.8 for adapters whose source is unchanged since the v<frm> tag (git show)."""
    import datetime
    import subprocess

    if show is None:
        def show(path, release):
            out = subprocess.run(["git", "-C", str(root), "show", f"v{release}:{path}"], capture_output=True)
            return out.stdout if out.returncode == 0 else None
    today = today or datetime.date.today().isoformat()
    done, kept = [], []
    for p in files(root):
        v = read(p)
        records = list(v.get("records") or [])
        passes = live(records)
        if not passes:
            continue  # never passed live: nothing to carry
        rel = frm or passes[-1].get("release")  # the last real live pass, unless --from names one
        if not any(r.get("release") == rel for r in passes) or any(r.get("release") == rel and r.get("result") == "fail" for r in records):
            continue
        if any(r.get("release") == to and r.get("result") == "pass" for r in records):
            continue  # a live (or carried) pass for the new release already
        src = source(p, root)
        then = show(src.relative_to(root).as_posix(), rel)
        if then is None or not src.exists() or digest(then) != digest(src.read_bytes()):
            kept.append(p)  # changed since frm: needs its own live pass
            continue
        last = [r for r in passes if r.get("release") == rel][-1]
        records.append({"release": to, "date": today, "result": "pass", "test": last.get("test"), "carried_from": rel,
                        "source_sha256": digest(src.read_bytes()), "run": f"carried forward from {rel}: adapter code unchanged"})
        write(p, {"level": level(records, to), "records": records})
        done.append(p)
    return done, kept


def main(argv=None):
    p = argparse.ArgumentParser(prog="levels.py")
    sub = p.add_subparsers(dest="command", required=True)
    c = sub.add_parser("check")
    c.add_argument("--release")
    r = sub.add_parser("record")
    r.add_argument("--results", required=True)
    sub.add_parser("table")
    k = sub.add_parser("carry")
    k.add_argument("--from", dest="frm")
    k.add_argument("--to", required=True)
    a = p.parse_args(argv)
    if a.command == "carry":
        done, kept = carry(a.frm, a.to)
        for path in done:
            print("carried", path.relative_to(ROOT).as_posix())
        for path in kept:
            print("changed since its last live pass, needs a new one:", path.relative_to(ROOT).as_posix())
        return 0
    if a.command == "table":
        readme = ROOT / "README.md"
        readme.write_bytes(readme_with_table(readme.read_text(encoding="utf-8")).encode("utf-8"))
        print("README.md")
        return 0
    if a.command == "check":
        problems = check(a.release)
        for x in problems:
            print(x, file=sys.stderr)
        return 1 if problems else 0
    for path in record(json.loads(Path(a.results).read_text(encoding="utf-8"))):
        print(path.relative_to(ROOT).as_posix())
    return 0


if __name__ == "__main__":
    sys.exit(main())
