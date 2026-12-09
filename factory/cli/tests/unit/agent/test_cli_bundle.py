"""Check that the gather step packs the installed CLI and pins its dependencies."""

import hashlib
import io
import json
import tarfile
from importlib.metadata import PathDistribution
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest

from tbhbdev.agent import cli_bundle

if TYPE_CHECKING:
    from pathlib import Path

COMMIT = "0123456789abcdef0123456789abcdef01234567"
WHEEL = "https://example.test/telemetry-0-py3-none-any.whl"
VCS_URL = "https://example.test/vcs.git"
PREFIXED_VCS_URL = "git+https://example.test/prefixed.git"
SUBDIRECTORY_URL = "https://example.test/mono.git"


def write_installation(root: Path) -> list[PathDistribution]:
    files = {
        "tbhbdev/__init__.py": b"",
        "tbhbdev/cli.py": b"# CLI\n",
        "tbhbdev/loose.pyc": b"cache",
        "tbhbdev/__pycache__/cli.cpython-315.pyc": b"cache",
        "tbhbdev-0.dist-info/METADATA": b"Name: tbhbdev\nVersion: 0\n",
        "tbhbdev-0.dist-info/direct_url.json": json.dumps(
            {"url": "https://example.test/tbhbdev", "vcs_info": {"commit_id": COMMIT}}
        ).encode(),
        "plain-1.0.dist-info/METADATA": b"Name: plain\nVersion: 1.0\n",
        "telemetry-0.dist-info/METADATA": b"Name: telemetry\nVersion: 0\n",
        "telemetry-0.dist-info/direct_url.json": json.dumps(
            {"url": WHEEL, "archive_info": {}}
        ).encode(),
        "vcs-0.dist-info/METADATA": b"Name: vcs\nVersion: 0\n",
        "vcs-0.dist-info/direct_url.json": json.dumps(
            {"url": VCS_URL, "vcs_info": {"commit_id": COMMIT}}
        ).encode(),
        "prefixed-0.dist-info/METADATA": b"Name: prefixed\nVersion: 0\n",
        "prefixed-0.dist-info/direct_url.json": json.dumps(
            {"url": PREFIXED_VCS_URL, "vcs_info": {"commit_id": COMMIT}}
        ).encode(),
        "nested-0.dist-info/METADATA": b"Name: nested\nVersion: 0\n",
        "nested-0.dist-info/direct_url.json": json.dumps(
            {
                "url": SUBDIRECTORY_URL,
                "vcs_info": {"commit_id": COMMIT},
                "subdirectory": "lib/nested",
            }
        ).encode(),
    }
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return [
        PathDistribution(root / "tbhbdev-0.dist-info"),
        PathDistribution(root / "plain-1.0.dist-info"),
        PathDistribution(root / "telemetry-0.dist-info"),
        PathDistribution(root / "vcs-0.dist-info"),
        PathDistribution(root / "prefixed-0.dist-info"),
        PathDistribution(root / "nested-0.dist-info"),
    ]


