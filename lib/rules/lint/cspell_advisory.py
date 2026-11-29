# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# ruff: noqa: INP001 -- Standalone script, run by path.

"""Run cspell with unknown words treated as advisory."""

import re
import subprocess  # nosec B404
import sys

# Match the issue format used by private/cspell.sh.tpl.
ISSUE = re.compile(rb":[0-9]+:[0-9]+ - ")
UNKNOWN_WORD = re.compile(rb":[0-9]+:[0-9]+ - Unknown word \(")
ZERO_FILES = re.compile(rb"Files checked: 0([,. ]|$)")


def main(args: list[str]) -> int:
    """Forward cspell output and return the status after applying the policy."""
    # mise provides cspell on PATH. Pass each argument directly to it.
    result = subprocess.run(  # noqa: S603  # nosec B603, B607
        ["cspell", *args],  # noqa: S607
        capture_output=True,
        check=False,
    )
    sys.stdout.buffer.write(result.stdout)
    sys.stderr.buffer.write(result.stderr)

    lines = result.stdout.splitlines() + result.stderr.splitlines()
    if any(ZERO_FILES.search(line) for line in lines):
        return result.returncode or 1
    if result.returncode != 1:
        return result.returncode

    issues = [line for line in lines if ISSUE.search(line)]
    if issues and all(UNKNOWN_WORD.search(line) for line in issues):
        count = len(issues)
        noun = "word" if count == 1 else "words"
        sys.stderr.write(
            f"cspell: warning: {count} unknown {noun} found; advisory, not failing\n"
        )
        return 0
    return result.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
