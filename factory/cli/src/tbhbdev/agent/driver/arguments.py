"""Argument parsing for the agent coordinator."""

import argparse


def parser(prog: str) -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(prog=prog)
    verbs = command.add_subparsers(dest="verb", required=True)
    for verb in ("wait", "status", "collect", "kill", "clean", "keep", "log", "diff"):
        sub = verbs.add_parser(verb)
        sub.add_argument("name")
        if verb == "status":
            sub.add_argument(
                "--json", action="store_true", help="print the run's state as JSON"
            )
        if verb == "log":
            sub.add_argument("-n", type=int, default=10)
        if verb == "diff":
            sub.add_argument(
                "--patch", action="store_true", help="export commits for git am"
            )
        if verb == "clean":
            sub.add_argument("--force", action="store_true")
    send = verbs.add_parser("send", help="steer an active Codex run")
    send.add_argument("--harness", choices=("codex", "claude"))
    send.add_argument("name", metavar="RUN")
    send.add_argument("message", metavar="MESSAGE")
    heal = verbs.add_parser("heal", help="bring named hosts to the latest CLI build")
    heal.add_argument("hosts", nargs="+", metavar="HOST")
    verbs.add_parser("windows", help="launch, check, or stop a run on Windows")
    return command