def test_installed_packs_the_recorded_build(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    distributions = write_installation(tmp_path)
    monkeypatch.setattr(cli_bundle, "PACKAGE", tmp_path / "tbhbdev")
    monkeypatch.setattr(
        cli_bundle.metadata, "distribution", Mock(return_value=distributions[0])
    )
    monkeypatch.setattr(cli_bundle.metadata, "distributions", lambda: distributions)
    bundle, commit, digest = cli_bundle.installed()
    assert commit == COMMIT
    assert digest == hashlib.sha256(bundle).hexdigest()
    with tarfile.open(fileobj=io.BytesIO(bundle), mode="r:") as archive:
        assert archive.getnames() == [
            "requirements.txt",
            "tbhbdev-0.dist-info/METADATA",
            "tbhbdev-0.dist-info/direct_url.json",
            "tbhbdev/__init__.py",
            "tbhbdev/cli.py",
        ]
        payload = archive.extractfile("requirements.txt")
        assert payload is not None
        with payload:
            assert (
                payload.read()
                == (
                    f"nested @ git+{SUBDIRECTORY_URL}@{COMMIT}"
                    f"#subdirectory=lib/nested\n"
                    f"plain==1.0\n"
                    f"prefixed @ {PREFIXED_VCS_URL}@{COMMIT}\n"
                    f"telemetry @ {WHEEL}\n"
                    f"vcs @ git+{VCS_URL}@{COMMIT}\n"
                ).encode()
            )


def extract(bundle: bytes, lib: Path) -> None:
    with tarfile.open(fileobj=io.BytesIO(bundle), mode="r:") as archive:
        archive.extractall(lib, filter="data")


def test_matches_the_extracted_bundle_only_while_it_is_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    distributions = write_installation(tmp_path / "site")
    monkeypatch.setattr(cli_bundle, "PACKAGE", tmp_path / "site" / "tbhbdev")
    monkeypatch.setattr(
        cli_bundle.metadata, "distribution", Mock(return_value=distributions[0])
    )
    monkeypatch.setattr(cli_bundle.metadata, "distributions", lambda: distributions)
    bundle, _, digest = cli_bundle.installed()
    lib = tmp_path / "lib"
    extract(bundle, lib)
    cache = lib / "tbhbdev" / "__pycache__"
    cache.mkdir()
    (cache / "cli.pyc").write_bytes(b"cache")

    assert cli_bundle.matches(lib, digest)

    (lib / "tbhbdev" / "cli.py").write_bytes(b"# edited\n")
    assert not cli_bundle.matches(lib, digest)


@pytest.mark.parametrize("change", ["pins", "added", "removed"])
def test_does_not_match_a_bundle_with_other_pins_or_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    distributions = write_installation(tmp_path / "site")
    monkeypatch.setattr(cli_bundle, "PACKAGE", tmp_path / "site" / "tbhbdev")
    monkeypatch.setattr(
        cli_bundle.metadata, "distribution", Mock(return_value=distributions[0])
    )
    monkeypatch.setattr(cli_bundle.metadata, "distributions", lambda: distributions)
    bundle, _, digest = cli_bundle.installed()
    lib = tmp_path / "lib"
    extract(bundle, lib)

    if change == "pins":
        (lib / "requirements.txt").write_bytes(b"plain==1.0\n")
    elif change == "added":
        (lib / "tbhbdev" / "extra.py").write_bytes(b"")
    else:
        (lib / "tbhbdev" / "cli.py").unlink()

    assert not cli_bundle.matches(lib, digest)


def test_does_not_match_a_missing_bundle(tmp_path: Path) -> None:
    assert not cli_bundle.matches(tmp_path / "absent", "0" * 64)


def test_does_not_match_a_bundle_with_an_unreadable_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "cli.py").write_bytes(b"")
    monkeypatch.setattr(
        cli_bundle.Path, "read_bytes", Mock(side_effect=PermissionError)
    )

    assert not cli_bundle.matches(tmp_path, "0" * 64)


def test_package_is_the_tbhbdev_directory() -> None:
    assert cli_bundle.PACKAGE.name == "tbhbdev"
    assert (cli_bundle.PACKAGE / "agent" / "cli_bundle.py").is_file()


def test_bundle_of_the_running_package_holds_only_tbhbdev_entries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    distributions = write_installation(tmp_path)
    monkeypatch.setattr(
        cli_bundle.metadata, "distribution", Mock(return_value=distributions[0])
    )
    monkeypatch.setattr(cli_bundle.metadata, "distributions", list)
    bundle, _, _ = cli_bundle.installed()
    with tarfile.open(fileobj=io.BytesIO(bundle), mode="r:") as archive:
        names = [
            name
            for name in archive.getnames()
            if name != "requirements.txt"
            and not name.startswith("tbhbdev-0.dist-info/")
        ]
    assert names
    assert all(name.startswith("tbhbdev/") for name in names)
    assert len(bundle) < 5_000_000


def test_installed_propagates_a_walk_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    distributions = write_installation(tmp_path)
    package = tmp_path / "tbhbdev"
    monkeypatch.setattr(cli_bundle, "PACKAGE", package)
    monkeypatch.setattr(
        cli_bundle.metadata, "distribution", Mock(return_value=distributions[0])
    )
    monkeypatch.setattr(cli_bundle.metadata, "distributions", lambda: distributions)
    package.rename(tmp_path / "unavailable")
    with pytest.raises(FileNotFoundError, match="tbhbdev"):
        cli_bundle.installed()
