"""Test selection of a configured coordinator host and account."""

from dataclasses import replace

import pytest

from tbhbdev.agent.launch.decisions.hosts import passed_over, select_host
from tbhbdev.agent.model import Invalid
from tbhbdev.testing.builders.agent_example import LINUX, settings


@pytest.mark.parametrize("account", [None, "agent", "ops"])
def test_host(account: str | None) -> None:
    host = select_host(settings(), LINUX.name, account)
    assert host == replace(LINUX, account=account or "agent")


@pytest.mark.parametrize(
    ("host", "account", "message"),
    [
        ("other", None, "host 'other' isn't configured"),
        (
            LINUX.name,
            "other",
            f"account 'other' isn't one of the accounts of {LINUX.name}",
        ),
    ],
)
def test_bad_host(host: str, account: str | None, message: str) -> None:
    with pytest.raises(Invalid) as caught:
        select_host(settings(), host, account)
    assert str(caught.value) == message


def test_passed_over_names_each_reason_a_host_is_skipped() -> None:
    hosts = (
        replace(LINUX, name="a", auto_select=False),
        replace(LINUX, name="b", auto_select=True, max_concurrent_runs=0),
        replace(LINUX, name="c", auto_select=True, accounts=("ops",)),
        replace(LINUX, name="d", auto_select=True),
    )
    lines = passed_over(replace(settings(), hosts=hosts), LINUX.os, "agent")
    assert lines == [
        "a: auto_select is off",
        "b: max_concurrent_runs is 0",
        "c: account 'agent' isn't one of its accounts",
    ]
