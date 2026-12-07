"""Bundle transfer streams owner, inputs, and the CLI archive."""

import hashlib
import io
import json
import subprocess
import sys
import tarfile
import zipfile
from contextlib import redirect_stdout
from typing import TYPE_CHECKING
from unittest.mock import Mock

import pytest
from agent_example import LINUX, settings
from agent_host_example import make_run
from unit.agent.decisions.test_request import BUILD

from tbhbdev import secrets, userconfig
from tbhbdev.agent import cli_bundle, transport
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.decisions import request
from tbhbdev.agent.driver import startup
from tbhbdev.agent.driver.decisions.metadata import Run
from tbhbdev.agent.go_sections import SNAPSHOT
from tbhbdev.agent.launch import command, ship
from tbhbdev.agent.launch.decisions import bootstrap
from tbhbdev.agent.model import Invalid
from tbhbdev.agent.run_host.execution import prepare_brief
from tbhbdev.agent.transport import Inputs
from tbhbdev.pr_loop_review_brief import main as render_review
from tbhbdev.support import gh_command

if TYPE_CHECKING:
    from pathlib import Path

DIGEST = "a" * 64
SCAN = '[[rules]]\nid = "tbhb-private-canary"\n'


def sample_run(digest: str | None = DIGEST) -> Run:
    run = Run("sample", LINUX, request.parse(BUILD), "", "owner-token")
    run.cli_sha256 = digest
    return run


@pytest.mark.parametrize("schema", [None, '{"type":"object"}'])
def test_send_streams_owner_inputs_and_bundle(
    monkeypatch: pytest.MonkeyPatch, schema: str | None
) -> None:
    cfg, run, bundle = settings(), sample_run(), b"packed-cli-bytes"
    inputs = Inputs('{"v":2}', "brief text\n", schema, run.owner)
    calls: list[tuple[tuple[object, ...], dict[str, object]]] = []

    def fake_shell(*args: object, **kwargs: object) -> str:
        calls.append((args, kwargs))
        return ""

    monkeypatch.setattr(transport, "shell", fake_shell)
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
    "error", [transport.TransportError("offline"), transport.CollisionError("taken")]
)
def test_send_surfaces_transport_failure(
    monkeypatch: pytest.MonkeyPatch, error: OSError
) -> None:
    def fail(*_a: object, **_kw: object) -> str:
        raise error

    monkeypatch.setattr(transport, "shell", fail)
    inputs = Inputs("{}", "b", None, "o")
    with pytest.raises(type(error)) as caught:
        ship.send(settings(), LINUX, sample_run(), b"b", inputs, 1.0, SCAN)
    assert caught.value is error


