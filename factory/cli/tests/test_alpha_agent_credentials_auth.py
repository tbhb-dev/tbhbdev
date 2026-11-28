"""Codex auth file copy, bounded validation and locked write-back."""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from typing import TYPE_CHECKING

import pytest

from tbhbdev.alpha.agent import credentials, runfiles

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path
    from typing import Literal


@pytest.mark.parametrize(
    "state",
    [
        (None, None, None, None),
        ("old", None, "old", "old"),
        ("old", "old", "old", "old"),
        ("old", "new", "old", "new"),
        ("old", "new", "newer", "newer"),
        (None, "new", None, None),
    ],
)
def test_auth_copy_and_write_back_under_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    state: tuple[str | None, str | None, str | None, str | None],
) -> None:
    before, after, current, wanted = (
        json.dumps({"value": value}) if value is not None else None for value in state
    )
    locks: list[Path] = []
    real_lock = runfiles.locked

    @contextmanager
    def locked(path: Path) -> Generator[None]:
        locks.append(path)
        with real_lock(path):
            yield

    monkeypatch.setattr(runfiles, "locked", locked)
    source_dir = runfiles.private_dir(tmp_path / "source")
    dest_dir = runfiles.private_dir(tmp_path / "dest")
    source, destination = source_dir / "auth.json", dest_dir / "auth.json"
    if before is not None:
        runfiles.atomic(source, before)
    assert credentials.auth_copy(source, destination) == before
    if before is not None:
        assert destination.read_text() == before
        assert destination.stat().st_mode & 0o777 == 0o600
    if after is None and destination.exists():
        destination.rename(dest_dir / "saved")
    elif after is not None:
        runfiles.atomic(destination, after)
    if current is not None:
        runfiles.atomic(source, current)
    credentials.auth_write_back(source, destination, before)
    assert (source.read_text() if source.exists() else None) == wanted
    assert (source_dir / "agent-auth.lock").exists()
    assert locks == [source_dir / "agent-auth.lock"] * (
        2 if before is not None and after is not None and before != after else 1
    )


@pytest.mark.parametrize(
    "attack",
    ["symlink", "parent", "fifo", "oversized", "json", "array", "owner", "unicode"],
)
def test_auth_write_back_refuses_untrusted_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, attack: str
) -> None:
    source = runfiles.private_dir(tmp_path / "host") / "auth.json"
    source.write_text('{"value":"original"}')
    parent = runfiles.private_dir(tmp_path / "codex")
    destination = parent / "auth.json"
    outside = tmp_path / "outside"
    outside.write_text('{"value":"outside"}')
    if attack == "symlink":
        destination.symlink_to(outside)
    elif attack == "parent":
        parent.rename(tmp_path / "moved")
        parent.symlink_to(tmp_path / "moved", target_is_directory=True)
        destination.write_text('{"value":"outside"}')
    elif attack == "fifo":
        os.mkfifo(destination)
    elif attack == "oversized":
        destination.write_text("{" + " " * (1024 * 1024) + "}")
    elif attack == "owner":
        destination.write_text("{}")
        monkeypatch.setattr(os, "getuid", lambda: destination.stat().st_uid + 1)
    elif attack == "unicode":
        destination.write_bytes(b"\xff")
    else:
        destination.write_text("[1]" if attack == "array" else "invalid")
    reason = credentials.auth_write_back(source, destination, source.read_text())
    assert reason is not None
    expected = {
        "parent": "codex auth parent is redirected",
        "fifo": "codex auth is not an owned regular file",
        "owner": "codex auth is not an owned regular file",
        "oversized": "codex auth exceeds 1 MiB",
        "array": "auth: found array; expected object",
    }.get(attack, "cannot safely read a JSON object")
    assert reason == f"codex auth write-back skipped: {expected}\n"
    assert "outside" not in reason
    assert source.read_text() == '{"value":"original"}'
    assert not (source.parent / "agent-auth.lock").exists()


