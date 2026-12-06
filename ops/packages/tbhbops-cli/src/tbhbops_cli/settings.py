"""Deploy the managed agent settings from the 1Password Connect server.

The command reads the agent's provisioned Connect token, a mode 0600 file that is
never a symlink and is owned by root or the agent account, fetches the settings
document from the shared vault that token reads and writes it as root. Check mode reports
the proposed change and writes nothing. Its standalone ``changed`` line is what
the Ansible role reads.
"""

import difflib
import json
import os
import pwd
import stat
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, TextIO
lazy import argparse

from tbhbops.deploy.protocol import RefusalError

from tbhbops_cli import connect, deploy
from tbhbops_cli.common import CliError, Http, Run

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tbhbops_cli.cli import System

# The token the Linux installer leaves for the agent; its grants reach host-0-shared.
TOKEN_OWNER = "agent"  # nosec B105
TOKEN_FILE = Path(  # nosec B105
    f"/home/{TOKEN_OWNER}/.config/tbhbdev/secrets/connect-token"
)
TARGET = Path("/etc/claude-code/managed-settings.json")
REFERENCE = "op:\x2f/host-0-shared/agent-managed-settings/settings"
UNSAFE = "token_file: Credential file is unavailable or unsafe"  # nosec B105
BAD_ITEM = "the settings item is unavailable or not a JSON object"
PRIVATE_MODE = 0o600
PUBLIC_MODE = 0o644
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


def parser(groups: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    top = groups.add_parser("settings", help="the managed agent settings")
    commands = top.add_subparsers(dest="command", required=True)
    sync = commands.add_parser(
        "sync", help="write the managed agent settings; run as root"
    )
    sync.add_argument(
        "--check",
        action="store_true",
        help="report the proposed change and write nothing",
    )
    sync.add_argument(
        "--token-file",
        type=Path,
        default=TOKEN_FILE,
        help=f"the Connect token file, mode 0600 and never a symlink; {TOKEN_FILE}",
    )


def owners() -> set[int]:
    """The accounts that may own the token: the caller, root and the agent."""
    found = {0, os.geteuid()}
    try:
        found.add(pwd.getpwnam(TOKEN_OWNER).pw_uid)
    except KeyError:
        pass
    return found


def read_token(path: Path) -> str:
    """Read the token after checking the opened directory and file."""
    allowed = owners()
    try:
        directory = os.open(path.parent, DIRECTORY_FLAGS)
        try:
            parent = os.fstat(directory)
            if parent.st_uid not in allowed or parent.st_mode & 0o022:
                raise CliError(UNSAFE)
            descriptor = os.open(path.name, FILE_FLAGS, dir_fd=directory)
        finally:
            os.close(directory)
        with os.fdopen(descriptor, "rb") as stream:
            found = os.fstat(stream.fileno())
            if (
                not stat.S_ISREG(found.st_mode)
                or stat.S_IMODE(found.st_mode) != PRIVATE_MODE
                or found.st_uid not in allowed
            ):
                raise CliError(UNSAFE)
            token = stream.read().decode().strip()
    except OSError, UnicodeError:
        raise CliError(UNSAFE) from None
    if not token:
        raise CliError(UNSAFE)
    return token


def fetch(env: Mapping[str, str], http: Http, run: Run, token: str, ref: str) -> str:
    """Return the settings document as stable JSON text."""
    host = connect.host_url(env.get("OP_CONNECT_HOST"), run)
    server = connect.Connect(http, host, token)
    try:
        document = json.loads(deploy.resolve(server, ref))
    except RefusalError, ValueError:
        raise CliError(BAD_ITEM) from None
    if not isinstance(document, dict):
        raise CliError(BAD_ITEM)
    return json.dumps(document, indent=2, sort_keys=True) + "\n"


def write(path: Path, text: str) -> None:
    """Replace PATH atomically with TEXT, never following a link at PATH."""
    try:
        path.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=".managed-")
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
                os.fchmod(stream.fileno(), PUBLIC_MODE)
                stream.write(text)
            Path(name).replace(path)
        except OSError:
            Path(name).unlink(missing_ok=True)
            raise
    except OSError:
        message = "cannot write the managed settings"
        raise CliError(message) from None


def sync(
    env: Mapping[str, str],
    http: Http,
    run: Run,
    euid: int,
    out: TextIO,
    *,
    token_file: Path,
    ref: str,
    target: Path,
    check: bool,
) -> None:
    """Write the settings at TARGET, or only report the change when CHECK."""
    if euid != 0 and not check:
        message = "writing managed settings requires root; --check compares only"
        raise CliError(message)
    text = fetch(env, http, run, read_token(token_file), ref)
    try:
        current = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        current = ""
    except OSError, UnicodeError:
        message = "cannot read the managed settings"
        raise CliError(message) from None
    if current == text:
        out.write("current\n")
    elif check:
        out.writelines(
            difflib.unified_diff(
                current.splitlines(keepends=True),
                text.splitlines(keepends=True),
                fromfile=str(target),
                tofile="proposed",
            )
        )
        out.write("would change\n")
    else:
        write(target, text)
        out.write("changed\n")


def dispatch(args: argparse.Namespace, system: System, out: TextIO) -> int:
    sync(
        system.env,
        system.http,
        system.run,
        system.euid,
        out,
        token_file=args.token_file,
        ref=REFERENCE,
        target=TARGET,
        check=args.check,
    )
    return 0
