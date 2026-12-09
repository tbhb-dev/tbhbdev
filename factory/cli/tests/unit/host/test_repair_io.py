# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Exercise host repair with a real clone and a stubbed tools installer."""

import json
import os
import subprocess
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from tbhbdev.host import command as hc

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture, MockType


OFF_PIN = hc.Check("tools", ok=False, value="off pin", limit="", repair="install-tools")


def git(path: Path, *args: str) -> str:
    command = ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@x"]
    return subprocess.check_output([*command, *args], text=True).strip()


@pytest.fixture(autouse=True)
def checks(mocker: MockerFixture) -> dict[str, MockType]:
    """Healthy defaults for every check; a test sets what it needs on these."""
    doubles: dict[str, MockType] = {}
    for name in ("cli", "disk", "inode", "tools"):
        verdict = hc.Check(name, ok=True, value="ok", limit="-")
        doubles[name] = mocker.patch.object(
            hc, f"{name}_check", autospec=True, return_value=verdict
        )
    mocker.patch.object(hc, "load_checks", autospec=True, return_value=[])
    doubles["harness"] = mocker.patch.object(
        hc,
        "_harness_checks",
        autospec=True,
        return_value=[
            hc.Check(f"harness-{h.value}", ok=True, value="ok", limit="executable")
            for h in hc.Harness
        ],
    )
    doubles["push"] = mocker.patch.object(
        hc,
        "_push_credential_check",
        autospec=True,
        return_value=hc.Check(
            "push-credential", ok=True, value="available", limit="usable by build runs"
        ),
    )
    mocker.patch.object(
        hc, "_host", autospec=True, return_value=(SimpleNamespace(accounts=()), 0)
    )
    doubles["admitted"] = mocker.patch.object(
        hc.admission, "active_count", autospec=True, return_value=(0, 0)
    )
    return doubles


@pytest.fixture
def repos(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path]:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    origin = tmp_path / "origin"
    origin.mkdir()
    git(origin, "init", "-q", "-b", "main")
    (origin / "mise.toml").write_text('[tools]\nruff = "1.2.0"\n')
    git(origin, "add", ".")
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T00:00:00Z")
    git(origin, "commit", "-qm", "base")
    clone = tmp_path / "Code/github.com/tbhb-dev/tbhbdev"
    clone.parent.mkdir(parents=True)
    git(tmp_path, "clone", "-q", str(origin), str(clone))
    monkeypatch.setenv("GIT_COMMITTER_DATE", "2026-01-01T07:00:00Z")
    return origin, clone


@pytest.mark.parametrize("late", [True, False])
def test_fast_forward_and_install(
    repos: tuple[Path, Path],
    mocker: MockerFixture,
    checks: dict[str, MockType],
    capsys: pytest.CaptureFixture[str],
    late: bool,
) -> None:
    origin, clone = repos
    if not late:
        mocker.patch.dict(os.environ, {"GIT_COMMITTER_DATE": "2026-01-01T01:00:00Z"})
    (origin / "mise.toml").write_text('[tools]\nruff = "2.0.0"\n')
    git(origin, "commit", "-qam", "new pin")

    run = hc.repair.run_command
    installer = mocker.create_autospec(hc.repair.install_tools, return_value="")

    def run_or_install(cwd: Path, argv: list[str], seconds: float) -> tuple[int, str]:
        if argv[0] == "git":
            return run(cwd, argv, seconds)
        assert (cwd / "mise.toml").read_text() == (origin / "mise.toml").read_text()
        return 0, installer(cwd)

    checks["tools"].side_effect = [
        OFF_PIN,
        hc.Check("tools", ok=True, value="ok", limit="-"),
    ]
    mocker.patch.object(
        hc.repair, "run_command", autospec=True, side_effect=run_or_install
    )
    fitness = clone.parents[3] / ".local/state/tbhbdev/host-fitness.json"
    fitness.parent.mkdir(parents=True, exist_ok=True)
    fitness.write_text(json.dumps({"fit": False}))
    assert hc.main(["repair", "--json"], "p") == 0
    installer.assert_called_once_with(clone)
    assert git(clone, "rev-parse", "main") == git(origin, "rev-parse", "main")
    report = json.loads(capsys.readouterr().out)
    checks = {row["before"]["name"]: row for row in report["checks"]}
    assert checks["clone"]["before"]["ok"] is not late
    assert checks["clone"]["after"]["ok"]
    assert checks["tools"]["after"]["ok"]
    written = json.loads(fitness.read_text())
    assert written["fit"] is True
    assert {"harness-codex", "push-credential"} <= {
        c["name"] for c in written["checks"]
    }
    assert not (fitness.parent / "host-repaired").exists()


