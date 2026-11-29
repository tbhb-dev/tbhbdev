"""Exercise rollout keeping against a temporary Codex home."""

import stat
lazy from pathlib import Path

import pytest

from tbhbdev.session_archive import keep


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_rollouts_are_copied_to_the_kept_directory(tmp_path: Path) -> None:
    home = tmp_path / "codex-home"
    plain = write(home / "sessions/2026/11/29/rollout-a.jsonl", "plain\n")
    packed = write(home / "sessions/2026/11/30/rollout-b.jsonl.zst", "packed\n")
    kept = tmp_path / "state" / "run" / "codex"
    keep.keep_rollouts(home, kept)
    assert (kept / plain.name).read_text() == "plain\n"
    assert (kept / packed.name).read_text() == "packed\n"
    assert plain.exists()


def test_kept_directory_and_files_are_owner_only(tmp_path: Path) -> None:
    home = tmp_path / "codex-home"
    write(home / "sessions/rollout-a.jsonl", "plain\n")
    (home / "sessions/rollout-a.jsonl").chmod(0o644)
    kept = tmp_path / "state" / "run" / "codex"
    keep.keep_rollouts(home, kept)
    assert stat.S_IMODE(kept.stat().st_mode) == 0o700
    assert stat.S_IMODE(kept.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE((kept / "rollout-a.jsonl").stat().st_mode) == 0o600


def test_links_credentials_and_other_files_are_not_copied(tmp_path: Path) -> None:
    home = tmp_path / "codex-home"
    write(home / "sessions/rollout-a.jsonl", "plain\n")
    write(home / "auth.json", "secret\n")
    write(home / "rollout-outside.jsonl", "outside\n")
    write(home / "sessions/notes.txt", "notes\n")
    write(home / "sessions/rollout-a.jsonl.bak", "backup\n")
    secret = write(tmp_path / "elsewhere/secret.txt", "secret\n")
    (home / "sessions/rollout-link.jsonl").symlink_to(secret)
    linked = write(tmp_path / "elsewhere-dir/rollout-c.jsonl", "linked\n").parent
    (home / "sessions/linked").symlink_to(linked)
    kept = tmp_path / "state" / "run" / "codex"
    keep.keep_rollouts(home, kept)
    assert [path.name for path in kept.iterdir()] == ["rollout-a.jsonl"]


def test_a_linked_sessions_directory_is_not_followed(tmp_path: Path) -> None:
    home = tmp_path / "codex-home"
    home.mkdir()
    outside = write(tmp_path / "elsewhere/rollout-a.jsonl", "outside\n").parent
    (home / "sessions").symlink_to(outside)
    kept = tmp_path / "state" / "run" / "codex"
    keep.keep_rollouts(home, kept)
    assert not kept.exists()


def test_a_home_without_rollouts_leaves_no_directory(tmp_path: Path) -> None:
    home = tmp_path / "codex-home"
    home.mkdir()
    kept = tmp_path / "state" / "run" / "codex"
    keep.keep_rollouts(home, kept)
    assert not kept.exists()


def test_a_failed_copy_raises(tmp_path: Path) -> None:
    home = tmp_path / "codex-home"
    write(home / "sessions/rollout-a.jsonl", "plain\n")
    blocker = write(tmp_path / "state", "not a directory\n")
    with pytest.raises(OSError):  # noqa: PT011 -- the caller logs the error class
        keep.keep_rollouts(home, blocker / "run" / "codex")
