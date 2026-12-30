"""Bundle transfer and profile rotation tests for agent launch."""

import argparse
import hashlib
import io
import json
import sys
import tarfile
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import metadata, transport
from tbhbdev.agent.decisions import request
from tbhbdev.agent.launch import command, rotation, ship
from tbhbdev.agent.launch.decisions import bootstrap
from tbhbdev.agent.launch.decisions.metadata import Run
from tbhbdev.agent.model import SPIKE_ROLE, Harness, Invalid, Profile
from tbhbdev.agent.run_host import environment
from tbhbdev.agent.transport import Inputs
from tbhbdev.config import model as cm
from tbhbdev.support import ssh
from tbhbdev.testing.builders.agent import AFAKT, LINUX, paths, settings
from tbhbdev.testing.builders.driver_run import BUILD as DRIVER_BUILD
from tbhbdev.testing.builders.run_request import BUILD

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture, MockType

DIGEST = "a" * 64
SCAN = '[[rules]]\nid = "tbhb-private-canary"\n'
AFTER = 1798077660.0
SRCS = tuple(cm.ClaudeProfile(n, f"e/{n}/t") for n in ("primary", "admin", "secondary"))


def sample_run(digest: str | None = DIGEST) -> Run:
    run = Run("sample", LINUX, request.parse(BUILD), "", "owner-token")
    run.cli_sha256 = digest
    return run


@pytest.mark.parametrize(
    ("schema", "designs"),
    [(None, None), ('{"type":"object"}', '{"sample.md":"notes"}')],
)
def test_send_streams_owner_inputs_and_bundle(
    mocker: MockerFixture, schema: str | None, designs: str | None
) -> None:
    cfg, run, bundle = settings(), sample_run(), b"packed-cli-bytes"
    inputs = Inputs('{"v":2}', "brief text\n", schema, run.owner, designs=designs)
    shell = mocker.patch.object(transport, "shell", autospec=True, return_value="")
    ship.send(cfg, LINUX, run, bundle, inputs, 42.5, SCAN)

    shell.assert_called_once()
    args, kwargs = shell.call_args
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
    if designs is not None:
        expected["sample.designs.json"] = (0o600, designs.encode())
    assert contents == expected


@pytest.mark.parametrize(
    "error", [ssh.TransportError("offline"), transport.CollisionError("taken")]
)
def test_send_surfaces_transport_failure(mocker: MockerFixture, error: OSError) -> None:
    mocker.patch.object(transport, "shell", autospec=True, side_effect=error)
    inputs = Inputs("{}", "b", None, "o")
    with pytest.raises(type(error)) as caught:
        ship.send(settings(), LINUX, sample_run(), b"b", inputs, 1.0, SCAN)
    assert caught.value is error


def test_send_requires_cli_digest(mocker: MockerFixture) -> None:
    shell = mocker.patch.object(transport, "shell", autospec=True)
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
    shell.assert_not_called()


# Rotation tests live here so test_reach_budget stays at 407 files and
# test_command.py stays at its 800-line ceiling.
def _a(**kw: str | None) -> argparse.Namespace:
    d: dict[str, str | None] = {"profile": "build", "harness": None, "model": None}
    return argparse.Namespace(
        **(d | {"effort": None, "claude_profile": None, "reason": None} | kw)
    )


def _p(name: str) -> cm.LaunchProfile:
    return next(p for p in cm.DEFAULT_LAUNCH_PROFILES if p.name == name)


