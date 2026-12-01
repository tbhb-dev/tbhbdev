"""Execute the host shell verifier against a retained CLI bundle."""

import hashlib
import subprocess
import tarfile
lazy from pathlib import Path

import pytest

from tbhbdev.alpha.agent.launch.decisions import bootstrap


@pytest.mark.parametrize(
    ("archive_state", "exit_code"),
    [("matching", 0), ("changed", 65), ("missing", 65), ("directory", 65)],
)
def test_verify_before_running(
    tmp_path: Path, archive_state: str, exit_code: int
) -> None:
    shipped = tmp_path / "shipped.py"
    shipped.write_text("# shipped\n", encoding="utf-8")
    cli = tmp_path / "run.cli"
    lib = cli / "lib"
    lib.mkdir(parents=True)
    extracted = lib / shipped.name
    extracted.write_text("# edited\n", encoding="utf-8")
    archive = cli / "bundle.tar"
    with tarfile.open(archive, "w") as bundle:
        bundle.add(shipped, arcname=shipped.name)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()

    if archive_state == "changed":
        with archive.open("ab") as output:
            output.write(b"changed")
    elif archive_state in {"missing", "directory"}:
        archive.unlink()
        if archive_state == "directory":
            archive.mkdir()

    script = bootstrap.verify("$d/run.cli", digest) + 'touch "$d/started"\n'
    result = subprocess.run(
        ["/bin/sh", "-c", script], env={"d": str(tmp_path)}, check=False
    )

    assert result.returncode == exit_code
    assert (tmp_path / "started").exists() == (exit_code == 0)
    assert extracted.read_text(encoding="utf-8") == (
        "# shipped\n" if exit_code == 0 else "# edited\n"
    )
