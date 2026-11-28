"""Argument parsing for the agent coordinator."""

import argparse

from tbhbdev.alpha.agent.decisions import config
from tbhbdev.alpha.agent.model import Os
from tbhbdev.identity import worker_identity


def duration(text: str) -> int:
    value = config.parse_duration(text)
    if value is None:
        message = "must be bare seconds or a number ending in s, m or h, up to 7 days"
        raise argparse.ArgumentTypeError(message)
    return value


def parser(prog: str) -> argparse.ArgumentParser:
    command = argparse.ArgumentParser(prog=prog)
    verbs = command.add_subparsers(dest="verb", required=True)
    execute = verbs.add_parser("exec", help="launch a headless run")
    target = execute.add_mutually_exclusive_group()
    target.add_argument("--host", help="launch on this configured host")
    target.add_argument(
        "--os",
        type=Os,
        choices=list(Os),
        default=Os.LINUX,
        help="OS for automatic host selection (default: linux)",
    )
    execute.add_argument("--repo", required=True)
    execute.add_argument("--ref")
    execute.add_argument(
        "--fetch-ref",
        action="append",
        default=[],
        metavar="REF",
        help="fetch refs/heads/<branch> as origin/fetched/heads/<branch> or "
        "refs/pull/N/head as origin/fetched/pull/N/head (repeat up to 8 times; "
        "any profile)",
    )
    execute.add_argument(
        "--start-ref",
        metavar="REF",
        help="start at a refs/heads/<branch> also listed with --fetch-ref "
        "and fast-forward that branch without opening a pull request "
        "(build profile only; excludes the default branch)",
    )
    execute.add_argument(
        "--harness",
        choices=("codex", "claude", "agy"),
        default="codex",
        help="harness to launch: Codex, Claude or agy",
    )
    execute.add_argument(
        "--allow-non-gemini",
        action="store_true",
        help="let agy run a non-Gemini model ID",
    )
    execute.add_argument(
        "--ignore-limits",
        action="store_true",
        help=(
            "launch on a named host although its load, memory, memory pressure or swap "
            "exceeds its limits"
        ),
    )
    execute.add_argument(
        "--expect-commit",
        action=argparse.BooleanOptionalAction,
        help="require a new commit and a push (default for builds); "
        "--no-expect-commit waives both and the Stop hook accepts a clean build",
    )
    accounts = execute.add_mutually_exclusive_group()
    accounts.add_argument("--account")
    accounts.add_argument("--ops", dest="account", action="store_const", const="ops")
    execute.add_argument(
        "--model",
        required=True,
        help="full model ID. agy requires a gemini-* ID such as gemini-4-argon-high. "
        "Claude requires a full ID such as claude-opus-5-5",
    )
    execute.add_argument("--effort", required=True)
    execute.add_argument("--profile", choices=("build", "review"), required=True)
    execute.add_argument("--reason")
    execute.add_argument("--claude-profile")
    execute.add_argument(
        "--unsandboxed",
        help="authorization: owner/repo#N or operator-chat-YYYY-MM-DD",
    )
    execute.add_argument("--timeout", type=duration)
    execute.add_argument("--schema")
    execute.add_argument(
        "--steer", action="store_true", help="enable steering for a Codex build"
    )
    execute.add_argument("--class", dest="class_")
    execute.add_argument("--variant")
    execute.add_argument("--role")
    execute.add_argument(
        "--worker-workflow",
        type=worker_identity.workflow,
        metavar="ID",
        help="launch as worker/ID: the caller must descend from the "
        "executable in the config's [agent.worker] table (no tmux pane)",
    )
    execute.add_argument("name")
    execute.add_argument("prompt_file")
    for verb in ("wait", "status", "kill", "clean", "keep", "log", "diff"):
        sub = verbs.add_parser(verb)
        sub.add_argument("name")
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
    verbs.add_parser(
        "signing-parity", help="check each host's signing key is registered"
    )
    heal = verbs.add_parser("heal", help="bring named hosts to the latest CLI build")
    heal.add_argument("hosts", nargs="+", metavar="HOST")
    return command
