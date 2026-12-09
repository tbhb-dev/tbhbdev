"""Host admission uses actual leases under an isolated state directory."""

import errno
import os
import pwd
import stat
import time
from contextlib import ExitStack, nullcontext
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import admission
from tbhbdev.agent import command as agent
from tbhbdev.agent.model import Invalid, Profile
from tbhbdev.testing.builders.agent_example import LINUX

if TYPE_CHECKING:
    from pathlib import Path


def test_builds_may_use_every_slot_up_to_the_shared_cap(tmp_path: Path) -> None:
    host = replace(LINUX, max_concurrent_runs=3)
    alternate_account = replace(host, account=host.accounts[-1])
    root = tmp_path / "admission"
    with ExitStack() as slots:
        for _ in range(3):
            slots.enter_context(
                admission.reserve(root, host, Profile.BUILD, host.max_concurrent_runs)
            )
        assert (root / "build-2").exists()
        for profile in Profile:
            with (
                pytest.raises(Invalid, match="no agent slot available"),
                admission.reserve(
                    root,
                    alternate_account,
                    profile,
                    alternate_account.max_concurrent_runs,
                ),
            ):
                pytest.fail(f"a {profile} exceeded the host limit")
    with admission.reserve(root, host, Profile.BUILD, host.max_concurrent_runs):
        assert not (root / "build-3").exists()


def test_a_review_and_builds_share_the_cap(tmp_path: Path) -> None:
    host = replace(LINUX, max_concurrent_runs=3)
    root = tmp_path / "admission"
    with (
        admission.reserve(root, host, Profile.REVIEW, host.max_concurrent_runs),
        admission.reserve(root, host, Profile.BUILD, host.max_concurrent_runs),
        admission.reserve(root, host, Profile.BUILD, host.max_concurrent_runs),
        pytest.raises(Invalid, match="max_concurrent_runs=3"),
        admission.reserve(root, host, Profile.BUILD, host.max_concurrent_runs),
    ):
        pytest.fail("a build exceeded the shared cap")


def test_reviews_can_use_shared_capacity(tmp_path: Path) -> None:
    host = replace(LINUX, max_concurrent_runs=2)
    root = tmp_path / "admission"
    with (
        admission.reserve(root, host, Profile.REVIEW, host.max_concurrent_runs),
        admission.reserve(root, host, Profile.REVIEW, host.max_concurrent_runs),
    ):
        assert (root / "review-1").exists()


@pytest.mark.parametrize("profile", list(Profile))
def test_zero_slots_disables_every_profile(tmp_path: Path, profile: Profile) -> None:
    host = replace(LINUX, max_concurrent_runs=0)
    with (
        pytest.raises(Invalid, match="max_concurrent_runs=0"),
        admission.reserve(
            tmp_path / "admission", host, profile, host.max_concurrent_runs
        ),
    ):
        pytest.fail("disabled host admitted a run")


def test_a_sole_slot_admits_a_build_then_refuses(tmp_path: Path) -> None:
    host = replace(LINUX, max_concurrent_runs=1)
    root = tmp_path / "admission"
    with (
        admission.reserve(root, host, Profile.BUILD, host.max_concurrent_runs),
        pytest.raises(Invalid, match="max_concurrent_runs=1"),
        admission.reserve(root, host, Profile.REVIEW, host.max_concurrent_runs),
    ):
        pytest.fail("a second run took the only slot")


def test_widens_a_directory_this_account_owns(tmp_path: Path) -> None:
    root = tmp_path / "admission"
    root.mkdir(mode=0o755)
    with admission.reserve(root, LINUX, Profile.REVIEW, LINUX.max_concurrent_runs):
        assert stat.S_IMODE(root.stat().st_mode) == 0o1777


def test_refuses_a_directory_with_the_wrong_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    other = os.getuid() + 1
    monkeypatch.setattr(admission.os, "getuid", lambda: other)
    with (
        pytest.raises(Invalid, match="directory must have mode 1777"),
        admission.reserve(tmp_path, LINUX, Profile.REVIEW, LINUX.max_concurrent_runs),
    ):
        pytest.fail("admitted a run in a directory with the wrong mode")


def test_refuses_a_slot_that_is_not_regular(tmp_path: Path) -> None:
    root = tmp_path / "admission"
    with admission.reserve(root, LINUX, Profile.REVIEW, LINUX.max_concurrent_runs):
        (root / "review-1").mkdir()
        with (
            pytest.raises(Invalid, match="slot must be a regular file"),
            admission.reserve(root, LINUX, Profile.REVIEW, LINUX.max_concurrent_runs),
        ):
            pytest.fail("admitted a run with an invalid slot")


def test_refuses_a_symlink_slot(tmp_path: Path) -> None:
    target = tmp_path / "elsewhere"
    target.touch()
    (tmp_path / "review-0").symlink_to(target)
    with (
        pytest.raises(OSError, check=lambda error: error.errno == errno.ELOOP),
        admission.reserve(tmp_path, LINUX, Profile.REVIEW, LINUX.max_concurrent_runs),
    ):
        pytest.fail("admitted a run with a symlink slot")


