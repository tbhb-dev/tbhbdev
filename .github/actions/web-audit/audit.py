# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Audit every tracked pnpm, uv and npm lockfile for known advisories.

With --base, fail only for an advisory that a changed lockfile has and the same
lockfile at the base doesn't. Without it, fail for any advisory and for an
expired ignore.
"""

import argparse
import datetime
import json
import subprocess  # nosec B404
import sys
import tempfile
import tomllib
from pathlib import Path

PNPM = ["bazel", "run", "--config=ci", "@tbhb_rules_typescript//:pnpm_audit", "--"]
UV = ["uv", "audit", "--frozen", "--preview-features", "audit-command,json-output"]


def pnpm(report):
    return {
        (a["github_advisory_id"] or a["url"], a["module_name"])
        for a in report["advisories"].values()
    }


def uv(report):
    return {(v["id"], v["dependency"]["name"]) for v in report["vulnerabilities"]}


def npm(report):
    return {
        (via["url"].rsplit("/", 1)[-1], via["name"])
        for entry in report["vulnerabilities"].values()
        for via in entry["via"]
        if isinstance(via, dict)
    }


# By lockfile name: the command, which takes the directory last, and the parser.
AUDITORS = {
    "pnpm-lock.yaml": ([*PNPM, "--json", "--dir"], pnpm),
    "uv.lock": ([*UV, "--output-format", "json", "--directory"], uv),
    "package-lock.json": (
        ["npm", "audit", "--package-lock-only", "--json", "--prefix"],
        npm,
    ),
}
AUDITORS["npm-shrinkwrap.json"] = AUDITORS["package-lock.json"]


def git(*args):
    return subprocess.check_output(["git", *args], text=True).splitlines()


def audit(tree, lock):
    """Return the lock's (advisory, package) pairs, or None when the audit failed."""
    command, parse = AUDITORS[Path(lock).name]
    result = subprocess.run(
        [*command, str(tree / Path(lock).parent)],
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        found = parse(json.loads(result.stdout))
    except ValueError, KeyError, TypeError, AttributeError:
        found = None
    # A nonzero exit that names no advisory is a failure of another kind.
    if found is None or (result.returncode and not found):
        print(result.stdout, result.stderr, sep="\n")
        return None
    return found


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", help="commit to compare the changed lockfiles with")
    parser.add_argument("--findings", type=Path, help="file to write failures to")
    parser.add_argument(
        "--ignores", type=Path, default=Path(__file__).with_name("ignores.toml")
    )
    args = parser.parse_args()

    today = datetime.datetime.now(datetime.UTC).date()
    ignores = tomllib.loads(args.ignores.read_text()).get("ignore", [])
    ignored = {(i["lock"], i["id"]) for i in ignores if today < i["until"]}
    locks = [
        path
        for path in git("ls-files")
        if Path(path).name in AUDITORS and "testdata" not in Path(path).parts
    ]
    changed = set(git("diff", "--name-only", args.base, "HEAD")) if args.base else set()
    failures = []
    if not args.base:
        failures = [
            f"{i['lock']}: the ignore of {i['id']} ended on {i['until']}"
            for i in ignores
            if today >= i["until"]
        ]

    with tempfile.TemporaryDirectory() as temp:
        base_tree = Path(temp) / "base"
        if changed.intersection(locks):
            git("worktree", "add", "--quiet", "--detach", str(base_tree), args.base)
        for lock in locks:
            print(f"== {lock} ==", flush=True)
            found = audit(Path.cwd(), lock)
            if found is None:
                failures.append(f"{lock}: the audit failed")
                continue
            found = {f for f in found if (lock, f[0]) not in ignored}
            new = found if not args.base else set()
            if lock in changed:
                old = set()
                if git("ls-tree", "--name-only", args.base, "--", lock):
                    # An unreadable base counts as clean, so nothing slips by.
                    old = audit(base_tree, lock) or set()
                new = found - old
            for advisory, package in sorted(found):
                line = f"{lock}: {advisory} in {package}"
                if (advisory, package) in new:
                    failures.append(line)
                else:
                    print(f"not from this change: {line}")
        if base_tree.exists():
            git("worktree", "remove", "--force", str(base_tree))

    for failure in failures:
        print(f"failed: {failure}")
    if failures and args.findings:
        args.findings.write_text("".join(f"- {f}\n" for f in failures))
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
