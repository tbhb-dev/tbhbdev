"""Refusal, safety, cleanup, and I/O error tests for `o11y render`."""

import os
import stat
from pathlib import Path
from typing import override

import pytest
from tbhbops.o11y import render as model
from tbhbops_cli.o11y import filesystem
from tbhbops_cli.o11y import render as command
from tbhbops_cli.testing.o11y_fixture import SOURCE, Fake, render_fixture
from tbhbops_cli.testing.o11y_render_fixture import (
    OUTPUT,
    RENDER_ENV,
    RENDER_MAIL,
    render_run,
    targets,
)


@pytest.mark.parametrize(
    ("env", "names"),
    [
        pytest.param({}, tuple(RENDER_ENV), id="bats-unset-required"),
        pytest.param(
            RENDER_ENV | {"O11Y_GRAFANA_OWNER_LOGIN": "bad owner"},
            ("O11Y_GRAFANA_OWNER_LOGIN",),
            id="bats-owner-validated-privately",
        ),
        pytest.param(
            RENDER_ENV | {"O11Y_DISK_RESERVE_GB": "08"},
            ("O11Y_DISK_RESERVE_GB",),
            id="bats-bad-reserve",
        ),
        pytest.param(
            RENDER_ENV | {"O11Y_ALERT_EMAIL_TO": "to@example.invalid"},
            tuple(RENDER_MAIL)[1:],
            id="bats-recipient-without-smtp",
        ),
    ],
)
def test_render_refuses_before_writing(
    env: dict[str, str], names: tuple[str, ...]
) -> None:
    fs = Fake()
    code, out, err = render_run(fs, env)
    assert (code, out) == (1, "")
    for name in names:
        assert name in err
    for value in env.values():
        assert value not in err
    assert fs.calls == []


def test_render_unhashable_file_reports_no_value() -> None:
    fs = Fake()
    render_fixture(fs)
    fs.denied.add(SOURCE / "config/loki/config.yaml")
    assert render_run(fs) == (
        1,
        "",
        (
            "tbhbops o11y render: render: RenderConfig config/loki "
            "failed: PermissionError\n"
        ),
    )


@pytest.mark.parametrize("mode", [stat.S_IFIFO])
def test_render_refuses_special_files(mode: int) -> None:
    fs = Fake()
    render_fixture(fs)
    fs.modes[SOURCE / "config/loki/unsafe"] = mode
    assert render_run(fs) == (
        1,
        "",
        (
            "tbhbops o11y render: render source must contain only "
            "regular files and directories\n"
        ),
    )


def test_render_skips_other_entries_and_cleans_incoming() -> None:
    fs = Fake()
    render_fixture(fs)
    fs.mkdir(OUTPUT / "config/.incoming-loki")
    fs.write_atomic(OUTPUT / "config/.incoming-loki/stale", "stale", 0o600)
    fs.write_atomic(SOURCE / "config/ignore", "not a directory", 0o600)
    assert render_run(fs) == (0, "", "")
    assert set(targets(fs)) == {"O11Y_CONFIG_GRAFANA", "O11Y_CONFIG_LOKI"}
    assert not any(".incoming-" in str(p) for p in fs.modes)
    assert not any(p.name == "stale" for p in fs.modes)


@pytest.mark.parametrize("operation", ["copy", "manifest"])
def test_render_disappearing_file(operation: str) -> None:
    class Disappearing(Fake):
        @override
        def lstat(self, path: Path) -> os.stat_result | None:
            return None

    fs = Disappearing(modes={Path("/tree/file"): stat.S_IFREG})
    if operation == "copy":
        checked = model.check(RENDER_ENV)
        assert isinstance(checked, model.Settings)
        with pytest.raises(FileNotFoundError):
            command._copy_tree(fs, Path("/tree"), Path("/target"), checked, ([], []))
    else:
        with pytest.raises(FileNotFoundError):
            command.tree_files(fs, Path("/tree"))


def test_manifest_tree_ignores_special_entries() -> None:
    fs = Fake(modes={Path("/tree/pipe"): stat.S_IFIFO})
    assert command.tree_files(fs, Path("/tree")) == {}


@pytest.mark.parametrize("early", [False, True])
def test_render_missing_config_entry(early: bool) -> None:
    class Missing(Fake):
        seen = False

        @override
        def list_dir(self, path: Path) -> tuple[str, ...]:
            names = super().list_dir(path)
            if path == SOURCE / "config":
                if early or self.seen:
                    return (*names, "missing")
                self.seen = True
            return names

    fs = Missing()
    render_fixture(fs)
    if early:
        fs.calls.clear()
        assert render_run(fs) == (
            1,
            "",
            "tbhbops o11y render: render: ValidateSource . failed: FileNotFoundError\n",
        )
        assert fs.calls == []
    else:
        assert render_run(fs) == (0, "", "")


