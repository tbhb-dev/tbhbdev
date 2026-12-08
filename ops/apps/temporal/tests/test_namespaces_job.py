import os
import stat
import subprocess
from pathlib import Path

NAMESPACES_JOB = Path(__file__).parents[1] / "namespaces-job.sh"
CONNECTION = (
    "--address temporal:7233 --tls-ca-path /certs/ca.pem"
    " --tls-cert-path /certs/client.pem --tls-key-path /certs/client-key.pem"
    " --tls-server-name temporal"
)


def _run_with_fake_cli(
    tmp_path: Path, existing: set[str]
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    log = tmp_path / "calls.log"
    cli = tmp_path / "bin" / "temporal"
    cli.parent.mkdir()
    cli.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$*" >> "{log}"\n'
        'case "$*" in\n'
        + "".join(
            f'  *"namespace describe --namespace {name} "*) exit 0 ;;\n'
            for name in sorted(existing)
        )
        + '  *"namespace describe"*) echo "namespace not found" >&2; exit 1 ;;\n'
        "esac\n"
    )
    cli.chmod(cli.stat().st_mode | stat.S_IXUSR)
    result = subprocess.run(
        ["sh", str(NAMESPACES_JOB)],
        capture_output=True,
        text=True,
        env={"PATH": f"{cli.parent}:{os.environ['PATH']}"},
        check=False,
    )
    calls = log.read_text().splitlines() if log.exists() else []
    return result, calls


def test_script_names_every_namespace_with_its_retention() -> None:
    text = NAMESPACES_JOB.read_text()
    assert text.splitlines()[0] == "#!/bin/sh"
    assert "set -eu" in text
    assert "workflows 14d" in text
    assert "sandbox 1d" in text
    assert "host-health 1d" in text


def test_creates_every_namespace_over_mutual_tls(tmp_path: Path) -> None:
    result, calls = _run_with_fake_cli(tmp_path, set())

    assert result.returncode == 0, result.stderr
    assert calls == [
        f"operator namespace describe --namespace workflows {CONNECTION}",
        f"operator namespace create --namespace workflows --retention 14d {CONNECTION}",
        f"operator namespace describe --namespace sandbox {CONNECTION}",
        f"operator namespace create --namespace sandbox --retention 1d {CONNECTION}",
        f"operator namespace describe --namespace host-health {CONNECTION}",
        f"operator namespace create --namespace host-health --retention 1d {CONNECTION}",
    ]


def test_rerun_with_every_namespace_existing_changes_nothing(tmp_path: Path) -> None:
    result, calls = _run_with_fake_cli(
        tmp_path, {"workflows", "sandbox", "host-health"}
    )

    assert result.returncode == 0, result.stderr
    assert calls == [
        f"operator namespace describe --namespace workflows {CONNECTION}",
        f"operator namespace describe --namespace sandbox {CONNECTION}",
        f"operator namespace describe --namespace host-health {CONNECTION}",
    ]


def test_creates_only_the_missing_namespace(tmp_path: Path) -> None:
    result, calls = _run_with_fake_cli(tmp_path, {"workflows", "sandbox"})

    assert result.returncode == 0, result.stderr
    assert [call for call in calls if " create " in call] == [
        f"operator namespace create --namespace host-health --retention 1d {CONNECTION}",
    ]
