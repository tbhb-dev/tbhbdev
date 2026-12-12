"""A bounded, forced-command SSH interface to one host run."""

import json
import os
import pwd
import shlex
import sys
from pathlib import Path

from tbhbdev.agent import build_info, process_group, runfiles
from tbhbdev.agent.model import NAME, Invalid

MACOS_LAUNCH_KEY = Path("/Library/Application Support/tbhbdev/agent-launch/id_ed25519")
LINUX_LAUNCH_KEY = Path("/etc/tbhbdev/agent-launch/id_ed25519")
COMMAND_WORDS = 2


def command(arguments: list[str]) -> tuple[str, str]:
    if pwd.getpwuid(os.getuid()).pw_name != "agent":
        message = "requires agent account"
        raise Invalid(message)
    # A forced command passes the verb in SSH_ORIGINAL_COMMAND. A plain login
    # passes it as arguments: `ssh-serve result NAME`.
    words = arguments or shlex.split(os.environ["SSH_ORIGINAL_COMMAND"])
    if len(words) != COMMAND_WORDS or words[0] not in ("result", "kill"):
        message = "expected result NAME or kill NAME"
        raise Invalid(message)
    if not NAME.fullmatch(words[1]):
        message = "invalid run name"
        raise Invalid(message)
    return words[0], words[1]


def optional(path: Path) -> str | None:
    try:
        return path.read_text()
    except FileNotFoundError:
        return None


def result(files: runfiles.RunFiles) -> int:
    rc = optional(files.exit_code_path())
    log = optional(files.path("log")) or ""
    print(
        json.dumps(
            {
                **build_info.identities(),
                "v": 1,
                "name": files.name,
                "exit_code": None if rc is None else int(rc),
                "state": optional(files.path("phase")),
                "report": optional(files.path("out.final")),
                "log_tail": "".join(log.splitlines(keepends=True)[-200:]),
                "branch": optional(files.path("branch")),
                "pr": optional(files.path("pr")),
                "head": optional(files.path("head")),
            }
        )
    )
    return 0


def kill(files: runfiles.RunFiles) -> int:
    if files.exit_code_path().exists():
        print("already finished")
        return 0
    return process_group.kill_recorded(files, process_group.read_record(files))


def main(arguments: list[str], _prog: str) -> int:
    try:
        verb, name = command(arguments)
        files = runfiles.RunFiles(
            runfiles.state_home(Path.home()) / "tbhbdev" / "agent-runs", name
        )
        if not files.path("request.json").exists():
            return 3
        return result(files) if verb == "result" else kill(files)
    except Invalid as exc:
        print(f"ssh-serve: refused: {exc}", file=sys.stderr)
        return 2
    except OSError, ValueError, TypeError, KeyError, RecursionError:
        # Never echo untrusted JSON or an exception that might contain its token.
        print("ssh-serve: refused: invalid command or run data", file=sys.stderr)
        return 2
