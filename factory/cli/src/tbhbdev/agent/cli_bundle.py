"""Gather the running CLI installation for packing on the driver."""

import hmac
import json
from importlib import metadata
from pathlib import Path

from tbhbdev import version
from tbhbdev.agent.decisions.cli_bundle import pack

PACKAGE = Path(__file__).parents[1]


def _raise_walk_error(error: OSError) -> None:
    raise error


def _files(root: Path) -> dict[str, bytes]:
    files: dict[str, bytes] = {}
    for folder, directories, names in root.walk(on_error=_raise_walk_error):
        if "__pycache__" in directories:
            directories.remove("__pycache__")
        for name in names:
            if not name.endswith(".pyc") and name != "__pycache__":
                path = folder / name
                files[path.relative_to(root.parent).as_posix()] = path.read_bytes()
    return files


def _pin(dist: metadata.Distribution) -> str:
    text = dist.read_text("direct_url.json")
    record = {} if text is None else json.loads(text)
    url = record.get("url")
    if url is None:
        return f"{dist.name}=={dist.version}"
    commit = (record.get("vcs_info") or {}).get("commit_id")
    if commit:
        source = url if url.startswith("git+") else f"git+{url}"
        subdirectory = record.get("subdirectory")
        suffix = f"#subdirectory={subdirectory}" if subdirectory else ""
        return f"{dist.name} @ {source}@{commit}{suffix}"
    return f"{dist.name} @ {url}"


def installed() -> tuple[bytes, str, str]:
    """Return the running CLI's bundle, build commit and bundle SHA-256."""
    dist = metadata.distribution(version.NAME)
    commit = version.installed_identity(dist)
    info = Path(str(dist.locate_file(f"{version.NAME}-{dist.version}.dist-info")))
    pins = {item.name: _pin(item) for item in metadata.distributions()}
    bundle, digest = pack(
        _files(PACKAGE), _files(info), identity=commit, distributions=pins
    )
    return bundle, commit, digest


def matches(lib: Path, sha256: str) -> bool:
    """Whether the files under LIB, the extracted bundle, repack to SHA256."""
    try:
        files = {
            path.relative_to(lib).as_posix(): path.read_bytes()
            for path in sorted(lib.rglob("*"))
            if path.is_file(follow_symlinks=False) and "__pycache__" not in path.parts
        }
    except OSError:
        return False
    text = files.pop("requirements.txt", b"").decode(errors="replace")
    pins = text.removesuffix("\n").split("\n") if text else []
    # `pack` sorts pins by name, so each pin keeps its place under an index key.
    _, digest = pack(
        files,
        {},
        identity="0" * 40,
        distributions={f"{index:09}": pin for index, pin in enumerate(pins)},
    )
    return hmac.compare_digest(digest, sha256)