def test_render_missing_diagnostics_have_exact_messages() -> None:
    assert render_run(Fake(), {}) == (
        1,
        "",
        (
            "tbhbops o11y render: O11Y_DATA_DIR is not set\n"
            "O11Y_GRAFANA_ROOT_URL is not set\n"
            "O11Y_GRAFANA_OWNER_LOGIN is not set\n"
        ),
    )


@pytest.mark.parametrize("name", ["compose.yaml", "compose.tools.yaml"])
@pytest.mark.parametrize("directory", [False, True])
def test_render_missing_compose_before_writing(name: str, directory: bool) -> None:
    fs = Fake()
    render_fixture(fs)
    fs.unlink(SOURCE / name)
    if directory:
        fs.mkdir(SOURCE / name)
    fs.calls.clear()
    assert render_run(fs) == (
        1,
        "",
        f"tbhbops o11y render: render: source is missing {name}\n",
    )
    assert fs.calls == []


@pytest.mark.parametrize(
    "relative", [".tmp.compose.yaml", "config/loki/.tmp.config.yaml"]
)
def test_render_temp_source_before_writing(relative: str) -> None:
    fs = Fake()
    render_fixture(fs)
    fs.write_atomic(SOURCE / relative, "collision", 0o600)
    fs.calls.clear()
    assert render_run(fs) == (
        1,
        "",
        (
            f"tbhbops o11y render: render: source temporary file {relative!r} "
            "is not supported\n"
        ),
    )
    assert fs.calls == []


def test_render_refuses_symlinked_config_directory() -> None:
    fs = Fake()
    render_fixture(fs)
    fs.modes[SOURCE / "config/linked"] = stat.S_IFLNK
    fs.calls.clear()
    assert render_run(fs) == (
        1,
        "",
        (
            "tbhbops o11y render: render: source symlink 'config/linked' "
            "is not supported\n"
        ),
    )
    assert fs.calls == []