def test_auth_write_back_accepts_exact_size_limit(tmp_path: Path) -> None:
    source = runfiles.private_dir(tmp_path / "host") / "auth.json"
    destination = runfiles.private_dir(tmp_path / "codex") / "auth.json"
    text = '{"value":"' + "a" * (1024 * 1024 - 12) + '"}'
    assert len(text) == 1024 * 1024
    destination.write_text(text)
    source.write_text('{"value":"original"}')
    assert credentials.auth_write_back(source, destination, source.read_text()) is None
    assert source.read_text() == text


def test_auth_directory_is_pinned_and_reads_are_bounded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    destination = runfiles.private_dir(tmp_path / "codex") / "auth.json"
    destination.write_text("{}")
    opened = os.open
    wrapped = os.fdopen
    sizes: list[int] = []
    flags_seen: list[int] = []

    def checked_open(
        path: str | Path, flags: int, mode: int = 0o777, *, dir_fd: int | None = None
    ) -> int:
        if path == destination.parent:
            assert flags == os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            flags_seen.append(flags)
        return opened(path, flags, mode, dir_fd=dir_fd)

    @contextmanager
    def checked_file(fd: int, mode: Literal["rb"]) -> Generator[object]:
        with wrapped(fd, mode) as stream:

            class Reader:
                def fileno(self) -> int:
                    return stream.fileno()

                def read(self, size: int) -> bytes:
                    assert size == 1024 * 1024 + 1
                    sizes.append(size)
                    return stream.read(size)

            yield Reader()

    monkeypatch.setattr(os, "open", checked_open)
    monkeypatch.setattr(os, "fdopen", checked_file)
    assert credentials.auth_after(destination) == "{}"
    assert sizes == [1024 * 1024 + 1]
    assert flags_seen == [os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW]


@pytest.mark.parametrize(
    ("after", "why"),
    [
        ('{"value":"new","extra":true}', "auth.extra: found boolean; unexpected key"),
        ('{"tokens":[]}', "tokens: found array; expected object"),
        (
            '{"last_refresh":"2025-12-31T00:00:00Z"}',
            "last_refresh: found string; timestamp moved backwards",
        ),
    ],
)
def test_auth_content_refusal_is_logged_without_replacement(
    tmp_path: Path, after: str, why: str
) -> None:
    source = runfiles.private_dir(tmp_path / "host") / "auth.json"
    source.write_text(
        '{"value":"old","tokens":{},"last_refresh":"2026-01-01T00:00:00Z"}'
    )
    # Keep a valid tokens object for the timestamp case.
    data = json.loads(after)
    if "last_refresh" in data:
        data["tokens"] = {
            "id_token": "fixture",
            "access_token": "fixture",
            "refresh_token": "fixture",
        }
    target = runfiles.private_dir(tmp_path / "child") / "auth.json"
    target.write_text(json.dumps(data))
    before = source.read_text()
    assert (
        credentials.auth_write_back(source, target, before)
        == f"codex auth write-back skipped: {why}\n"
    )
    assert source.read_text() == before


def test_empty_auth_can_create_a_missing_source(tmp_path: Path) -> None:
    source = runfiles.private_dir(tmp_path / "host") / "auth.json"
    target = runfiles.private_dir(tmp_path / "child") / "auth.json"
    target.write_text("{}")
    assert credentials.auth_write_back(source, target, None) is None
    assert source.read_text() == "{}"


@pytest.mark.parametrize(
    ("document", "kind"),
    [
        (["never-log"], "array"),
        (87654321, "number"),
        ("never-log", "string"),
        (None, "null"),
        (True, "boolean"),
    ],
)
def test_auth_file_refusal_names_json_type_without_value(
    tmp_path: Path, document: object, kind: str
) -> None:
    source = runfiles.private_dir(tmp_path / "host") / "auth.json"
    target = runfiles.private_dir(tmp_path / "child") / "auth.json"
    source.write_text("{}")
    target.write_text(json.dumps(document))
    assert credentials.auth_write_back(source, target, "{}") == (
        f"codex auth write-back skipped: auth: found {kind}; expected object\n"
    )
    assert source.read_text() == "{}"