def test_exec_profiles_and_lru_rotation() -> None:
    cfg = settings()
    for n in cm.LAUNCH_PROFILE_NAMES:
        exp = Profile.REVIEW if n.endswith("-review") else Profile.BUILD
        assert rotation.exec_profile_for(cfg, n) is exp
    assert rotation.exec_profile_for(cfg, "review") is Profile.REVIEW
    assert rotation.exec_profile_for(cfg, "scratch") is Profile.SCRATCH
    with pytest.raises(Invalid, match="unknown profile"):
        rotation.exec_profile_for(cfg, "missing")
    build, st = _p("build"), dict[str, dict[str, float]]()
    got: list[tuple[Harness, str | None]] = []
    for i in range(6):
        now = AFTER - 10 + i
        c = rotation.choose(build, st, claude_sources=SRCS, args=_a(), now=now)
        got.append((c.harness, c.claude_profile))
        assert (c.effort, c.overrides) == ("high", ())
        assert c.provider is not None
        st.setdefault("profile:build", {})[c.provider] = now
        if c.claude_profile:
            st.setdefault("claude_accounts", {})[c.claude_profile] = now
    cl, cx, ag = Harness.CLAUDE, Harness.CODEX, Harness.AGY
    pair = [(cl, "primary"), (cx, None), (ag, None)]
    assert got == [*pair, (cl, "admin"), (cx, None), (ag, None)]
    later = rotation.choose(build, st, claude_sources=SRCS, args=_a(), now=AFTER)
    assert (later.claude_profile, later.reason) == ("secondary", "profile build")
    ss = {"claude_accounts": {"primary": 99.0, "admin": 1.0, "secondary": 1.0}}
    for n, m in (
        ("security", "claude-opus-5-6"),
        ("security-review", "claude-opus-5-6"),
        ("security-build", "claude-sonnet-5-6"),
    ):
        c = rotation.choose(_p(n), ss, claude_sources=SRCS, args=_a(), now=AFTER)
        assert (c.harness, c.model, c.claude_profile) == (cl, m, "primary")


def test_overrides_security_pin_and_errors(isolated_home: Path) -> None:
    assert isolated_home.is_dir()
    b, s, ch = _p("build"), _p("security"), rotation.choose
    ov = _a(model="claude-x", effort="low", claude_profile="admin")
    m = ch(b, {}, claude_sources=SRCS, args=ov, now=AFTER)
    assert (m.harness, m.effort) == (Harness.CLAUDE, "low")
    assert (m.overrides, m.reason) == (("model", "effort", "claude_source"), None)
    agy = ch(b, {}, claude_sources=SRCS, args=_a(harness="agy"), now=AFTER)
    assert agy.model == "gemini-helium-high"
    ac = ch(b, {}, claude_sources=SRCS, args=_a(claude_profile="admin"), now=AFTER)
    assert (ac.claude_profile, ac.reason) == ("admin", None)
    ok = ch(s, {}, claude_sources=SRCS, args=_a(harness="claude"), now=AFTER)
    assert ok.claude_profile == "primary"
    for kw in ({"harness": "codex"}, {"model": "gpt-6.2-sol"}, {"claude_profile": "a"}):
        with pytest.raises(Invalid, match="pinned to claude/claude-opus-5-6"):
            ch(s, {}, claude_sources=SRCS, args=_a(**kw), now=AFTER)
    one = replace(b, models=b.models[:1])
    with pytest.raises(Invalid, match="no codex model"):
        ch(one, {}, claude_sources=SRCS, args=_a(harness="codex"), now=AFTER)
    with pytest.raises(Invalid, match="no Claude capacity source"):
        ch(s, {}, claude_sources=SRCS[1:], args=_a(), now=AFTER)
    cfg = replace(settings(), launch_profiles=(one,))
    assert rotation.select(cfg, "build", _a(model="gpt-x")).provider is None
    assert "profile:build" not in json.loads(rotation.state_path().read_text())
    cfg = settings()
    assert rotation.select(cfg, "build", _a()).harness is Harness.CLAUDE
    assert rotation.select(cfg, "build", _a()).harness is Harness.CODEX
    assert "profile:build" in json.loads(rotation.state_path().read_text())
    for raw, match in (("{bad", "launch-rotation.json"), ("[]", "expected JSON")):
        rotation.state_path().write_text(raw)
        with pytest.raises(Invalid, match=match):
            rotation.select(cfg, "build", _a())
    rotation.state_path().unlink()
    with pytest.raises(Invalid, match="--model and --effort are required"):
        rotation.select(cfg, "review", _a())
    tgt = _a()
    sel = rotation.select(cfg, "review", _a(model="claude-x", effort="low"))
    rotation.apply(tgt, Profile.REVIEW, sel)
    assert (tgt.profile, tgt.harness, tgt.model) == ("review", "claude", "claude-x")