@pytest.mark.parametrize(
    "condition",
    ["dirty", "other-branch", "diverged", "missing", "git-dir", "no-origin"],
)
def test_needs_hands(
    repos: tuple[Path, Path],
    mocker: MockerFixture,
    checks: dict[str, MockType],
    capsys: pytest.CaptureFixture[str],
    condition: str,
) -> None:
    origin, clone = repos
    git(origin, "commit", "-qm", "new", "--allow-empty")
    git(clone, "fetch", "-q", "origin")
    if condition == "dirty":
        (clone / "dirty").write_text("keep")
    elif condition == "other-branch":
        git(clone, "switch", "-qc", "other")
    elif condition == "diverged":
        mocker.patch.dict(os.environ, {"GIT_COMMITTER_DATE": "2026-01-01T00:00:00Z"})
        git(clone, "commit", "-qm", "local", "--allow-empty")
    elif condition == "missing":
        clone.rename(clone.with_name("moved"))
    elif condition == "git-dir":
        mocker.patch.object(
            hc.repo, "clone_path", autospec=True, return_value=clone / ".git"
        )
    else:
        git(clone, "remote", "remove", "origin")
    existing = clone.exists()
    before = git(clone, "rev-parse", "main") if existing else ""
    checks["tools"].return_value = OFF_PIN
    mocker.patch.object(
        hc.repair, "install_tools", autospec=True, side_effect=AssertionError
    )
    assert hc.main(["repair"], "p") == 1
    expected = "failed:" if condition == "no-origin" else "needs-hands:"
    assert expected in capsys.readouterr().out
    assert clone.exists() is existing
    if existing:
        assert git(clone, "rev-parse", "main") == before
    if condition == "dirty":
        assert (clone / "dirty").read_text() == "keep"
    if condition == "other-branch":
        assert git(clone, "branch", "--show-current") == "other"


@pytest.mark.parametrize("admitted", [0, 2])
def test_no_mutation(
    repos: tuple[Path, Path],
    mocker: MockerFixture,
    checks: dict[str, MockType],
    capsys: pytest.CaptureFixture[str],
    admitted: int,
) -> None:
    flags: list[str] = [] if admitted else ["--dry-run"]
    origin, clone = repos
    git(origin, "commit", "-qm", "new", "--allow-empty")
    git(clone, "fetch", "-q", "origin")
    git(origin, "commit", "-qm", "newer", "--allow-empty")
    head = git(clone, "rev-parse", "main")
    tracking = git(clone, "rev-parse", "origin/main")
    checks["tools"].return_value = OFF_PIN
    install = mocker.patch.object(hc.repair, "install_tools", autospec=True)
    checks["admitted"].return_value = (admitted, 0)
    fitness = clone.parents[3] / ".local/state/tbhbdev/host-fitness.json"
    fitness.parent.mkdir(parents=True, exist_ok=True)
    previous = json.dumps({"fit": False, "keep": True})
    fitness.write_text(previous)
    assert hc.main(["repair", *flags], "p") == 1
    output = capsys.readouterr().out
    if admitted:
        assert "deferred: 2 admitted" in output
    else:
        assert "would run: fetch-clone" in output
        assert "would run: install-tools" in output
    install.assert_not_called()
    assert git(clone, "rev-parse", "main") == head
    assert git(clone, "rev-parse", "origin/main") == tracking
    assert fitness.read_text() == previous