@pytest.mark.parametrize("name", ["admission.lock", "review-0"])
@pytest.mark.parametrize("owner", ["root", "configured", "unrelated"])
def test_admission_file_ownership(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, name: str, owner: str
) -> None:
    slot = tmp_path / name
    slot.touch()
    inode = slot.stat().st_ino
    uid = os.getuid()
    owner_uid = {"root": 0, "configured": uid + 1, "unrelated": uid + 2}[owner]

    def getpwnam(account: str) -> SimpleNamespace:
        if account == LINUX.accounts[-1]:
            return SimpleNamespace(pw_uid=uid + 1)
        raise KeyError(account)

    real_fstat = os.fstat

    def fstat(fd: int) -> os.stat_result | SimpleNamespace:
        info = real_fstat(fd)
        if info.st_ino == inode:
            return SimpleNamespace(st_mode=info.st_mode, st_uid=owner_uid)
        return info

    monkeypatch.setattr(pwd, "getpwnam", getpwnam)
    monkeypatch.setattr(admission.os, "fstat", fstat)
    expectation = (
        pytest.raises(Invalid, match="slot must be owned by")
        if owner == "unrelated"
        else nullcontext()
    )
    with (
        expectation,
        admission.reserve(tmp_path, LINUX, Profile.REVIEW, LINUX.max_concurrent_runs),
    ):
        assert (tmp_path / "review-0").is_file()
    monkeypatch.setattr(admission, "ROOT", tmp_path)
    probe = [
        "check-slot",
        LINUX.name,
        "review",
        str(LINUX.max_concurrent_runs),
        "--",
        *LINUX.accounts,
    ]
    assert agent.main(probe, "example agent") == (1 if owner == "unrelated" else 0)


@pytest.mark.parametrize("mode", [0o664, 0o646])
def test_refuses_a_group_or_other_writable_slot(tmp_path: Path, mode: int) -> None:
    slot = tmp_path / "review-0"
    slot.touch()
    slot.chmod(mode)
    with (
        pytest.raises(Invalid, match="slot must not be group- or other-writable"),
        admission.reserve(tmp_path, LINUX, Profile.REVIEW, LINUX.max_concurrent_runs),
    ):
        pytest.fail("admitted a run with a group- or other-writable slot")


def test_a_request_without_a_cap_is_refused(tmp_path: Path) -> None:
    with (
        pytest.raises(Invalid, match="carries no max_concurrent_runs"),
        admission.reserve(tmp_path / "admission", LINUX, Profile.REVIEW, None),
    ):
        pytest.fail("no slot may be claimed")


def test_the_request_cap_overrides_the_host_default(tmp_path: Path) -> None:
    root = tmp_path / "admission"
    host = replace(LINUX, max_concurrent_runs=3)
    with (
        admission.reserve(root, host, Profile.REVIEW, 1),
        pytest.raises(Invalid, match="max_concurrent_runs=1"),
        admission.reserve(root, host, Profile.REVIEW, 1),
    ):
        pytest.fail("the second slot must be refused")


def test_check_slot_reports_full_only_at_the_shared_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "admission"
    monkeypatch.setattr(admission, "ROOT", root)
    build = ["check-slot", LINUX.name, "build", "2"]
    review = ["check-slot", LINUX.name, "review", "2"]
    assert agent.main(build, "example agent") == 0
    assert capsys.readouterr().out == ""
    assert not (root / "build-0").exists()
    with admission.reserve(root, LINUX, Profile.BUILD, 2):
        assert agent.main(build, "example agent") == 0
        assert capsys.readouterr().out == ""
        assert agent.main(review, "example agent") == 0
        assert capsys.readouterr().out == ""
        assert not (root / "review-0").exists()
        with admission.reserve(root, LINUX, Profile.BUILD, 2):
            assert agent.main(build, "example agent") == 0
            assert capsys.readouterr().out == "full\n"
            assert agent.main(review, "example agent") == 0
            assert capsys.readouterr().out == "full\n"


def test_check_slot_reports_a_probe_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "admission"
    root.touch()
    monkeypatch.setattr(admission, "ROOT", root)
    assert agent.main(["check-slot", LINUX.name, "build", "2"], "example agent") == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "example agent check-slot:" in output.err


@pytest.mark.parametrize(("args", "rc"), [(["--help"], 0), ([], 2)])
def test_check_slot_validates_arguments(args: list[str], rc: int) -> None:
    assert agent.main(["check-slot", *args], "example agent") == rc


