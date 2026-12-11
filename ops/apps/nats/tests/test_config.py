import base64
import json
import os
import socket
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import jinja2
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

APP = Path(__file__).parents[1]
SECRET = "s3&cret<'>"
ROUTE_TIMEOUT = 10
ROUTES = ["10.0.0.9:6222", "10.0.0.10:6222"]


def _find_server() -> Path:
    runfiles = Path(os.environ["TEST_SRCDIR"])
    (server,) = runfiles.glob("*nats_server_linux_*/nats-server")
    return server


def _b32(data: bytes) -> str:
    return base64.b32encode(data).decode().rstrip("=")


def _crc16(data: bytes) -> int:
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = (
                ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
            )
    return crc


def _nkey(prefix: int, key: Ed25519PrivateKey) -> str:
    public = key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    body = bytes([prefix]) + public
    return _b32(body + _crc16(body).to_bytes(2, "little"))


def _jwt(signer: Ed25519PrivateKey, claims: dict[str, Any]) -> str:
    def part(value: dict[str, Any]) -> str:
        raw = json.dumps(value, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    head = part({"typ": "JWT", "alg": "ed25519-nkey"})
    body = part({"jti": "test", "iat": 1, "iss": _nkey(14 << 3, signer), **claims})
    signature = base64.urlsafe_b64encode(signer.sign(f"{head}.{body}".encode()))
    return f"{head}.{body}.{signature.decode().rstrip('=')}"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def trust() -> dict[str, Any]:
    operator, system, gateway = (Ed25519PrivateKey.generate() for _ in range(3))
    system_id, gateway_id = _nkey(0, system), _nkey(0, gateway)
    return {
        "operator_jwt": _jwt(
            operator,
            {
                "name": "ops",
                "sub": _nkey(14 << 3, operator),
                "nats": {"type": "operator", "version": 2, "system_account": system_id},
            },
        ),
        "system_account": system_id,
        "accounts": {
            system_id: _jwt(
                operator,
                {
                    "name": "SYS",
                    "sub": system_id,
                    "nats": {"type": "account", "version": 2},
                },
            ),
            gateway_id: _jwt(
                operator,
                {
                    "name": "GATEWAY",
                    "sub": gateway_id,
                    "nats": {"type": "account", "version": 2},
                },
            ),
        },
    }


def render(
    tmp_path: Path,
    trust: dict[str, Any],
    node_class: str,
    without: tuple[str, ...] = (),
    **overrides: Any,
) -> Path:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(APP),
        undefined=jinja2.StrictUndefined,
        trim_blocks=True,
        keep_trailing_newline=True,
    )
    settings = {
        "node_class": node_class,
        "server_name": f"{node_class}-1",
        "client_addr": "127.0.0.1",
        "client_port": _free_port(),
        "cluster_name": "tbhb",
        "cluster_addr": "127.0.0.1",
        "cluster_port": _free_port(),
        "routes": [],
        "route_user": "route",
        "route_password": SECRET,
        "route_auth_timeout": 2,
        "lame_duck_duration": "2m",
        "lame_duck_grace_period": "10s",
        "log_file": str(tmp_path / "nats.log"),
        "log_size_limit": 1048576,
        "log_max_num": 7,
        "store_dir": str(tmp_path / "jetstream"),
        **trust,
        **overrides,
    }
    for name in without:
        del settings[name]
    path = tmp_path / "nats.conf"
    path.write_text(env.get_template("nats.conf.j2").render(settings))
    return path


@contextmanager
def running(config: Path) -> Iterator[None]:
    proc = subprocess.Popen([_find_server(), "-c", config], stderr=subprocess.DEVNULL)
    try:
        yield
    finally:
        proc.terminate()
        proc.wait(timeout=ROUTE_TIMEOUT)


def wait_for(log: Path, text: str) -> bool:
    deadline = time.monotonic() + ROUTE_TIMEOUT
    while time.monotonic() < deadline:
        if log.exists() and text in log.read_text():
            return True
        time.sleep(0.2)
    return False


