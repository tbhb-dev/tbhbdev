"""Dispatch the agent coordinator and host commands."""

import sys
from typing import TYPE_CHECKING

from tbhbdev import telemetry, userconfig
from tbhbdev.agent import admission, app_server, settings, ssh_serve, sweep
from tbhbdev.agent import windows_run as windows
from tbhbdev.agent.bundle import run
from tbhbdev.agent.driver import arguments
from tbhbdev.agent.driver import dispatch as coordinator
from tbhbdev.agent.driver.decisions.steering import CLAUDE_UNAVAILABLE
from tbhbdev.agent.launch import command as launch_command
from tbhbdev.agent.model import Invalid
from tbhbdev.agent.run_host import configuration
from tbhbdev.support import arguments as parsing

if TYPE_CHECKING:
    import argparse


def main(argv: list[str], prog: str) -> int:
    host_commands = {
        "launch": launch_command.main,
        "run": run.main,
        "send-host": app_server.main,
        "ssh-serve": ssh_serve.main,
        "check-slot": admission.main,
        "admitted": admission.count_main,
        "sweep": sweep.main,
        "windows": windows.main,
    }
    if argv and argv[0] in host_commands:
        verb, *host_argv = argv
        command = host_commands[verb]
        command_prog = f"{prog} {verb}"
        if verb not in {"launch", "run"}:
            return command(host_argv, command_prog)

        def invoke() -> int:
            try:
                return command(host_argv, command_prog)
            except Invalid as exc:
                sys.stderr.write(f"{command_prog}: {exc}\n")
                return 1

        if verb == "launch":
            return telemetry.command("launch", invoke)
        return invoke()
    args = parsing.parse(arguments.parser(prog), argv) if argv else None
    if isinstance(args, int):
        return args
    return dispatch(args, prog)


def dispatch(args: argparse.Namespace | None, prog: str) -> int:
    if args is not None and args.verb == "send" and args.harness == "claude":
        print(CLAUDE_UNAVAILABLE, file=sys.stderr)
        return 1
    try:
        loaded = settings.load()
        if args is None:
            configuration.check_config(loaded)
            print(f"{prog}: configuration valid")
            return 0
        return coordinator.dispatch(loaded, args)
    except (userconfig.ConfigError, OSError, ValueError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 1