def test_passing_tools_and_unknown_hint(
    repos: tuple[Path, Path],
    mocker: MockerFixture,
    checks: dict[str, MockType],
    capsys: pytest.CaptureFixture[str],
) -> None:
    origin, clone = repos
    git(origin, "commit", "-qm", "new", "--allow-empty")
    install = mocker.patch.object(hc.repair, "install_tools", autospec=True)
    disk = hc.Check("disk", ok=False, value="low", limit="-", repair="clean-disk")
    checks["disk"].return_value = disk
    fitness = clone.parents[3] / ".local/state/tbhbdev/host-fitness.json"
    fitness.parent.mkdir(parents=True, exist_ok=True)
    fitness.write_text(json.dumps({"fit": False}))
    assert hc.main(["repair"], "p") == 1
    install.assert_not_called()
    assert git(clone, "rev-parse", "main") == git(origin, "rev-parse", "main")
    assert "not repaired: clean-disk" in capsys.readouterr().out
    written = json.loads(fitness.read_text())
    assert written["fit"] is False
    assert {c["name"]: c["ok"] for c in written["checks"]}["disk"] is False
    assert not (fitness.parent / "host-repaired").exists()


def test_timeout(
    repos: tuple[Path, Path],
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    origin, clone = repos
    head = git(clone, "rev-parse", "main")
    git(origin, "commit", "-qm", "new", "--allow-empty")
    mocker.patch.dict(vars(hc.repair), {"FETCH_SECONDS": 0})
    assert hc.main(["repair"], "p") == 1
    assert "failed: fetch-clone timed out" in capsys.readouterr().out
    assert git(clone, "rev-parse", "main") == head


@pytest.mark.parametrize("kind", ["push-credential", "harness-codex"])
def test_missing_harness_or_credential_publishes_unfit(
    repos: tuple[Path, Path],
    checks: dict[str, MockType],
    kind: str,
) -> None:
    origin, clone = repos
    git(origin, "commit", "-qm", "new", "--allow-empty")
    if kind == "push-credential":
        checks["push"].return_value = hc.Check(
            "push-credential",
            ok=False,
            value="unavailable",
            limit="usable by build runs",
            repair="configure-push-credential",
        )
    else:
        checks["harness"].return_value = [
            hc.Check(
                "harness-codex",
                ok=False,
                value="unavailable",
                limit="executable",
                repair="install-harness",
            )
        ]
    fitness = clone.parents[3] / ".local/state/tbhbdev/host-fitness.json"
    fitness.parent.mkdir(parents=True, exist_ok=True)
    fitness.write_text(json.dumps({"fit": True}))
    assert hc.main(["repair", "--json"], "p") == 1
    assert git(clone, "rev-parse", "main") == git(origin, "rev-parse", "main")
    written = json.loads(fitness.read_text())
    assert written["fit"] is False
    assert {c["name"]: c["ok"] for c in written["checks"]}[kind] is False
    assert not (fitness.parent / "host-repaired").exists()


def test_failed_action_or_aborted_recheck_retains_report(
    repos: tuple[Path, Path],
    mocker: MockerFixture,
    checks: dict[str, MockType],
) -> None:
    _origin, clone = repos
    fitness = clone.parents[3] / ".local/state/tbhbdev/host-fitness.json"
    fitness.parent.mkdir(parents=True, exist_ok=True)
    previous = json.dumps({"fit": False, "keep": True})
    fitness.write_text(previous)
    mocker.patch.object(
        hc,
        "_repair_results",
        autospec=True,
        return_value={"install-tools": "failed: install"},
    )
    assert hc.main(["repair"], "p") == 1
    assert fitness.read_text() == previous

    checks["tools"].side_effect = [
        hc.Check("tools", ok=True, value="ok", limit="-"),
        OSError("boom"),
    ]
    assert hc.main(["repair"], "p") == 2
    assert fitness.read_text() == previous
