"""Install the check tools pinned by the checkout."""

from typing import TYPE_CHECKING

import pytest

from tbhbdev.install import check_tools, version_check
from tbhbdev.support import process
from tbhbdev.testing.fixtures.fake_tool import write_fake

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

    from tbhbdev.testing.builders.install_world import World


def test_installed_pin_passes_with_older_vale_on_path(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (world.repo / "mise.toml").write_text('[tools]\nvale = "3.28.1"\n')
    data = world.home / "mise"
    monkeypatch.setenv("MISE_DATA_DIR", str(data))
    pinned = data / "installs/vale/3.28.1/bin/vale"
    pinned.parent.mkdir(parents=True)
    write_fake(pinned, "", version="vale version 3.28.1")
    directory = world.home / ".local/bin"
    directory.mkdir(parents=True)
    older = directory / "vale"
    write_fake(older, "", version="vale version 3.0.0")
    before = {path.name: path.read_bytes() for path in directory.iterdir()}
    write_fake(world.bin / "mise", "raise SystemExit('unexpected mise call')\n")

    assert check_tools.install_check_tools(dry_run=True) == 0
    assert "would install" not in capsys.readouterr().out
    assert check_tools.install_check_tools(dry_run=False) == 0
    assert {path.name: path.read_bytes() for path in directory.iterdir()} == before
    assert not older.is_symlink()


def test_missing_vale_is_installed_at_the_checkout_pin(
    world: World, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (world.repo / "mise.toml").write_text('[tools]\nvale = "3.28.1"\n')
    data = world.home / "mise"
    monkeypatch.setenv("MISE_DATA_DIR", str(data))
    pinned = data / "installs/vale/3.28.1/vale"
    log = world.home / "mise.log"
    write_fake(world.bin / "vale", "", version="vale version 3.28.1")
    write_fake(
        world.bin / "mise",
        "import sys\nfrom pathlib import Path\n"
        f"target = Path({str(pinned)!r})\n"
        f"with Path({str(log)!r}).open('a') as log:\n"
        "    print(' '.join(sys.argv[1:]), file=log)\n"
        "match sys.argv[1:]:\n"
        "    case ['install', 'vale@3.28.1']:\n"
        "        target.parent.mkdir(parents=True)\n"
        "        target.touch()\n"
        "        target.chmod(0o755)\n"
        "    case ['which', 'vale', '--tool=vale@3.28.1']: print(target)\n"
        "    case _: sys.exit(1)\n",
    )

    assert check_tools.install_check_tools(dry_run=True) == 0
    assert "would install pinned check tools" in capsys.readouterr().out
    assert not log.exists()
    assert check_tools.install_check_tools(dry_run=False) == 0
    assert log.read_text().splitlines() == [
        "install vale@3.28.1",
        "which vale --tool=vale@3.28.1",
    ]
    assert not (world.home / ".local/bin").exists()


def test_checkout_installer_resolves_the_given_pins(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    top = world.repo / "checkout"
    top.mkdir()
    (top / "mise.toml").write_text('[tools]\nruff = "1.2.3"\n')
    (world.repo / "mise.toml").write_text('[tools]\nruff = "9.9.9"\n')
    data = world.home / "mise"
    monkeypatch.setenv("MISE_DATA_DIR", str(data))
    ruff = data / "installs/ruff/1.2.3/ruff"
    log = world.home / "mise.log"
    write_fake(
        world.bin / "mise",
        "import sys\nfrom pathlib import Path\n"
        f"target = Path({str(ruff)!r})\n"
        f"assert Path.cwd() == Path({str(top)!r})\n"
        f"with Path({str(log)!r}).open('a') as log:\n"
        "    print(' '.join(sys.argv[1:]), file=log)\n"
        "match sys.argv[1:]:\n"
        "    case ['install', 'ruff@1.2.3']:\n"
        "        target.parent.mkdir(parents=True)\n"
        "        target.touch()\n"
        "        target.chmod(0o755)\n"
        "    case ['which', 'ruff', '--tool=ruff@1.2.3']: print(target)\n"
        "    case _: sys.exit(1)\n",
    )
    check_tools.install_checkout(top)
    assert log.read_text().splitlines() == [
        "install ruff@1.2.3",
        "which ruff --tool=ruff@1.2.3",
    ]
    assert ruff.is_file()
    assert not (top / "links").exists()


def test_checkout_installer_rejects_invalid_pins(world: World) -> None:
    top = world.repo / "checkout"
    top.mkdir()
    (top / "mise.toml").write_text('[tools]\nruff = "latest"\n')
    with pytest.raises(check_tools.InstallError, match="must specify an exact version"):
        check_tools.install_checkout(top)


def test_checkout_installer_reports_a_failed_install(world: World) -> None:
    top = world.repo / "checkout"
    top.mkdir()
    (top / "mise.toml").write_text('[tools]\nruff = "1.2.3"\n')
    write_fake(world.bin / "mise", "raise SystemExit(1)")
    with pytest.raises(check_tools.InstallError, match=r"ruff 1\.2\.3"):
        check_tools.install_checkout(top)


@pytest.mark.parametrize("body", ["raise SystemExit(1)", "print('not absolute')"])
def test_mise_failure_leaves_tool_links_alone(
    world: World, capsys: pytest.CaptureFixture[str], body: str
) -> None:
    (world.repo / "mise.toml").write_text('[tools]\nnode = "1.2.3"\n')
    write_fake(world.bin / "mise", body)
    assert check_tools.install_check_tools(dry_run=False) == 1
    assert "could not install pinned check tools" in capsys.readouterr().err
    assert not (world.home / ".local" / "bin" / "node").exists()


def test_run_returns_status_and_stdout() -> None:
    assert version_check.run(["sh", "-c", "echo out; exit 4"]) == (4, "out\n")


def test_run_reports_255_when_the_program_is_missing() -> None:
    assert version_check.run(["/nonexistent/tbhbdev-probe"]) == (255, "")


def test_run_reports_255_when_the_program_is_not_executable(tmp_path: Path) -> None:
    script = tmp_path / "probe"
    script.write_text("#!/bin/sh\n")
    assert version_check.run([str(script)]) == (255, "")


def test_run_reports_255_when_the_program_times_out(
    mocker: MockerFixture,
) -> None:
    run = mocker.patch.object(
        process,
        "run",
        autospec=True,
        return_value=process.Result(process.Outcome.TIMED_OUT, None, b"", b""),
    )
    argv = ["sleep", "30"]
    assert version_check.run(argv) == (255, "")
    run.assert_called_once_with(argv, timeout=version_check.TIMEOUT)