def test_send_requires_cli_digest(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbid(*_a: object, **_kw: object) -> str:
        raise AssertionError

    monkeypatch.setattr(transport, "shell", forbid)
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


PROG = "tbhbdev agent launch"
REPO = "tbhb-dev/tbhbdev"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
BUNDLE_DIGEST = "b" * 64
QUIET = "0.5 4 33554432 16777216 100 0 - -"
SCAN_TEXT = '[[rules]]\nid = "tbhb-private-canary"\n'


def launch_argv(prompt: Path, *extra: str) -> list[str]:
    base = ("--host", LINUX.name, "--repo", REPO)
    opts = ("--model", "example-model", "--effort", "high", "--profile", "review")
    return [*base, *opts, *extra, "sample", str(prompt)]


def noop(*_args: object, **_kwargs: object) -> str:
    return ""


def quiet(*_args: object, **_kwargs: object) -> str:
    return QUIET


def scan_text(*_args: object, **_kwargs: object) -> str:
    return SCAN_TEXT


def zero(*_args: object, **_kwargs: object) -> int:
    return 0


@pytest.fixture
def prompt_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> Path:
    assert isolated_home.is_dir()
    path = tmp_path / "brief.md"
    monkeypatch.setattr(secrets, "read", scan_text)
    monkeypatch.setattr(agent_settings, "load", settings)
    monkeypatch.setattr(
        cli_bundle, "installed", lambda: (b"bundle", COMMIT, BUNDLE_DIGEST)
    )
    config = userconfig.path()
    config.parent.mkdir(parents=True)
    config.write_text("[scan]\nconfig = 'vault/item/scan'\n")
    monkeypatch.setattr(transport, "shell", quiet)
    return path


def ship_brief(
    prompt_file: Path, monkeypatch: pytest.MonkeyPatch, text: str, *args: str
) -> Inputs:
    prompt_file.write_text(text)
    send = Mock()
    monkeypatch.setattr(ship, "send", send)
    monkeypatch.setattr(transport, "call", noop)
    monkeypatch.setattr(startup, "poll_launch", zero)
    assert command.main(launch_argv(prompt_file, "--ref", COMMIT, *args), PROG) == 0
    send.assert_called_once()
    inputs: object = send.call_args.args[4]
    assert isinstance(inputs, Inputs)
    assert inputs.prompt == text
    return inputs


NUMBER = 7
BASE = "a" * 40
PRIOR = "c" * 40
STALE = "d" * 40
MARKER = "<!-- template: review-round.v3 v3 -->\n"
REPORT = "| tbhbdev.review | 3 | {4} | $head |\n"


def report_zip() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr("design-report.md", REPORT)
    return out.getvalue()


def workflow_run(run_id: int, base: str, head: str, author: str) -> dict[str, object]:
    return {
        "id": run_id,
        "event": "pull_request",
        "head_sha": head,
        "repository": {"full_name": REPO},
        "pull_requests": [{"number": NUMBER, "base": {"sha": base}}],
        "actor": {"login": author},
    }


@pytest.fixture
def artifact(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> bool:
    case = request.param
    matching = case in {"operator", "agent"}
    root = f"repos/{REPO}"
    author = "tbhb" if case == "operator" else "tbhb-agent"
    runs = [
        workflow_run(8, STALE, COMMIT, author),
        workflow_run(9, BASE, STALE, author),
    ]
    if case != "stale":
        runs.append(workflow_run(10, BASE, COMMIT, author))
    artifacts = [{"id": 11, "name": "design-report", "expired": True}]
    if case not in {"missing", "stale"}:
        artifacts.append({"id": 12, "name": "design-report", "expired": False})
    responses = {
        f"{root}/actions/workflows/ci.yml/runs?event=pull_request&head_sha={COMMIT}": (
            json.dumps({"workflow_runs": runs}).encode()
        ),
        f"{root}/actions/runs/10/artifacts?name=design-report": (
            json.dumps({"artifacts": artifacts}).encode()
        ),
    }
    if matching or case == "unreadable":
        responses[f"{root}/actions/artifacts/12/zip"] = (
            report_zip() if matching else b"invalid ZIP"
        )

    def github(argv: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        assert argv[:-1] == ["gh", "api", "--hostname", "github.com", "--method", "GET"]
        assert argv[-1] in responses, f"Unexpected CI artifact request: {argv[-1]}"
        return subprocess.CompletedProcess(argv, 0, stdout=responses[argv[-1]])

    monkeypatch.setattr(gh_command, "run", github)
    return matching


@pytest.mark.parametrize("go", [False, True], ids=["generic", "go"])
@pytest.mark.parametrize("round_number", [1, 2], ids=["initial", "delta"])
@pytest.mark.parametrize(
    "artifact", ["operator", "agent", "stale", "missing", "unreadable"], indirect=True
)
def test_delivered_review_brief(
    prompt_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    round_number: int,
    *,
    go: bool,
    artifact: bool,
) -> None:
    argv = [
        str(NUMBER),
        "--repo",
        REPO,
        "--base-ref",
        "main",
        "--base-commit",
        BASE,
        "--head",
        COMMIT,
        "--round",
        str(round_number),
    ]
    if round_number == 2:
        argv.extend(("--previous-head", PRIOR))
    with redirect_stdout(io.StringIO()) as output:
        assert render_review(argv, "tbhbdev review brief") == 0
    brief = output.getvalue()
    assert brief.startswith(f"{MARKER}# Review tbhbdev#{NUMBER}")

    launch_args = ()
    workspace = prompt_file.parent
    if go:
        launch_args = (
            "--attr",
            "tbhb.brief.go-sections=true",
            "--attr",
            f"tbhb.brief.go-base={BASE}",
        )
        snapshot = workspace / SNAPSHOT
        snapshot.parent.mkdir()
        snapshot.write_text("example.go\0\0example.go\0")
    inputs = ship_brief(prompt_file, monkeypatch, brief, *launch_args)
    run = make_run(workspace, **json.loads(inputs.request))
    prepare_brief(run, workspace, inputs.prompt, preflight_only=False)
    delivered = run.files.path("prompt").read_text()

    assert delivered.count(MARKER) == 1
    assert delivered.count("## Go review\n") == int(go)
    assert (f"`git diff {PRIOR} {COMMIT}`" in delivered) is (round_number == 2)
    assert delivered.count(f"Design report for {COMMIT}:\n{REPORT}") == int(artifact)
    assert delivered.count(REPORT) == int(artifact)
    assert delivered.count(f"No design report is available for {COMMIT}.\n") == int(
        not artifact
    )
