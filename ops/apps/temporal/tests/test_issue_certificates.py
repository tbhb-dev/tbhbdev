# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ISSUER = Path(__file__).parents[1] / "issue-certificates.py"
DQT_PLAY = Path(__file__).parents[3] / "ansible/playbooks/dqt-temporal-certificates.yml"
FRONTEND = "frontend.example.invalid"
UI = "spiffe://tbhb.dev/test/ui"
PROOF = "spiffe://tbhb.dev/test/proof"

STEP = """#!/bin/sh
set -eu
if [ "$1 $2" = 'certificate verify' ]; then
    test "$#" -eq 5
    test "$4" = --roots
    test "$5" = "$TEST_CA/root.pem"
    leaf=${3##*/}
    printf '%s\\n' "$leaf" >> "$TEST_VAULT/verified"
    test "${VERIFY_FAULT:-}" != "$leaf"
    exit
fi
test "$1 $2" = 'ca certificate'
cert=$4
key=$5
shift 5
sans=
no_password=0
insecure=0
while [ "$#" -gt 0 ]; do
    case "$1" in
        --no-password)
            no_password=1
            shift
            ;;
        --insecure)
            insecure=1
            shift
            ;;
        --san)
            case "$2" in
                spiffe://*) sans="${sans}URI:$2," ;;
                *) sans="${sans}DNS:$2," ;;
            esac
            shift 2
            ;;
        *)
            shift 2
            ;;
    esac
done
test "$no_password" -eq 1
test "$insecure" -eq 1
case "$sans" in
    DNS:*) usage=serverAuth,clientAuth ;;
    *) usage=clientAuth ;;
esac
if [ "${CERT_FAULT:-}" = "$sans" ]; then
    usage=serverAuth
fi
printf 'subjectAltName=%s\\nextendedKeyUsage=%s\\n' "${sans%,}" "$usage" > "$cert.ext"
openssl req -new -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -subj / \\
    -keyout "$key" -out "$cert.csr"
openssl x509 -req -in "$cert.csr" -days 1 -CA "$TEST_CA/intermediate.pem" \\
    -CAkey "$TEST_CA/intermediate-key.pem" -CAcreateserial -extfile "$cert.ext" -out "$cert"
cat "$TEST_CA/intermediate.pem" >> "$cert"
touch "$TEST_VAULT/ca-called"
"""

VAULT = """#!/bin/sh
set -eu
test "$1" = 'secret'
test "$3" = "${EXPECT_VAULT:-Temporal}"
case "$2" in
    list)
        test "${VAULT_DENIED:-}" != 1
        if [ -n "${EXISTING_TITLE:-}" ]; then
            printf '%s\\t%s\\tSECURE_NOTE\\titem-id\\n' "$3" "$EXISTING_TITLE"
        fi ;;
    create)
        test "$#" -eq 4
        cat > "$TEST_VAULT/$4.json"
        echo 'test backend echoed its input' >&2
        cat "$TEST_VAULT/$4.json" >&2 ;;
    *) exit 1 ;;
esac
"""


@pytest.fixture
def environment(tmp_path: Path) -> dict[str, str]:
    for name, script in {"step": STEP, "tbhbdev": VAULT}.items():
        path = tmp_path / name
        path.write_text(script)
        path.chmod(0o700)
    for name in ("root", "intermediate"):
        subprocess.run(
            [
                "openssl",
                "req",
                "-new",
                "-newkey",
                "ec",
                "-nodes",
                "-pkeyopt",
                "ec_paramgen_curve:P-256",
                "-subj",
                f"/CN={name}",
                "-keyout",
                f"{name}-key.pem",
                "-out",
                f"{name}.csr",
            ],
            cwd=tmp_path,
            capture_output=True,
            check=True,
        )
    extensions = tmp_path / "ca.ext"
    extensions.write_text(
        "basicConstraints=critical,CA:TRUE\nkeyUsage=critical,keyCertSign\n"
    )
    for name, signer in (
        ("root", ["-signkey", "root-key.pem"]),
        (
            "intermediate",
            ["-CA", "root.pem", "-CAkey", "root-key.pem", "-CAcreateserial"],
        ),
    ):
        subprocess.run(
            [
                "openssl",
                "x509",
                "-req",
                "-in",
                f"{name}.csr",
                "-days",
                "1",
                "-extfile",
                "ca.ext",
                "-out",
                f"{name}.pem",
                *signer,
            ],
            cwd=tmp_path,
            capture_output=True,
            check=True,
        )
    return {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "TEST_CA": str(tmp_path),
        "TEST_VAULT": str(tmp_path),
    }


def _issue(
    environment: dict[str, str], *extra: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(ISSUER),
            "--ca-url",
            "https://ca.example.invalid",
            "--root",
            str(Path(environment["TEST_CA"]) / "root.pem"),
            "--provisioner",
            "test",
            "--provisioner-password-file",
            "/dev/null",
            "--frontend",
            FRONTEND,
            "--ui-identity",
            UI,
            "--proof-identity",
            PROOF,
            *extra,
        ],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )


