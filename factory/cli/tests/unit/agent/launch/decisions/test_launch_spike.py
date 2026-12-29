"""A spike launch takes no commit and the spike role."""

import argparse

import pytest

from tbhbdev.agent.launch.decisions import launch
from tbhbdev.agent.model import SPIKE_ROLE, Invalid


def test_apply_spike_sets_no_commit_and_the_spike_role() -> None:
    args = argparse.Namespace(expect_commit=None, role=None)
    launch.apply_spike(args)
    assert (args.expect_commit, args.role) == (False, SPIKE_ROLE)


@pytest.mark.parametrize(
    "given",
    [{"expect_commit": True, "role": None}, {"expect_commit": None, "role": "x"}],
)
def test_apply_spike_refuses_a_commit_or_another_role(given: dict[str, object]) -> None:
    with pytest.raises(Invalid, match="a spike takes neither"):
        launch.apply_spike(argparse.Namespace(**given))
