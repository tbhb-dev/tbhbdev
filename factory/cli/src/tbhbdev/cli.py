"""The `tbhbdev` command: one subcommand per tool.

Each tool is a module of this package with a `main(argv, prog)` that returns
its exit status. `tbhbdev <tool> ARGS...` passes ARGS to it unchanged, with
`tbhbdev <tool>` as the program name in its messages. Tool modules are imported
lazily so invoking one tool or `--help`/`--version` does not load the rest.
"""

import os
import sys
lazy from collections.abc import Mapping, MutableMapping, Sequence

from tbhbdev import command as command_registry
from tbhbdev.command_table import Command, CommandTable
lazy from tbhbdev import (
    adr,
    agy,
    cue_runtime,
    escalate,
    issue,
    secret,
    version,
)
lazy from tbhbdev.admin import command as admin_command
lazy from tbhbdev.agent.bundle import stamp
lazy from tbhbdev.analytics import command as analytics_command
lazy from tbhbdev.bazel import command as bazel_command
lazy from tbhbdev.bazel import wrapper as bazel_wrapper
lazy from tbhbdev.loop_conform import command as loop_conform_command
lazy from tbhbdev.run_telemetry import tool_calls
lazy from tbhbdev.self_improve import command as self_improve_command
lazy from tbhbdev.session_archive import fetch

_RUN_LOG_ENV = "TBHBDEV_RUN_LOG"
_RUN_STAMP_DIR_ENV = "TBHBDEV_RUN_STAMP_DIR"

Tool = Command


def factory(argv: list[str], prog: str) -> int:
    """Run `loop self-improve`, or `loop conform` for any other `factory` args."""
    if argv[:2] == ["loop", "self-improve"]:
        return self_improve_command.main(argv[2:], prog)
    return loop_conform_command.main(argv, prog)


TOOLS: MutableMapping[str, Tool] = CommandTable(
    {
        "admin": lambda: admin_command.main,
        "adr": lambda: adr.main,
        "agy": lambda: agy.main,
        "analytics": lambda: analytics_command.main,
        "bazel": lambda: bazel_command.main,
        "bazel-wrapper": lambda: bazel_wrapper.main,
        "cue": lambda: cue_runtime.main,
        "escalate": lambda: escalate.main,
        "factory": lambda: factory,
        "issue": lambda: issue.main,
        "secret": lambda: secret.main,
        "session-archive": lambda: fetch.main,
        "tool-call": lambda: tool_calls.main,
    }
)
# Every registered command is a tool; `issue` is registered above so its module
# adds `import` to the `close` subcommands.
TOOLS.update(command_registry.COMMANDS)


def usage(tools: Mapping[str, Tool]) -> str:
    return (
        "usage: tbhbdev <tool> [args...]\n       tbhbdev --version\n\ntools:\n"
        + "".join(f"  {name}\n" for name in sorted(tools))
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Run the tool argv names, passing it the rest of argv."""
    args = list(sys.argv[1:] if argv is None else argv)
    # Keep hooks loaded by running sessions working across upgrades from
    # builds before 4203c38e.
    if args[:1] == ["alpha"]:
        args = args[1:]
    if os.environ.get(_RUN_LOG_ENV) and os.environ.get(_RUN_STAMP_DIR_ENV):
        stamp.record(args)
    if args and args[0] in {"-V", "--version"}:
        sys.stdout.write(version.line() + "\n")
        return 0
    if not args or args[0] in {"-h", "--help"}:
        stream = sys.stdout if args else sys.stderr
        stream.write(usage(TOOLS))
        return 0 if args else 2
    name, rest = args[0], args[1:]
    tool = TOOLS.get(name)
    if tool is None:
        sys.stderr.write(f"tbhbdev: unknown tool {name!r}\n{usage(TOOLS)}")
        return 2
    return tool(rest, f"tbhbdev {name}")
