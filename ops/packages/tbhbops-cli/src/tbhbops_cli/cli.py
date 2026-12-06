"""The tbhbops command.

    tbhbops gitleaks generate [--dry-run] [--out PATH]
    tbhbops connect token-commands [--host H ...] [--ops-session H]
                                  [--runner-vm H ...] [--dry-run]
    tbhbops connect check [--host H] [--ops-controller] [--inventory PATH]
    tbhbops o11y init --data-dir PATH [--dry-run]
    tbhbops o11y render --source PATH --out PATH [--config-root ABSOLUTE_PATH]
    tbhbops o11y validate --source PATH
    tbhbops settings sync [--check] [--token-file PATH]

Run `tbhbops gitleaks generate --help` for the settings it reads.
"""

import argparse
import os
import secrets
import socket
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO
lazy from collections.abc import Callable, Mapping

from tbhbops import dns_smoke

from tbhbops_cli import (
    cli_connect,
    config,
    connect,
    deploy,
    gitleaks,
    inventory,
    play,
    s3,
    settings,
    sources,
)
from tbhbops_cli.cli_connect import check, token_commands
from tbhbops_cli.common import CliError, Http, Run, https_request
from tbhbops_cli.o11y import command as o11y_command
from tbhbops_cli.o11y import filesystem
from tbhbops_cli.o11y.http import AdminHttp, LocalAdminHttp, LocalHttp
from tbhbops_cli.o11y.http import Http as ReceiptHttp
from tbhbops_cli.o11y.ports import LocalPorts, Ports
from tbhbops_cli.o11y.runner import Runner, SubprocessRunner

PROG = "tbhbops"

_SETTINGS = "\n".join(f"  {name}\n      {use}" for name, use in config.ENVIRONMENT)
EPILOG = f"""\
Environment (no token is ever printed):
{_SETTINGS}
  {config.WRITE_TOKEN} (optional)
      a host's own Connect token that writes only the scan config item's vault;
      when set, {config.OP_TOKEN} only lists the vaults and this one writes

Until the two tokens exist, @tbhb runs this command under their own session.

The hosts come from the Ansible inventory, ansible/inventory/, found from the
current directory. The owners, the 1Password account, the Connect server and
the optional [gitleaks] item_ref come from the tbhbdev config,
$XDG_CONFIG_HOME/tbhbdev/config.toml.
"""


@dataclass(frozen=True)
class System:
    """What the command touches outside its arguments. Tests replace it."""

    env: Mapping[str, str]
    http: Http
    run: Run
    cwd: Path
    words: Path
    now: datetime
    hostname: str
    monotonic: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    egid: int = field(default_factory=filesystem.effective_gid)
    euid: int = field(default_factory=filesystem.effective_uid)
    filesystem: filesystem.Filesystem = field(
        default_factory=filesystem.LocalFilesystem
    )
    choice: Callable[[str], str] = secrets.choice
    runner: Runner = field(default_factory=SubprocessRunner)
    receipt_http: ReceiptHttp = field(default_factory=LocalHttp)
    admin_http: AdminHttp = field(default_factory=LocalAdminHttp)
    epoch: Callable[[], float] = time.time
    random_bytes: Callable[[int], bytes] = secrets.token_bytes
    platform: str = sys.platform
    engine_hostname: str = field(default_factory=socket.gethostname)
    ports: Ports = field(default_factory=LocalPorts)
    stream: play.Stream = play.stream_process


def real_system() -> System:
    """This process's environment, network, files, clock and host name."""
    return System(
        os.environ,
        https_request,
        sources.run_command,
        Path.cwd(),
        sources.WORDS,
        datetime.now(UTC),
        socket.gethostname().partition(".")[0].lower(),
    )


