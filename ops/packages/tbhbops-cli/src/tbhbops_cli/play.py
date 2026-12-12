"""Check or apply an Ansible play from this checkout."""

import json
import os
import re
import stat
import subprocess  # nosec B404: argv lists only, no shell
from pathlib import Path
from typing import TYPE_CHECKING, TextIO
lazy import argparse
lazy from collections.abc import Callable, Mapping, Sequence

from tbhbops_cli.common import CliError

if TYPE_CHECKING:
    from tbhbops_cli.cli import System

type Stream = Callable[[Sequence[str], Mapping[str, str], Callable[[str], None]], int]

INVENTORY_ENV = "TBHBOPS_INVENTORY_DIR"
REFUSAL_EXIT = 2
TASK_RE = re.compile(r"^(?:TASK|RUNNING HANDLER) \[(?P<name>.+)\](?:\s*\*+)?\s*$")
CHANGED_RE = re.compile(r"^changed:\s*\[(?P<host>[^\]]+)\]")
RECAP_HEADER_RE = re.compile(r"^PLAY RECAP(?:\s*\*+)?\s*$")
RECAP_LINE_RE = re.compile(r"^\S+\s*:\s*ok=\d+\b")


def stream_process(
    argv: Sequence[str], env: Mapping[str, str], on_line: Callable[[str], None]
) -> int:
    """Run ARGV with ENV, stream output lines to ON_LINE, and return exit status."""
    with subprocess.Popen(  # nosec B603: explicit argv list, no shell
        argv,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    ) as process:
        assert process.stdout is not None  # nosec B101: PIPE guarantees a stream
        for line in process.stdout:
            on_line(line)
        return process.wait()


