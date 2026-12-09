"""Invoke the agent command through the public CLI."""

from typing import TYPE_CHECKING

from tbhbdev import cli
from tbhbdev.testing.builders.driver_scenarios import arguments

if TYPE_CHECKING:
    from tbhbdev.testing.builders.agent_driver import Remote


def run_agent(argv: list[str]) -> int:
    return cli.main(["agent", *argv])


def launch(remote: Remote, *options: str) -> int:
    return run_agent(arguments(remote, *options))


def command(verb: str, *options: str) -> int:
    return run_agent([verb, "sample", *options])