@pytest.mark.parametrize(
    "extra",
    [["--expect-commit"], ["--role", "ci_fix"], []],
    ids=["commit", "role", "ok"],
)
def test_prepare_run_makes_a_spike_run_without_a_commit(
    isolated_home: Path, mocker: MockerFixture, extra: list[str]
) -> None:
    assert isolated_home.is_dir()
    mocker.patch.object(
        command.driver_launch,
        "prepare",
        autospec=True,
        return_value=Run("r1", LINUX, DRIVER_BUILD, "today", "owner"),
    )
    base = ["--host", LINUX.name, "--repo", "o/r", "--profile", "spike", *extra]
    args = command.build_parser("p").parse_args([*base, "r1", "b.md"])
    if extra:
        with pytest.raises(Invalid, match="a spike takes neither"):
            command.prepare_run(settings(), args)
        return
    command.prepare_run(settings(), args)
    assert (args.expect_commit, args.role) == (False, SPIKE_ROLE)


def test_a_launch_onto_the_host_for_afakt_is_refused_before_anything_starts(
    isolated_home: Path, mocker: MockerFixture
) -> None:
    assert isolated_home.is_dir()
    host = replace(LINUX, afakt=AFAKT)
    mocker.patch.object(
        command.settings,
        "load",
        autospec=True,
        return_value=replace(settings(), hosts=(host,)),
    )
    call = mocker.patch.object(transport, "call_bytes", autospec=True)
    options = ["--host", LINUX.name, "--repo", "o/r", "--profile", "build"]
    with pytest.raises(Invalid, match="'example-linux' is for runs in afakt"):
        command.main([*options, "r1", "b.md"], "p")
    call.assert_not_called()
    assert not metadata.metadata_path("r1").exists()
    assert not rotation.state_path().exists()


def test_prepare_run_refuses_the_spike_role_on_another_profile(
    isolated_home: Path,
) -> None:
    assert isolated_home.is_dir()
    base = ["--host", LINUX.name, "--repo", "o/r", "--profile", "build"]
    args = command.build_parser("p").parse_args(
        [*base, "--role", "spike", "r1", "b.md"]
    )
    with pytest.raises(Invalid, match="applies to the spike profile only"):
        command.prepare_run(settings(), args)


def test_prepare_run_rotates_and_guards_steer(
    isolated_home: Path, mocker: MockerFixture
) -> None:
    assert isolated_home.is_dir()
    base = ["--host", LINUX.name, "--repo", "o/r", "--profile", "build", "r1", "b.md"]
    fake = Run("r1", LINUX, DRIVER_BUILD, "today", "owner")
    mocker.patch.object(
        command.driver_launch, "prepare", autospec=True, return_value=fake
    )
    steer = command.build_parser("p").parse_args([*base[:6], "--steer", *base[6:]])
    with pytest.raises(Invalid, match="exec --steer requires a Codex build"):
        command.prepare_run(settings(), steer)
    assert not rotation.state_path().exists()
    args = command.build_parser("p").parse_args(base)
    run = command.prepare_run(settings(), args)
    assert (run.launch_profile, run.overrides) == ("build", ())
    assert (args.harness, args.model) == ("claude", "claude-sonnet-5-6")
    args2 = command.build_parser("p").parse_args(base)
    command.prepare_run(settings(), args2)
    assert (args2.harness, args2.model) == ("codex", "gpt-6.2-sol")


REPO = "example-org/example-repo"


