"""Test the coordinator argument parser."""

# gazelle:include_pytest_conftest false

import pytest

from tbhbdev.agent.driver.arguments import parser


@pytest.mark.parametrize(
    "args",
    [
        ["diff", "sample", "-n", "1"],
        ["log", "sample", "--patch"],
        ["log", "sample", "-n", "invalid"],
    ],
)
def test_inspection_rejects_extra_options(args: list[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        parser("tbhbdev agent").parse_args(args)
    assert caught.value.code == 2


def test_heal_requires_at_least_one_host() -> None:
    parsed = parser("tbhbdev agent").parse_args(["heal", "host-1", "host-2"])
    assert (parsed.verb, parsed.hosts) == ("heal", ["host-1", "host-2"])
    with pytest.raises(SystemExit) as caught:
        parser("tbhbdev agent").parse_args(["heal"])
    assert caught.value.code == 2


def test_command_help_contract() -> None:
    help_text = parser("example agent").format_help()
    verbs = "{wait,status,collect,kill,clean,keep,log,diff,send,heal,windows}"
    assert verbs in help_text
    assert "exec" not in help_text
    assert "steer an active Codex run" in help_text