def parser() -> argparse.ArgumentParser:
    """Return the command-line parser."""
    top = argparse.ArgumentParser(prog=PROG, description="The tbhb-dev/tbhbdev tools.")
    groups = top.add_subparsers(dest="group", required=True)
    deploy.parser(groups)
    leaks = groups.add_parser("gitleaks", help="the private gitleaks config")
    commands = leaks.add_subparsers(dest="command", required=True)
    generate = commands.add_parser(
        "generate",
        help="generate the private gitleaks config and write it to 1Password",
        description=(
            f"Generate the private gitleaks config and write it to the {gitleaks.FIELD}"
            f" field of the 1Password item {gitleaks.ITEM} in the {gitleaks.VAULT}"
            " vault.\n\n"
            "When [gitleaks] item_ref is set in the tbhbdev config, write to that"
            " reference instead of the default."
        ),
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    generate.add_argument(
        "--dry-run",
        action="store_true",
        help="print what it would write, which never includes the config, and stop",
    )
    generate.add_argument(
        "--out",
        type=Path,
        metavar="PATH",
        help=(
            "with --dry-run, write the generated config to a new local file"
            " (mode 0600) instead of publishing; refuses to overwrite"
        ),
    )
    cli_connect.add_parser(groups)
    dns_group = groups.add_parser("dns", help="the CoreDNS network resolver")
    dns_commands = dns_group.add_subparsers(dest="command", required=True)
    smoke = dns_commands.add_parser(
        "smoke",
        help="start CoreDNS in Docker and check its views and forwarder",
        description=(
            "Start the pinned CoreDNS image with the project's Corefile, zones"
            " and hardening flags inside Docker, and check the LAN view,"
            " tailnet view, refused view and forwarder block."
        ),
    )
    smoke.add_argument(
        "--source",
        type=Path,
        default=Path("apps/dns"),
        help="the DNS Compose project directory; default apps/dns",
    )
    smoke.add_argument(
        "--artifacts",
        type=Path,
        default=Path("dns-smoke-artifacts"),
        help="the directory for failure logs; default dns-smoke-artifacts",
    )
    o11y_command.add_parser(groups)
    play.parser(groups)
    s3.add_parser(groups)
    settings.parser(groups)
    return top


def _facts(
    system: System,
    creds: config.Credentials,
    settings: config.Settings,
    vaults: dict[str, str],
) -> gitleaks.Facts:
    """What the config keeps out, from each source in turn."""
    directory = inventory.find(system.cwd, system.env)
    hosts = tuple(
        sorted({*inventory.hosts(directory), *inventory.retired_hosts(directory)})
    )
    repos = sources.private_repos(system.http, creds.github_token, settings.owners)
    net = sources.tailnet(system.run, hosts)
    words = sources.common_words(system.words)
    operators = inventory.operators(directory)
    hosts_of_server = {
        f"{label}.{net.suffix}".lower() for label in settings.server_hosts
    }
    return gitleaks.Facts(
        repos=tuple(repos),
        tailnet=net,
        words=words,
        operators=operators,
        checkout=settings.workspace,
        vaults=tuple(sorted(name for name in vaults if name)),
        items=(settings.item_ref.item,),
        endpoints=tuple(sorted(hosts_of_server)),
        names=tuple(sorted({gitleaks.KEYCHAIN, gitleaks.SERVICE, settings.server})),
        account=settings.account,
        session_sockets=settings.session_sockets,
    )


def summary(
    text: str,
    made: list[gitleaks.Rule],
    omitted: dict[str, int],
    facts: gitleaks.Facts,
) -> list[str]:
    """What the config covers. It holds no rule's regex and no config text."""
    canary = "present" if gitleaks.CANARY.search(text) else "missing"
    lines = [f"rules: {len(made) + 1}, with the canary {gitleaks.CANARY_ID} {canary}"]
    for category in gitleaks.CATEGORIES:
        count = sum(r.category == category for r in made)
        left = omitted.get(category)
        what = "ordinary name(s), matched only as owner/name"
        if category != "private-repo":
            what = "too common or short to match alone"
        tail = f", {left} {what}" if left else ""
        lines.append(f"  {category}: {count} rule(s){tail}")
    repos = sorted({f"{owner}/{name}" for owner, name in facts.repos})
    lines.append(f"repositories ({len(repos)}): {', '.join(repos)}")
    lines.append(
        f"hosts ({len(facts.tailnet.hosts)}): {', '.join(facts.tailnet.hosts)}"
    )
    return lines


def _write_private(path: Path, text: str) -> None:
    """Create PATH with mode 0600 and write TEXT, refusing to overwrite."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text)
    except FileExistsError:
        message = f"{path} already exists"
        raise CliError(message) from None
    except OSError:
        message = f"cannot write {path}"
        raise CliError(message) from None


def generate(
    system: System,
    out: TextIO,
    *,
    dry_run: bool,
    output: Path | None,
) -> None:
    """Generate the config, check it, and write it unless DRY_RUN."""
    if output is not None and not dry_run:
        message = "--out requires --dry-run"
        raise CliError(message)
    creds = config.credentials(system.env)
    settings = config.settings(system.env)
    ref = settings.item_ref
    server = connect.Connect(system.http, creds.op_host, creds.op_token)
    reached = connect.vaults(server)
    writer = server
    writable = reached
    if creds.write_token is not None:
        writer = connect.Connect(system.http, creds.op_host, creds.write_token)
        writable = connect.listed_vaults(writer)
        reached = {**reached, **writable}
    facts = _facts(system, creds, settings, reached)
    made, omitted = gitleaks.rules(facts)
    text = gitleaks.render(made)
    found = gitleaks.problem(text, ref)
    out.writelines(f"{line}\n" for line in summary(text, made, omitted, facts))
    if found is not None:
        raise CliError(found)
    if output is not None:
        _write_private(output, text)
        out.write(f"dry run: wrote config to {output}\n")
        return
    if ref.vault not in writable:
        message = f"the Connect token doesn't reach the vault {ref.vault}"
        raise CliError(message)
    status = connect.publish(
        writer, writable[ref.vault], text, write=not dry_run, ref=ref
    )
    if dry_run:
        verb = "is current" if status == "current" else f"would be {status}"
        out.write(f"dry run: {ref} {verb}; wrote nothing\n")
    else:
        out.write(f"{status}: {ref}\n")


def run(argv: list[str] | None, system: System, out: TextIO, err: TextIO) -> int:
    """Run the command with ARGV, and return the exit status."""
    args = parser().parse_args(argv)
    try:
        if args.group in {"deploy", "dns"}:
            dispatch = deploy.dispatch if args.group == "deploy" else dns_smoke.dispatch
            return dispatch(args, system, out)
        if args.group == "play":
            return play.dispatch(args, system, out, err)
        if args.group == "s3":
            return s3.dispatch(args, system)
        if args.group == "settings":
            return settings.dispatch(args, system, out)
        if args.group == "o11y":
            return o11y_command.dispatch(args, system, out)
        if args.group == "gitleaks":
            generate(system, out, dry_run=args.dry_run, output=args.out)
        elif args.command == "token-commands":
            token_commands(
                system,
                out,
                hosts=args.host,
                ops_session=args.ops_session,
                runner_vms=args.runner_vm,
                dry_run=args.dry_run,
            )
        elif not check(
            system,
            out,
            host=args.host,
            ops_controller=args.ops_controller,
            inventory_dir=args.inventory,
        ):
            return 1
    except CliError as exc:
        what = (
            f"gitleaks generate: {exc}; wrote nothing"
            if args.group == "gitleaks"
            else f"{args.group} {args.command}: {exc}"
        )
        err.write(f"{PROG} {what}\n")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    """The console entry point."""
    return run(argv, real_system(), sys.stdout, sys.stderr)