def test_admitted_counts_held_builds_and_reviews_together(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "admission"
    monkeypatch.setattr(admission, "ROOT", root)
    command = ["admitted", "--", *LINUX.accounts]
    assert agent.main(command, "example agent") == 0
    assert capsys.readouterr().out == "0 0\n"
    with admission.reserve(root, LINUX, Profile.BUILD, 3):
        assert agent.main(command, "example agent") == 0
        assert capsys.readouterr().out == "1 1\n"
        with admission.reserve(root, LINUX, Profile.REVIEW, 3):
            assert agent.main(command, "example agent") == 0
            assert capsys.readouterr().out == "2 2\n"
    assert agent.main(command, "example agent") == 0
    assert capsys.readouterr().out == "0 0\n"


def test_admitted_reports_a_probe_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "admission"
    root.touch()
    monkeypatch.setattr(admission, "ROOT", root)
    assert agent.main(["admitted", "--", *LINUX.accounts], "example agent") == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "example agent admitted:" in output.err
    assert agent.main(["admitted", "--help"], "example agent") == 0


def _age(path: Path, seconds: float) -> None:
    then = time.time() - seconds
    os.utime(path, (then, then))


def _stamp(root: Path, slot_name: str) -> Path:
    return root / f"claim-{slot_name}-{os.getuid()}"


def test_reused_slot_from_another_account_counts_as_recent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stale = tmp_path / "build-0"
    stale.touch()
    _age(stale, 10_000)
    stale_inode, other_uid = stale.stat().st_ino, os.getuid() + 1
    real_fstat, real_utime = os.fstat, os.utime

    def lookup(name: str) -> SimpleNamespace:
        return SimpleNamespace(pw_uid=other_uid if name == LINUX.accounts[-1] else 0)

    def stat_fd(fd: int) -> os.stat_result | SimpleNamespace:
        info = real_fstat(fd)
        if info.st_ino != stale_inode:
            return info
        return SimpleNamespace(
            st_mode=info.st_mode, st_uid=other_uid, st_mtime=info.st_mtime
        )

    def utime(fd: int) -> None:
        if real_fstat(fd).st_ino == stale_inode:
            raise PermissionError
        real_utime(fd)

    monkeypatch.setattr(pwd, "getpwnam", lookup)
    monkeypatch.setattr(admission.os, "fstat", stat_fd)
    monkeypatch.setattr(admission.os, "utime", utime)
    with admission.reserve(tmp_path, LINUX, Profile.BUILD, 3):
        assert admission.active_count(tmp_path, LINUX.accounts) == (1, 1)


def test_unwritable_stamp_never_yields_old(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for path in (tmp_path / "build-0", _stamp(tmp_path, "build-0")):
        path.touch()
        _age(path, 10_000)

    def fail_utime(*_args: object, **_kwargs: object) -> None:
        raise PermissionError

    monkeypatch.setattr(admission.os, "utime", fail_utime)
    with admission.reserve(tmp_path, LINUX, Profile.BUILD, 3):
        assert admission.active_count(tmp_path, LINUX.accounts) == (1, 1)
        later = time.time() + 10_000
        monkeypatch.setattr(admission.time, "time", lambda: later)
        assert admission.active_count(tmp_path, LINUX.accounts) == (1, 1)


def test_active_count_separates_recent_from_older_runs(tmp_path: Path) -> None:
    assert admission.RECENT_SECONDS == 300
    accounts = LINUX.accounts
    assert admission.active_count(tmp_path, accounts) == (0, 0)
    with ExitStack() as slots:
        for _ in range(3):
            slots.enter_context(admission.reserve(tmp_path, LINUX, Profile.BUILD, 5))
        slots.enter_context(admission.reserve(tmp_path, LINUX, Profile.REVIEW, 5))
        assert admission.active_count(tmp_path, accounts) == (4, 4)
        _age(_stamp(tmp_path, "build-0"), admission.RECENT_SECONDS - 1)
        assert admission.active_count(tmp_path, accounts) == (4, 4)
        _age(_stamp(tmp_path, "build-0"), admission.RECENT_SECONDS + 1)
        assert admission.active_count(tmp_path, accounts) == (4, 3)
        _age(_stamp(tmp_path, "build-1"), 3600)
        _age(_stamp(tmp_path, "review-0"), 3600)
        assert admission.active_count(tmp_path, accounts) == (4, 1)
    assert (tmp_path / "build-0").exists()
    assert admission.active_count(tmp_path, accounts) == (0, 0)


def test_read_runs_are_counted_apart_from_reviews(tmp_path: Path) -> None:
    with (
        admission.reserve(tmp_path, LINUX, Profile.READ, 3),
        admission.reserve(tmp_path, LINUX, Profile.REVIEW, 3),
    ):
        assert (tmp_path / "read-0").exists()
        assert (tmp_path / "review-0").exists()
        assert not (tmp_path / "review-1").exists()
        assert admission.active_count(tmp_path, LINUX.accounts) == (2, 2)
        with (
            admission.reserve(tmp_path, LINUX, Profile.READ, 3),
            pytest.raises(Invalid, match="max_concurrent_runs=3"),
            admission.reserve(tmp_path, LINUX, Profile.READ, 3),
        ):
            pytest.fail("a read run exceeded the shared cap")