@pytest.mark.parametrize("node_class", ["voter", "storage"])
def test_rendered_config_passes_the_server_check(
    tmp_path: Path, trust: dict[str, Any], node_class: str
) -> None:
    config = render(tmp_path, trust, node_class, routes=ROUTES)
    result = subprocess.run(
        [_find_server(), "-t", "-c", config],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("node_class", ["voter", "storage"])
def test_routes_are_authorized_and_log_files_are_counted(
    tmp_path: Path, trust: dict[str, Any], node_class: str
) -> None:
    text = render(tmp_path, trust, node_class, routes=["10.0.0.9:6222"]).read_text()
    assert "authorization {" in text
    assert '"nats-route://route:s3%26cret%3C%27%3E@10.0.0.9:6222"' in text
    assert "log_max_num: 7" in text
    assert "resolver: MEMORY" in text


@pytest.mark.parametrize("node_class", ["voter", "storage"])
def test_every_entry_has_its_own_line(
    tmp_path: Path, trust: dict[str, Any], node_class: str
) -> None:
    text = render(tmp_path, trust, node_class, routes=ROUTES).read_text()
    lines = text.splitlines()
    route_lines = [line for line in lines if "nats-route://" in line]
    assert len(route_lines) == len(ROUTES)
    assert all(line.count("nats-route://") == 1 for line in route_lines)
    account_lines = [line for line in lines if line.strip().startswith('"A')]
    assert len(account_lines) == len(trust["accounts"])
    assert all(line.count(": ") == 1 for line in account_lines)


@pytest.mark.parametrize("node_class", ["voter", "storage"])
def test_empty_accounts_still_pass_the_server_check(
    tmp_path: Path, trust: dict[str, Any], node_class: str
) -> None:
    config = render(tmp_path, trust, node_class, accounts={})
    result = subprocess.run(
        [_find_server(), "-t", "-c", config],
        capture_output=True,
        text=True,
        check=False,
    )
    assert "resolver_preload: {\n}" in config.read_text()
    assert result.returncode == 0, result.stderr


def test_jetstream_is_on_for_voters_and_single_only(
    tmp_path: Path, trust: dict[str, Any]
) -> None:
    for node_class, expected in {
        "voter": True,
        "storage": False,
        "single": True,
    }.items():
        text = render(tmp_path, trust, node_class).read_text()
        assert ("jetstream {" in text) is expected


@pytest.mark.parametrize("node_class", ["voter", "storage", "single"])
def test_payload_and_pending_limits_are_set_for_every_class(
    tmp_path: Path, trust: dict[str, Any], node_class: str
) -> None:
    config = render(tmp_path, trust, node_class, routes=ROUTES)
    text = config.read_text()
    assert "\nmax_payload: 27262976\n" in text
    assert "\nmax_pending: 134217728\n" in text
    _check_with_the_server(config)


@pytest.mark.parametrize("limit", ["64MB", 67108864])
def test_max_memory_store_comes_from_a_variable(
    tmp_path: Path, trust: dict[str, Any], limit: str | int
) -> None:
    config = render(tmp_path, trust, "single", max_memory_store=limit)
    text = config.read_text()
    assert "jetstream {\n  store_dir: " in text
    assert f"\n  max_memory_store: {limit}\n}}\n" in text
    _check_with_the_server(config)


def test_max_memory_store_is_left_out_when_unset(
    tmp_path: Path, trust: dict[str, Any]
) -> None:
    assert "max_memory_store:" not in render(tmp_path, trust, "single").read_text()


def _check_with_the_server(config: Path) -> None:
    result = subprocess.run(
        [_find_server(), "-t", "-c", config],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("node_class", ["voter", "storage"])
def test_no_routes_means_no_cluster_block_and_no_route_secret(
    tmp_path: Path, trust: dict[str, Any], node_class: str
) -> None:
    settings = {"route_user": None, "route_password": None}
    config = render(tmp_path, trust, node_class, routes=[], **settings)
    text = config.read_text()
    assert "cluster" not in text
    assert "authorization" not in text
    _check_with_the_server(config)


def test_single_with_no_routes_has_no_cluster_block_and_needs_no_secret(
    tmp_path: Path, trust: dict[str, Any]
) -> None:
    config = render(
        tmp_path,
        trust,
        "single",
        without=("cluster_name", "cluster_addr", "cluster_port", "route_user")
        + ("route_password", "route_auth_timeout"),
    )
    assert "cluster {" not in config.read_text()
    assert "routes:" not in config.read_text()
    _check_with_the_server(config)


def test_a_voter_with_routes_keeps_its_cluster_block(
    tmp_path: Path, trust: dict[str, Any]
) -> None:
    text = render(tmp_path, trust, "voter", routes=ROUTES).read_text()
    assert text.count('cluster {\n  name: "tbhb"\n  host: "127.0.0.1"\n') == 1
    assert "    timeout: 2\n  }\n  routes: [\n" in text
    assert text.count("nats-route://") == len(ROUTES)
    assert "  ]\n}\njetstream {\n" in text


def test_voter_and_storage_configs_are_unchanged(
    tmp_path: Path, trust: dict[str, Any]
) -> None:
    shared = {
        "server_name": "n1",
        "client_addr": "10.0.0.5",
        "client_port": 4222,
        "cluster_addr": "10.0.0.5",
        "cluster_port": 6222,
        "routes": ["10.0.0.9:6222"],
        "route_password": "pw",
        "log_file": "/l",
        "log_size_limit": 1,
        "store_dir": "/s",
        "operator_jwt": "op",
        "system_account": "sys",
        "accounts": {"A1": "j1"},
    }
    head = (
        'server_name: "n1"\nhost: "10.0.0.5"\nport: 4222\n\n'
        "max_payload: 27262976\nmax_pending: 134217728\n\n"
        'lame_duck_duration: "2m"\nlame_duck_grace_period: "10s"\n\n'
        'log_file: "/l"\nlog_size_limit: 1\nlog_max_num: 7\n\n'
        'cluster {\n  name: "tbhb"\n  host: "10.0.0.5"\n  port: 6222\n'
        '  authorization {\n    user: "route"\n    password: "pw"\n    timeout: 2\n  }\n'
        '  routes: [\n    "nats-route://route:pw@10.0.0.9:6222"\n  ]\n}\n'
    )
    tail = (
        'operator: "op"\nsystem_account: "sys"\nresolver: MEMORY\n'
        'resolver_preload: {\n  "A1": "j1"\n}\n'
    )
    expected = {
        "voter": head + 'jetstream {\n  store_dir: "/s"\n}\n' + tail,
        "storage": head + tail,
    }
    for node_class, text in expected.items():
        config = render(tmp_path, trust, node_class, **shared)
        assert config.read_text() == text


def test_a_route_without_the_secret_fails(
    tmp_path: Path, trust: dict[str, Any]
) -> None:
    voter_dir, good_dir, bad_dir = (
        tmp_path / name for name in ("voter", "good", "bad")
    )
    for path in (voter_dir, good_dir, bad_dir):
        path.mkdir()
    cluster_port = _free_port()
    voter = render(
        voter_dir,
        trust,
        "voter",
        cluster_port=cluster_port,
        routes=[f"127.0.0.1:{_free_port()}"],
    )
    cluster = f"127.0.0.1:{cluster_port}"
    good = render(good_dir, trust, "storage", routes=[cluster])
    bad = render(bad_dir, trust, "storage", routes=[cluster], route_password="wrong")
    voter_log = voter_dir / "nats.log"
    with running(voter):
        assert wait_for(voter_log, "Starting JetStream")
        with running(good):
            assert wait_for(good_dir / "nats.log", "Route connection created")
            assert "Starting JetStream" not in (good_dir / "nats.log").read_text()
        assert "authentication error" not in voter_log.read_text()
        with running(bad):
            assert wait_for(voter_log, "authentication error")
            assert wait_for(bad_dir / "nats.log", "Authorization Violation")
