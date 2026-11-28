"""Register and run the `tbhbops connect` commands."""

from pathlib import Path
from typing import TYPE_CHECKING, TextIO
lazy import argparse

from tbhbops_cli import config, connect, inventory, token_policy, token_script

if TYPE_CHECKING:
    from tbhbops_cli.cli import System


def add_parser(groups: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register the connect subcommand group."""
    link = groups.add_parser("connect", help="the agent hosts' Connect tokens")
    steps = link.add_subparsers(dest="command", required=True)
    make = steps.add_parser(
        "token-commands",
        help="print the shell script @tbhb runs to create the agent hosts' tokens",
        description=(
            "Print, and never run, a POSIX shell script that grants the Connect"
            " server its vaults and creates one token with no expiry for each agent"
            f" host. The server comes from [connect] server in the tbhbdev config,"
            f" and the hosts from the {token_policy.AGENTS} group of the inventory."
        ),
    )
    make.add_argument(
        "--host",
        action="append",
        default=[],
        help="make a token for only this agent host; repeat it for more",
    )
    make.add_argument(
        "--ops-session",
        metavar="HOST",
        help=(
            "also make an ops-session token for the operator's agent session on"
            " this operator Mac, and keychain it as the user who runs the script;"
            " off unless given, and it takes a host so the Mac is never guessed"
        ),
    )
    make.add_argument(
        "--runner-vm",
        action="append",
        default=[],
        metavar="HOST",
        help=(
            f"make a {token_policy.RUNNER_PREFIX} token for this CI runner VM, which"
            f" reads only the vault {token_policy.VAULT_RUNNERS}, and store it in its lab"
            f" node's vault as {token_policy.RUNNER_ITEM}; repeat it for more. Without"
            f" --host and --ops-session, the script makes only these tokens; with"
            " either, it makes theirs too"
        ),
    )
    make.add_argument(
        "--dry-run",
        action="store_true",
        help="print the same script with each op command echoed instead of run",
    )
    checks = steps.add_parser(
        "check",
        help="check that this host's token reaches the vaults it should",
        description=(
            "List the vaults the token in OP_CONNECT_TOKEN reaches, and compare"
            " them with the vaults the script grants the host. A vault the token"
            " lacks is missing, and one it shouldn't reach is extra; either one"
            " exits 1."
        ),
    )
    checks.add_argument(
        "--host", help="the agent host to check; default this host's short name"
    )
    checks.add_argument(
        "--ops-controller",
        action="store_true",
        help="check an ops-controller token, which reads exactly the host-ops vaults",
    )
    checks.add_argument(
        "--inventory",
        type=Path,
        help=(
            "the inventory directory, which holds hosts.yml; default the"
            " ops/ansible/inventory of the private companion"
        ),
    )


def token_commands(  # the command's options, each one a fact
    system: System,
    out: TextIO,
    *,
    hosts: list[str],
    ops_session: str | None,
    runner_vms: list[str],
    dry_run: bool,
) -> None:
    """Print the script that creates the tokens of HOSTS, or of every agent host.

    With OPS_SESSION, an operator Mac, it also makes an ops-session token. Each
    of RUNNER_VMS, a CI runner VM, also gets a runner-VM token. With RUNNER_VMS
    and neither HOSTS nor OPS_SESSION, it makes only the runner-VM tokens.
    """
    server = config.connect_server(system.env)
    account = config.op_account(system.env)
    directory = inventory.find(system.cwd, system.env)
    agents = inventory.group(directory, token_policy.AGENTS)
    controllers = inventory.group(directory, token_policy.CONTROLLERS)
    runners = (
        token_policy.select_runners(
            inventory.group(directory, token_policy.CI), agents, runner_vms
        )
        if runner_vms
        else ()
    )
    # Runner VMs alone make a script of only their tokens.
    alone = bool(runners) and not hosts and ops_session is None
    chosen = () if alone else token_policy.select(agents, hosts)
    script = token_script.commands(
        server,
        chosen,
        agents,
        controllers,
        token_policy.stamp(system.now),
        account=account,
        ops_hosts=token_policy.select_ops(controllers, chosen),
        session_host=ops_session,
        runner_vms=runners,
        dry_run=dry_run,
    )
    out.write(script)


def check(
    system: System,
    out: TextIO,
    *,
    host: str | None,
    ops_controller: bool,
    inventory_dir: Path | None,
) -> bool:
    """Print each vault as ok, missing or extra, and say whether all are ok.

    Each vault the plan grants read-write also gets a write probe, which
    prints one more line and must work for the check to pass.

    With OPS_CONTROLLER, the token is an ops-controller token, which reaches
    exactly the host-storage-* vaults, and HOST must be an operator Mac.

    With INVENTORY_DIR, the hosts and grants come from that inventory directory,
    not from the checkout the check runs in.
    """
    url, token = config.connect_credentials(system.env, system.run)
    name = host or system.hostname
    directory = (
        inventory.find(system.cwd, system.env)
        if inventory_dir is None
        else inventory.at(inventory_dir)
    )
    agents = inventory.group(directory, token_policy.AGENTS)
    controllers = inventory.group(directory, token_policy.CONTROLLERS)
    if ops_controller:
        plan = token_policy.ops_controller(name, controllers)
    else:
        token_policy.select(agents, [name])
        plan = token_policy.grants(name, agents, controllers)
    server = connect.Connect(system.http, url, token)
    found = connect.listed_vaults(server)
    rows = token_policy.reach(found, {g.vault for g in plan})
    out.write(f"{name}\n")
    out.writelines(f"  {status:<7} {vault}\n" for status, vault in rows)
    passed = all(status == "ok" for status, _ in rows)
    stamp = token_policy.stamp(system.now)
    for grant in plan:
        # A vault the token doesn't reach has no id, and is already missing.
        if grant.permission == token_policy.READ_WRITE and grant.vault in found:
            worked, line = connect.probe_write(server, found[grant.vault], stamp)
            out.write(f"{grant.vault} {line}\n")
            passed = passed and worked
    return passed
