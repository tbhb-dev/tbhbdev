"""Tests for install prek."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from tbhbdev.testing.builders.install_world import World


import pytest

from tbhbdev.install.git import prek
from tbhbdev.testing.fixtures.fake_tool import write_fake


def test_find_prek_at_the_checkout_pin(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    (world.repo / "mise.toml").write_text('[tools]\nprek = "1.2.3"\n')
    data = world.home / "mise"
    monkeypatch.setenv("MISE_DATA_DIR", str(data))
    pinned = data / "installs/prek/1.2.3/prek"
    pinned.parent.mkdir(parents=True)
    write_fake(pinned, "")

    assert prek.find_prek(world.repo) == [str(pinned)]
    pinned.unlink()
    write_fake(world.bin / "mise", "raise SystemExit(1)\n")
    with pytest.raises(
        prek.InstallError, match=r"^prek 1.2.3 .*could not be installed"
    ):
        prek.find_prek(world.repo)
    assert world.prek_calls() == []


def test_run_prek_checked_passes_output_through(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    prek.run_prek_checked(["prek"], world.repo, "install", "--hook-type", "pre-push")
    assert capsys.readouterr() == ("prek installed pre-push\n", "")
    assert world.prek_calls() == [["install", "--hook-type", "pre-push"]]
    (world.bin / "prek.fail").write_text("")
    with pytest.raises(prek.InstallError, match=r"^prek install --hook-type x failed$"):
        prek.run_prek_checked(["prek"], world.repo, "install", "--hook-type", "x")
    assert capsys.readouterr() == ("", "prek: boom\n")
