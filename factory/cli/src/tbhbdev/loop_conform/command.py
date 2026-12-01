"""`tbhbdev factory loop conform LOOP`: run the MUST checks and report them.

Each check prints one line, `ID CRITERIA RESULT REASON`, then one `SUMMARY` line
counts the results. A MUST check with no implementation reports `SKIP`, and a
`SKIP` fails the run unless `--allow-skip` names that check.

Exit status: 0 when every MUST check passes, 1 on a failure or a skip no
`--allow-skip` names, 2 when the loop or a check's input is unreadable, 64 on a
usage error.
"""

import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from tbhbdev.gh_app import args as gh_app_args
from tbhbdev.loop_conform import criteria

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

USAGE = "usage: {prog} loop conform LOOP [--allow-skip CHECK]...\n"
EXIT_FAIL = 1
EXIT_UNREADABLE = 2
EXIT_USAGE = 64

Status = Literal["PASS", "FAIL", "SKIP"]


@dataclass(frozen=True)
class Result:
    status: Status
    reason: str


# Check ID to the function that runs it against the loop path. A check with no
# entry is not built yet and reports SKIP.
CHECKS: dict[str, Callable[[Path], Result]] = {}


def run_check(check: criteria.Check, loop: Path) -> Result:
    """Run one check, or report SKIP when it is not built."""
    function = CHECKS.get(check["id"])
    if function is None:
        return Result("SKIP", "check not built")
    return function(loop)


def parse(argv: Sequence[str]) -> tuple[Path, set[str]]:
    """Return the loop path and the allowed skips.

    Raises:
        gh_app_args.UsageError: ARGV is not `loop conform LOOP [--allow-skip ID]...`.
    """
    if list(argv[:2]) != ["loop", "conform"]:
        message = "expected `loop conform LOOP`"
        raise gh_app_args.UsageError(message)
    parser = gh_app_args.Parser(add_help=False)
    parser.add_argument("loop")
    parser.add_argument("--allow-skip", action="append", default=[])
    ns = parser.parse_args(argv[2:])
    return Path(ns.loop), set(ns.allow_skip)


def main(argv: Sequence[str], prog: str = "tbhbdev factory") -> int:
    """Run the MUST checks against a loop and print the report."""
    try:
        loop, allowed = parse(argv)
    except gh_app_args.UsageError as error:
        sys.stderr.write(f"{prog}: {error}\n{USAGE.format(prog=prog)}")
        return EXIT_USAGE
    checks = criteria.must_checks(criteria.load())
    unknown = allowed - {check["id"] for check in checks}
    if unknown:
        sys.stderr.write(
            f"{prog}: --allow-skip names no MUST check: {', '.join(sorted(unknown))}\n"
        )
        return EXIT_USAGE
    if not loop.exists():
        sys.stderr.write(f"{prog}: cannot read {loop}\n")
        return EXIT_UNREADABLE
    counts = Counter[str]()
    failed = False
    for check in checks:
        try:
            result = run_check(check, loop)
        except OSError as error:
            sys.stderr.write(f"{prog}: {check['id']}: cannot read input: {error}\n")
            return EXIT_UNREADABLE
        counts[result.status] += 1
        failed |= result.status == "FAIL" or (
            result.status == "SKIP" and check["id"] not in allowed
        )
        line = f"{check['id']} {','.join(check['criteria'])} {result.status}"
        sys.stdout.write(f"{line} {result.reason}\n")
    sys.stdout.write(
        f"SUMMARY pass={counts['PASS']} fail={counts['FAIL']} skip={counts['SKIP']}\n"
    )
    return EXIT_FAIL if failed else 0
