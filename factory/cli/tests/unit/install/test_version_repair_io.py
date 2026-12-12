# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for `host version repair` against a fake installer."""

from typing import TYPE_CHECKING

import pytest

from tbhbdev.install import version_repair as vr

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

OLD, NEW = "a" * 40, "b" * 40


class Machine:
    """A fake installed build and installer, with the latest build on main."""

    def __init__(self, installed: str | None, latest: str | None, code: int) -> None:
        self.installed, self.latest, self.code = installed, latest, code
        self.calls = 0

    def install(self, argv: list[str], _prog: str) -> int:
        self.calls += 1
        if not self.code:
            self.installed = argv[0]
        return self.code


@pytest.fixture
def machine(request: pytest.FixtureRequest, mocker: MockerFixture) -> Machine:
    fake = Machine(*request.param)
    mocker.patch.object(vr, "latest_build", autospec=True, return_value=fake.latest)
    mocker.patch.object(
        vr, "installed_build", autospec=True, side_effect=lambda: fake.installed
    )
    mocker.patch.object(
        vr.installer, "install_cli", autospec=True, side_effect=fake.install
    )
    return fake


@pytest.mark.parametrize("machine", [(OLD, NEW, 0), (None, NEW, 0)], indirect=True)
def test_installs_the_latest_build(
    machine: Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    assert vr.main([], "p") == 0
    assert (machine.installed, machine.calls) == (NEW, 1)
    assert capsys.readouterr().out == f"{NEW} installed\n"


@pytest.mark.parametrize("machine", [(NEW, NEW, 0)], indirect=True)
def test_leaves_the_latest_build_alone(
    machine: Machine, capsys: pytest.CaptureFixture[str]
) -> None:
    assert vr.main([], "p") == 0
    assert machine.calls == 0
    assert capsys.readouterr().out == f"{NEW} current\n"


@pytest.mark.parametrize(
    ("machine", "calls"),
    [((OLD, None, 0), 0), ((OLD, NEW, 1), 1)],
    indirect=["machine"],
)
def test_exits_one_when_the_build_cannot_be_installed(
    machine: Machine, calls: int, capsys: pytest.CaptureFixture[str]
) -> None:
    assert vr.main([], "p") == 1
    assert (machine.installed, machine.calls) == (OLD, calls)
    assert capsys.readouterr().err.startswith("p: ")


def test_reads_the_builds_through_the_version_check(mocker: MockerFixture) -> None:
    mocker.patch.object(vr.version_check, "latest", autospec=True, return_value=NEW)
    mocker.patch.object(vr.version_check, "local_name", autospec=True, return_value="h")
    probe = mocker.patch.object(
        vr.version_check, "probe", autospec=True, return_value=(OLD, True)
    )
    assert vr.latest_build() == NEW
    assert vr.installed_build() == OLD
    probe.assert_called_once_with("h", vr.version_check.run, "h")
