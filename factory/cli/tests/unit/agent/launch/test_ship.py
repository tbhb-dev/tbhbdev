"""Bundle transfer streams owner, inputs, and the CLI archive."""

import hashlib
import io
import sys
import tarfile
from typing import TYPE_CHECKING

import pytest
from agent_example import LINUX, settings
from unit.agent.decisions.test_request import BUILD

from tbhbdev.agent import transport
from tbhbdev.agent.decisions import request
from tbhbdev.agent.driver.decisions.metadata import Run
from tbhbdev.agent.launch import ship
from tbhbdev.agent.launch.decisions import bootstrap
from tbhbdev.agent.model import Invalid
from tbhbdev.agent.transport import Inputs
from tbhbdev.support import ssh

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

DIGEST = "a" * 64
SCAN = '[[rules]]\nid = "tbhb-private-canary"\n'


def sample_run(digest: str | None = DIGEST) -> Run:
    run = Run("sample", LINUX, request.parse(BUILD), "", "owner-token")
    run.cli_sha256 = digest
    return run


@pytest.mark.parametrize("schema", [None, '{"type":"object"}'])
def test_send_streams_owner_inputs_and_bundle(
    mocker: MockerFixture, schema: str | None
) -> None:
    cfg, run, bundle = settings(), sample_run(), b"packed-cli-bytes"
    inputs = Inputs('{"v":2}', "brief text\n", schema, run.owner)
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def fake_shell(*args: object, **kwargs: object) -> str:
        calls.append((args, kwargs))
        return ""

    mocker.patch.object(transport, "shell", autospec=True, side_effect=fake_shell)
    ship.send(cfg, LINUX, run, bundle, inputs, 42.5, SCAN)

    assert len(calls) == 1
    args, kwargs = calls[0]
    py = f"{sys.version_info.major}.{sys.version_info.minor}"
    scan_sha256 = hashlib.sha256(SCAN.encode()).hexdigest()
    script = bootstrap.receive(
        "sample", cfg.sockets_dir, DIGEST, py, scan_sha256=scan_sha256
    )
    assert args[:3] == (cfg, LINUX, script)
    assert kwargs == {"timeout": 42.5}
    assert isinstance(args[3], transport.Stdin)
    owner_line, raw = args[3].encode().split(b"\n", 1)
    assert owner_line == b"owner-token"
    with tarfile.open(fileobj=io.BytesIO(raw)) as archive:
        contents = {
            info.name: (info.mode, handle.read())
            for info in archive.getmembers()
            if (handle := archive.extractfile(info)) is not None
        }
    expected = {
        "sample.request.json": (0o600, b'{"v":2}'),
        "sample.prompt": (0o600, b"brief text\n"),
        "sample.scan.toml": (0o600, SCAN.encode()),
        "sample.cli.tar": (0o600, bundle),
    }
    if schema is not None:
        expected["sample.schema.json"] = (0o600, schema.encode())
    assert contents == expected


@pytest.mark.parametrize(
    "error", [ssh.TransportError("offline"), transport.CollisionError("taken")]
)
def test_send_surfaces_transport_failure(mocker: MockerFixture, error: OSError) -> None:
    def fail(*_a: object, **_kw: object) -> str:
        raise error

    mocker.patch.object(transport, "shell", autospec=True, side_effect=fail)
    inputs = Inputs("{}", "b", None, "o")
    with pytest.raises(type(error)) as caught:
        ship.send(settings(), LINUX, sample_run(), b"b", inputs, 1.0, SCAN)
    assert caught.value is error


def test_send_requires_cli_digest(mocker: MockerFixture) -> None:
    def forbid(*_a: object, **_kw: object) -> str:
        raise AssertionError

    mocker.patch.object(transport, "shell", autospec=True, side_effect=forbid)
    with pytest.raises(Invalid, match="cli_sha256"):
        ship.send(
            settings(),
            LINUX,
            sample_run(None),
            b"b",
            Inputs("{}", "b", None, "o"),
            1.0,
            SCAN,
        )