def test_stores_three_verified_pairs_without_printing_keys(
    tmp_path: Path, environment: dict[str, str]
) -> None:
    result = _issue(environment)

    assert result.returncode == 0, result.stderr
    assert {path.stem for path in tmp_path.glob("*.json")} == {
        "Temporal server TLS",
        "Temporal UI client TLS",
        "Temporal proof client TLS",
    }
    keys = set()
    for path in tmp_path.glob("*.json"):
        fields = json.loads(path.read_text())
        assert fields["certificate"].count("BEGIN CERTIFICATE") == 2
        assert "BEGIN PRIVATE KEY" in fields["private-key"]
        keys.add(fields["private-key"])
    assert len(keys) == 3
    assert "PRIVATE KEY" not in result.stdout + result.stderr
    assert "Stored Temporal UI client TLS in the Temporal vault." in result.stdout


def test_vault_and_environment_name_every_item(
    tmp_path: Path, environment: dict[str, str]
) -> None:
    result = _issue(
        environment | {"EXPECT_VAULT": "Other"},
        "--vault",
        "Other",
        "--environment",
        "dqt",
    )

    assert result.returncode == 0, result.stderr
    assert {path.stem for path in tmp_path.glob("*.json")} == {
        "Temporal server TLS dqt",
        "Temporal UI client TLS dqt",
        "Temporal proof client TLS dqt",
    }
    assert "Stored Temporal UI client TLS dqt in the Other vault." in result.stdout


def test_unavailable_vault_stops_before_issuance(
    tmp_path: Path, environment: dict[str, str]
) -> None:
    result = _issue(environment | {"VAULT_DENIED": "1"})

    assert result.returncode != 0
    assert "Temporal vault" in result.stderr
    assert not (tmp_path / "ca-called").exists()


def test_existing_item_stops_before_issuance(
    tmp_path: Path, environment: dict[str, str]
) -> None:
    result = _issue(environment | {"EXISTING_TITLE": "Temporal UI client TLS"})

    assert result.returncode != 0
    assert "items already exist in the Temporal vault" in result.stderr
    assert not (tmp_path / "ca-called").exists()


def test_existing_item_stops_only_its_own_environment(
    tmp_path: Path, environment: dict[str, str]
) -> None:
    stopped = _issue(
        environment | {"EXISTING_TITLE": "Temporal UI client TLS dqt"},
        "--environment",
        "dqt",
    )
    assert stopped.returncode != 0
    assert "items already exist in the Temporal vault" in stopped.stderr
    assert not (tmp_path / "ca-called").exists()

    for extra, title in (
        ((), "Temporal UI client TLS dqt"),
        (("--environment", "dqt"), "Temporal UI client TLS"),
    ):
        result = _issue(environment | {"EXISTING_TITLE": title}, *extra)
        assert result.returncode == 0, result.stderr


def test_unverified_leaf_stops_all_vault_writes(
    tmp_path: Path, environment: dict[str, str]
) -> None:
    result = _issue(environment | {"CERT_FAULT": f"URI:{PROOF},"})

    assert result.returncode != 0
    assert "verify Temporal proof client TLS" in result.stderr
    assert (tmp_path / "ca-called").exists()
    assert not list(tmp_path.glob("*.json"))


def _play(
    tmp_path: Path, environment: dict[str, str], *flags: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "ansible.cli.playbook",
            "-i",
            "localhost,",
            "--limit",
            "localhost",
            str(DQT_PLAY),
            *flags,
        ],
        env=os.environ
        | environment
        | {"ANSIBLE_HOME": str(tmp_path / "ansible"), "ANSIBLE_NOCOLOR": "1"},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )


def test_dqt_play_check_needs_no_credentials_and_writes_no_items(
    tmp_path: Path, environment: dict[str, str]
) -> None:
    result = _play(tmp_path, environment | {"VAULT_DENIED": "1"}, "--check", "--diff")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "skipping: [localhost]" in result.stdout
    assert not (tmp_path / "ca-called").exists()
    assert not list(tmp_path.glob("*.json"))


@pytest.mark.parametrize(
    "verify_fault",
    ["", "Temporal server TLS dqt.pem", "Temporal UI client TLS dqt.pem"],
)
def test_dqt_play_verifies_both_leaves_and_writes_only_to_dqt(
    tmp_path: Path, environment: dict[str, str], verify_fault: str
) -> None:
    result = _play(
        tmp_path,
        environment | {"EXPECT_VAULT": "dqt", "VERIFY_FAULT": verify_fault},
        "--extra-vars",
        json.dumps(
            {
                "dqt_temporal_ca_url": "https://ca.example.invalid",
                "dqt_temporal_ca_root": str(tmp_path / "root.pem"),
                "dqt_temporal_ca_provisioner": "test",
                "dqt_temporal_ca_provisioner_password_file": "/dev/null",
                "dqt_temporal_frontend_dns": FRONTEND,
                "dqt_temporal_ui_identity": UI,
            }
        ),
    )

    if verify_fault:
        assert result.returncode != 0
        assert f"Could not verify {Path(verify_fault).stem}." in result.stdout
        assert not list(tmp_path.glob("*.json"))
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert (tmp_path / "verified").read_text().splitlines() == [
            "Temporal server TLS dqt.pem",
            "Temporal UI client TLS dqt.pem",
        ]
        assert {path.stem for path in tmp_path.glob("*.json")} == {
            "Temporal server TLS dqt",
            "Temporal UI client TLS dqt",
        }
