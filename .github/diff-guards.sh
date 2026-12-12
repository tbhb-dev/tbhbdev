#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Fails a pull request diff that adds a statement to a package __init__.py, or
# raises a ceiling in a Bazel file without a design reason in the pull request
# body. A design reason is a line of the body that starts with "Design reason:"
# and gives a reason after it.
#
# Usage: diff-guards.sh BASE HEAD BODY_FILE
# Run it inside the repository, with BASE and HEAD as commits.

set -euo pipefail

(($# == 3)) || {
  echo 'Usage: diff-guards.sh BASE HEAD BODY_FILE' >&2
  exit 2
}

exec python3 -I - "$@" <<'PY'
import ast
import re
import subprocess
import sys

base, head, body_file = sys.argv[1:]


def git(*args):
    done = subprocess.run(["git", *args], capture_output=True, text=True, check=False)
    return done.stdout if done.returncode == 0 else ""


def statements(source):
    """Count the statements of a module, leaving out its docstring."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return 0
    docstring = tree.body[:1] if ast.get_docstring(tree) is not None else []
    return sum(isinstance(n, ast.stmt) for n in ast.walk(tree)) - len(docstring)


def changed(pattern):
    names = git("diff", "--name-only", "--diff-filter=AM", f"{base}...{head}")
    return [n for n in names.splitlines() if re.search(pattern, n)]


def numbers(source):
    """Map each `key: number` or `key = number` line to its value and target."""
    found, target = {}, ""
    for line in source.splitlines():
        name = re.match(r'\s*name\s*=\s*"([^"]+)"', line)
        target = name.group(1) if name else target
        pair = re.match(r'\s*"?([\w.\-]+)"?\s*[:=]\s*(\d+)\s*,?\s*$', line)
        if pair:
            found[(target, pair.group(1))] = int(pair.group(2))
    return found


CEILING = re.compile(r"ceiling|budget|limit|max|reach|complexity|median", re.I)
errors = []

for path in changed(r"(^|/)__init__\.py$"):
    before = statements(git("show", f"{base}:{path}"))
    after = statements(git("show", f"{head}:{path}"))
    if after > before:
        errors.append(f"{path}: a package __init__.py holds a docstring only.")

with open(body_file, encoding="utf-8") as handle:
    reasoned = re.search(r"^Design reason:\s*\S", handle.read(), re.M)
if not reasoned:
    for path in changed(r"(^|/)(BUILD\.bazel|[^/]+\.bzl)$"):
        old = numbers(git("show", f"{base}:{path}"))
        for key, value in numbers(git("show", f"{head}:{path}")).items():
            if value > old.get(key, value) and CEILING.search(" ".join(key)):
                errors.append(
                    f"{path}: {key[1]} rises from {old[key]} to {value}; "
                    "add a 'Design reason:' line to the pull request body."
                )

for error in errors:
    print(f"::error::{error}", file=sys.stderr)
sys.exit(1 if errors else 0)
PY