def test_render_symlinked_parent_and_inner_symlink(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    real = root / "real"
    real.mkdir()
    link = root / "link"
    link.symlink_to(real, target_is_directory=True)
    fs = filesystem.LocalFilesystem()
    source = root / "source"
    render_fixture(fs, source)
    output = link / "nested/output"
    assert render_run(fs, source=source, output=output) == (0, "", "")
    assert fs.root == real / "nested/output"
    assert fs.list_dir(real / "nested/output") == ("config", "release")
    assert str(real / "nested/output/config") in (output / "release/.env").read_text()
    # Output components remain protected after resolving the trusted root.
    for child in (output / "release").iterdir():
        child.unlink()
    (output / "release").rmdir()
    (output / "release").symlink_to(real, target_is_directory=True)
    assert render_run(fs, source=source, output=output) == (
        1,
        "",
        "tbhbops o11y render: render: WriteRelease release failed: OSError\n",
    )
    (output / "release").unlink()
    assert render_run(fs, source=source, output=output) == (0, "", "")
    (output / "config").rename(output / "saved")
    (output / "config").symlink_to(real, target_is_directory=True)
    assert render_run(fs, source=source, output=output) == (
        1,
        "",
        ("tbhbops o11y render: render: EnsureDir config failed: NotADirectoryError\n"),
    )
    assert not (real / ".env").exists()


@pytest.mark.parametrize("failure", ["copy", "chmod", "hash", "manifest", "rename"])
@pytest.mark.parametrize("source_manifest", [False, True])
def test_render_failure_cleans_exact_incoming_files(
    failure: str, source_manifest: bool
) -> None:
    incoming = OUTPUT / "config/.incoming-grafana"

    class Failing(Fake):
        @override
        def read_bytes(self, path: Path) -> bytes:
            if (failure == "copy" and path == SOURCE / "config/grafana/rules.yaml") or (
                failure == "hash" and path == incoming / "rules.yaml"
            ):
                message = "sensitive value"
                raise PermissionError(message)
            return super().read_bytes(path)

        @override
        def chmod(self, path: Path, mode: int) -> None:
            if failure == "chmod" and path == incoming:
                message = "sensitive value"
                raise ValueError(message)
            super().chmod(path, mode)

        @override
        def write_atomic(self, path: Path, text: str | bytes, mode: int) -> None:
            if failure == "manifest" and path == incoming / "MANIFEST.sha256":
                message = "sensitive value"
                raise PermissionError(message)
            super().write_atomic(path, text, mode)

        @override
        def rename(self, source: Path, target: Path) -> None:
            if failure == "rename":
                message = "sensitive value"
                raise PermissionError(message)
            super().rename(source, target)

    fs = Failing()
    render_fixture(fs)
    if source_manifest:
        fs.write_atomic(SOURCE / "config/grafana/MANIFEST.sha256", "old", 0o644)
    code, out, err = render_run(fs)
    exc = "ValueError" if failure == "chmod" else "PermissionError"
    assert (code, out, err) == (
        1,
        "",
        f"tbhbops o11y render: render: RenderConfig config/grafana failed: {exc}\n",
    )
    assert not any(path == incoming or incoming in path.parents for path in fs.modes)
    assert fs.files[SOURCE / "config/grafana/rules.yaml"].startswith("@O11Y_")


def test_render_output_creation_failure_is_private() -> None:
    class Failing(Fake):
        @override
        def prepare_output(self, path: Path) -> Path:
            message = "sensitive value"
            raise PermissionError(message)

    fs = Failing()
    render_fixture(fs)
    assert render_run(fs) == (
        1,
        "",
        "tbhbops o11y render: render: PrepareOutput . failed: PermissionError\n",
    )


def test_render_failure_after_atomic_write_cleans_incoming(tmp_path: Path) -> None:
    class Failing(filesystem.LocalFilesystem):
        @override
        def write_atomic(self, path: Path, text: str | bytes, mode: int) -> None:
            super().write_atomic(path, text, mode)
            if path.name == "rules.yaml" and path.parent.name == ".incoming-grafana":
                raise OSError

    fs = Failing()
    root = tmp_path.resolve()
    source, output = root / "source", root / "output"
    render_fixture(fs, source)
    assert render_run(fs, source=source, output=output) == (
        1,
        "",
        "tbhbops o11y render: render: RenderConfig config/grafana failed: OSError\n",
    )
    assert not tuple((output / "config").iterdir())
    assert not tuple(output.rglob(".tmp.*"))
    assert (source / "config/grafana/rules.yaml").exists()


def test_render_opens_only_from_resolved_root_downward(tmp_path: Path) -> None:
    fs = filesystem.LocalFilesystem()
    base = tmp_path.resolve()
    ancestor = base / "ancestor"
    root = ancestor / "out"
    mask = os.umask(0)
    try:
        assert fs.prepare_output(root) == root
    finally:
        os.umask(mask)
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    # Introduce a symlink above the trusted root after its one resolution.
    # Every render operation must still open directly from that root.
    ancestor.rename(base / "moved")
    ancestor.symlink_to(base / "moved", target_is_directory=True)
    fs.mkdir(root / "nested")
    path = root / "nested/file"
    fs.write_atomic(path, "content", 0o600)
    assert fs.read_text(path) == "content"
    assert fs.read_bytes(path) == b"content"
    assert fs.lstat(path) == path.lstat()
    fs.chown(path, path.stat().st_uid, path.stat().st_gid)
    fs.chmod(path, 0o644)
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert fs.list_dir(root / "nested") == ("file",)
    fs.rename(path, root / "renamed")
    assert not path.exists()
    assert (root / "renamed").read_text() == "content"
    fs.unlink(root / "renamed")
    fs.rmdir(root / "nested")
    assert not tuple(root.iterdir())
    assert fs.root == root
    # Init's filesystem still refuses a symlinked ancestor.
    with pytest.raises(OSError, match=r"Not a directory|Too many levels"):
        filesystem.LocalFilesystem().list_dir(root)


@pytest.mark.parametrize(
    ("kind", "relative"),
    [
        ("EnsureDir", "config"),
        ("CopyCompose", "release/compose.yaml"),
        ("CopyCompose", "release/compose.tools.yaml"),
        ("ReadConfigs", "config"),
    ],
)
def test_render_io_error_identifies_step_and_path(kind: str, relative: str) -> None:
    class Failing(Fake):
        scans = 0

        @override
        def mkdir(self, path: Path) -> None:
            if kind == "EnsureDir" and path == OUTPUT / "config":
                raise PermissionError
            super().mkdir(path)

        @override
        def list_dir(self, path: Path) -> tuple[str, ...]:
            if path == SOURCE / "config":
                self.scans += 1
                if kind == "ReadConfigs" and self.scans == 2:
                    raise PermissionError
            return super().list_dir(path)

    fs = Failing()
    render_fixture(fs)
    if kind == "CopyCompose":
        fs.denied.add(SOURCE / Path(relative).name)
    assert render_run(fs) == (
        1,
        "",
        f"tbhbops o11y render: render: {kind} {relative} failed: PermissionError\n",
    )