@pytest.fixture(autouse=True)
def no_inherited_exemption(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("PR_SIZE_EXEMPT", raising=False)


def launch_reading(
    mocker: MockerFixture, folder: Path, read: tuple[str, str], *options: str
) -> tuple[transport.Inputs, MockType]:
    """Launch with READ as GitHub's answer for PR_SIZE_EXEMPT.

    Returns what shipped, and the double of the read.
    """
    brief = folder / "brief.md"
    brief.write_text("Carry out the example.\n")
    bundle = (b"cli", "a" * 40, "b" * 64)
    for target, name, result in (
        (command.cli_bundle, "installed", bundle),
        (transport, "shell", "0.5 4 33554432 16777216 100 0 - -"),
        (transport, "call", ""),
        (command.startup, "poll_launch", 0),
    ):
        mocker.patch.object(target, name, autospec=True, return_value=result)
    mocker.patch.object(command.settings, "load", autospec=True, side_effect=settings)
    asked = mocker.patch.object(
        command, "actions_variable", autospec=True, return_value=read
    )
    sent = mocker.patch.object(ship, "send", autospec=True)
    # A review of a full commit hash needs no scan config and no ref lookup.
    argv = [
        *("--host", LINUX.name, "--profile", "review", "--ref", "c" * 40),
        *("--model", "example-model", "--effort", "high", *options),
        *("sample", str(brief)),
    ]
    assert command.main(argv, "tbhbdev agent launch") == 0
    shipped: object = sent.call_args.args[4]
    assert isinstance(shipped, transport.Inputs)
    return shipped, asked


def run_environment(shipped: transport.Inputs) -> dict[str, str]:
    """The environment that the run host builds from SHIPPED."""
    sent = request.parse(json.loads(shipped.request))
    files = paths("agent")
    return environment.build(settings(), LINUX, sent, files, "/example/bin").env


@pytest.mark.usefixtures("isolated_home")
@pytest.mark.parametrize(
    "options",
    [
        ("--repo", REPO, "--harness", "codex"),
        (
            *("--repo", REPO, "--harness", "claude"),
            *("--claude-source", "primary", "--reason", "example"),
        ),
        ("--repo", REPO, "--harness", "agy", "--allow-non-gemini"),
    ],
)
def test_launch_hands_the_repository_exemption_to_the_run(
    mocker: MockerFixture, tmp_path: Path, options: tuple[str, ...]
) -> None:
    shipped, asked = launch_reading(mocker, tmp_path, ("api/**:docs/**", ""), *options)
    asked.assert_called_once_with(REPO, "PR_SIZE_EXEMPT")
    assert run_environment(shipped)["PR_SIZE_EXEMPT"] == "api/**:docs/**"


@pytest.mark.usefixtures("isolated_home")
@pytest.mark.parametrize(
    ("why", "reported"),
    [
        ("", False),
        ("variable PR_SIZE_EXEMPT was not found", False),
        ("HTTP 403: not accessible", True),
        ("gh not found", True),
    ],
)
def test_launch_without_an_exemption_leaves_the_environment_alone(
    mocker: MockerFixture,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    why: str,
    *,
    reported: bool,
) -> None:
    shipped, asked = launch_reading(mocker, tmp_path, ("", why), "--repo", REPO)
    asked.assert_called_once_with(REPO, "PR_SIZE_EXEMPT")
    assert "size_exempt" not in json.loads(shipped.request)
    assert "PR_SIZE_EXEMPT" not in run_environment(shipped)
    lines = capsys.readouterr().err.splitlines()
    said = [line for line in lines if "PR_SIZE_EXEMPT" in line]
    assert said == ([f"no exemption from PR_SIZE_EXEMPT: {why}"] if reported else [])


@pytest.mark.usefixtures("isolated_home")
def test_an_exemption_in_the_launch_environment_wins_without_a_read(
    mocker: MockerFixture, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PR_SIZE_EXEMPT", "docs/**")
    shipped, asked = launch_reading(
        mocker, tmp_path, ("api/**", ""), "--repo", REPO, "--harness", "codex"
    )
    asked.assert_not_called()
    assert run_environment(shipped)["PR_SIZE_EXEMPT"] == "docs/**"
