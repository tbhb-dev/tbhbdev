# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for `host version repair` against a fake installer."""

import pytest

from tbhbdev.host import version_repair as vr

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


def run(monkeypatch: pytest.MonkeyPatch, machine: Machine) -> int:
    monkeypatch.setattr(vr, "latest_build", lambda: machine.latest)
    monkeypatch.setattr(vr, "installed_build", lambda: machine.installed)
    monkeypatch.setattr(vr.installer, "install_cli", machine.install)
    return vr.main([], "p")


@pytest.mark.parametrize("installed", [OLD, None])
def test_installs_the_latest_build(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    installed: str | None,
) -> None:
    machine = Machine(installed, NEW, 0)
    assert run(monkeypatch, machine) == 0
    assert (machine.installed, machine.calls) == (NEW, 1)
    assert capsys.readouterr().out == f"{NEW} installed\n"


def test_leaves_the_latest_build_alone(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    machine = Machine(NEW, NEW, 0)
    assert run(monkeypatch, machine) == 0
    assert machine.calls == 0
    assert capsys.readouterr().out == f"{NEW} current\n"


@pytest.mark.parametrize(
    ("latest", "code", "calls"), [(None, 0, 0), (NEW, 1, 1)], ids=["no-main", "failed"]
)
def test_exits_one_when_the_build_cannot_be_installed(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    latest: str | None,
    code: int,
    calls: int,
) -> None:
    machine = Machine(OLD, latest, code)
    assert run(monkeypatch, machine) == 1
    assert (machine.installed, machine.calls) == (OLD, calls)
    assert capsys.readouterr().err.startswith("p: ")