def parser(groups: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the `tbhbops play` command."""
    cmd = groups.add_parser(
        "play",
        help="check or apply an Ansible play from this checkout",
        description=(
            "Install pinned Ansible collections when missing, then run an Ansible"
            " playbook in check-and-diff mode by default. Pass --apply to apply."
        ),
    )
    cmd.add_argument(
        "playbook",
        metavar="PLAYBOOK",
        help="playbook path or bare name under ops/ansible/playbooks/",
    )
    cmd.add_argument(
        "--limit",
        required=True,
        metavar="PATTERN",
        help="host or group pattern; required and cannot be empty or 'all'",
    )
    cmd.add_argument(
        "--inventory-dir",
        metavar="DIR",
        help=f"inventory directory with hosts.yml; overrides {INVENTORY_ENV}",
    )
    cmd.add_argument(
        "--vars-file",
        metavar="PATH",
        help="caller-owned 0600 extra variables file; suppresses playbook output",
    )
    cmd.add_argument(
        "--apply", action="store_true", help="apply changes instead of --check --diff"
    )


def _ensure_collections(
    ansible_dir: Path, env: Mapping[str, str], system: System, out: TextIO
) -> int:
    lock = json.loads((ansible_dir / "requirements.lock.json").read_text("utf-8"))
    root = ansible_dir / "collections/ansible_collections"
    if all(
        (root / ns / name).is_dir()
        for fqcn in lock["collections"]
        for ns, _, name in (fqcn.partition("."),)
    ):
        out.write("collections: present, skipping install\n")
        return 0

    def emit(line: str) -> None:
        out.write(line)
        out.flush()

    uv = ["uv", "run", "--project", str(ansible_dir)]
    install = ["ansible-galaxy", "collection", "install"]
    return system.stream(
        [
            *uv,
            *install,
            "-r",
            str(ansible_dir / "requirements.yml"),
            "-p",
            str(ansible_dir / "collections"),
        ],
        env,
        emit,
    )


def _stream_playbook(
    argv: Sequence[str], env: Mapping[str, str], system: System, out: TextIO
) -> int:
    current_task: str | None = None
    changed: dict[str, list[str]] = {}

    def on_line(line: str) -> None:
        nonlocal current_task
        out.write(line)
        out.flush()
        stripped = line.rstrip("\r\n")
        if task_match := TASK_RE.match(stripped):
            current_task = task_match.group("name")
            return
        if (changed_match := CHANGED_RE.match(stripped)) and current_task is not None:
            host = changed_match.group("host")
            hosts = changed.setdefault(current_task, [])
            if host not in hosts:
                hosts.append(host)

    status = system.stream(argv, env, on_line)
    if not changed:
        out.write("changed tasks: none\n")
    else:
        out.write("changed tasks:\n")
        out.writelines(
            f"  {task} ({', '.join(hosts)})\n" for task, hosts in changed.items()
        )
    return status


def _stream_recap(
    argv: Sequence[str], env: Mapping[str, str], system: System, out: TextIO
) -> int:
    in_recap = False

    def on_line(line: str) -> None:
        nonlocal in_recap
        stripped = line.rstrip("\r\n")
        if RECAP_HEADER_RE.match(stripped):
            in_recap = True
            return
        if in_recap and RECAP_LINE_RE.match(stripped):
            out.write(line if line.endswith("\n") else f"{line}\n")
            out.flush()

    return system.stream(argv, env, on_line)


def dispatch(args: argparse.Namespace, system: System, out: TextIO, err: TextIO) -> int:
    """Validate arguments, ensure collections, and run the playbook."""
    limit = args.limit.strip()
    if limit.lower() in {"", "all"}:
        err.write(
            "tbhbops play: --limit must name a host or group, not empty or 'all'\n"
        )
        return REFUSAL_EXIT

    raw_inv = (
        args.inventory_dir
        if args.inventory_dir is not None
        else system.env.get(INVENTORY_ENV)
    )
    if not raw_inv:
        err.write(
            f"tbhbops play: missing inventory directory: pass --inventory-dir or set {INVENTORY_ENV}\n"
        )
        return REFUSAL_EXIT

    inventory_dir = system.cwd / Path(raw_inv).expanduser()
    hosts_file = inventory_dir / "hosts.yml"
    if not hosts_file.is_file():
        err.write(f"tbhbops play: missing hosts.yml in {inventory_dir}\n")
        return REFUSAL_EXIT

    extra_vars: list[str] = []
    if args.vars_file is not None:
        vars_file = system.cwd / os.path.expanduser(args.vars_file)
        try:
            info = vars_file.lstat()
        except OSError as exc:
            err.write(f"tbhbops play: could not access --vars-file: {exc.strerror}\n")
            return REFUSAL_EXIT
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.geteuid()
            or stat.S_IMODE(info.st_mode) != 0o600
        ):
            err.write(
                "tbhbops play: --vars-file must be a regular file owned by the caller with mode 0600\n"
            )
            return REFUSAL_EXIT
        extra_vars = ["-e", f"@{vars_file}"]

    try:
        git_cmd = ["git", "-C", str(system.cwd), "rev-parse", "--show-toplevel"]
        repo_root = Path(system.run(git_cmd).strip())
    except CliError as exc:
        err.write(f"tbhbops play: {exc}\n")
        return REFUSAL_EXIT

    ansible_dir = repo_root / "ops/ansible"
    candidate = Path(args.playbook)
    playbook_path = (
        ansible_dir / f"playbooks/{args.playbook}.yml"
        if len(candidate.parts) == 1 and not candidate.suffix
        else system.cwd / candidate
    )

    out.write(f"mode: {'apply' if args.apply else 'check-and-diff'}\n")

    child_env = dict(system.env)
    child_env.pop("SSH_AUTH_SOCK", None)
    child_env["ANSIBLE_CONFIG"] = str(ansible_dir / "ansible.cfg")

    install_status = _ensure_collections(ansible_dir, child_env, system, out)
    if install_status != 0:
        return install_status

    uv = ["uv", "run", "--project", str(ansible_dir), "ansible-playbook"]
    flags = ["--limit", limit, *([] if args.apply else ["--check"]), "--diff"]
    argv = [*uv, "-i", str(hosts_file), str(playbook_path), *flags, *extra_vars]
    if extra_vars:
        # Ansible can include extra variables in task output, diffs, and errors.
        child_env["ANSIBLE_NO_LOG"] = "true"
        child_env["ANSIBLE_LOG_PATH"] = os.devnull
        out.write("playbook output suppressed for --vars-file\n")
        return _stream_recap(argv, child_env, system, out)
    return _stream_playbook(argv, child_env, system, out)
