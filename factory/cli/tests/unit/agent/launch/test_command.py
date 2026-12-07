"""The launch entry point packs, saves, ships, starts, and polls."""

import dataclasses
import hashlib
import http.client
import io
import json
import shlex
import socket
import time
import urllib.parse
import zipfile
from importlib import metadata as pkg
from typing import TYPE_CHECKING, NoReturn
from unittest.mock import Mock

import pytest
from agent_example import LINUX, settings

from tbhbdev import secrets, telemetry, userconfig
from tbhbdev.agent import cli_bundle, transport
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.decisions import limits
from tbhbdev.agent.driver import (
    design_report,
    launch,
    metadata,
    startup,
    version_heal,
)
from tbhbdev.agent.launch import command, ship, usage
from tbhbdev.agent.launch.decisions import bootstrap
from tbhbdev.agent.model import Invalid
from tbhbdev.review import review_prompt

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from tbhbdev.agent.driver.decisions.metadata import Run

PROG = "tbhbdev agent launch"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
DIGEST = "b" * 64
BUNDLE = b"packed-cli-archive"
QUIET = "0.5 4 33554432 16777216 100 0 - -"
BUSY = "9 4 33554432 16777216 100 0 0.75 -\n3 1"
SCAN_TEXT = '[[rules]]\nid = "tbhb-private-canary"\n\n[[rules]]\nid = "other"\n'
READING = limits.AdmissionReading(9.0, 4, 16_777_216, 0.75, 1, 3)


def launch_argv(prompt: Path, *extra: str, profile: str = "build") -> list[str]:
    base = ("--host", LINUX.name, "--repo", "example-org/example-repo")
    opts = ("--model", "example-model", "--effort", "high", "--profile", profile)
    return [*base, *opts, *extra, "sample", str(prompt)]


def scratch_argv(prompt: Path, *extra: str) -> list[str]:
    opts = ("--model", "example-model", "--effort", "high", "--profile", "scratch")
    return ["--host", LINUX.name, *opts, *extra, "sample", str(prompt)]


def raising(error: Exception) -> Callable[..., NoReturn]:
    def fail(*_args: object, **_kwargs: object) -> NoReturn:
        raise error

    return fail


def forbid(*_args: object, **_kwargs: object) -> NoReturn:
    raise AssertionError


def noop(*_args: object, **_kwargs: object) -> str:
    return ""


def zero(*_args: object, **_kwargs: object) -> int:
    return 0


def scan_text(_reference: str, **_kwargs: object) -> str:
    return SCAN_TEXT


def quiet(*_args: object, **_kwargs: object) -> str:
    return QUIET


@pytest.fixture
def brief(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_home: Path) -> Path:
    assert isolated_home.is_dir()
    path = tmp_path / "brief.md"
    path.write_text("Carry out the example.\n")
    monkeypatch.setattr(agent_settings, "load", settings)
    monkeypatch.setattr(cli_bundle, "installed", lambda: (BUNDLE, COMMIT, DIGEST))
    monkeypatch.setattr(transport, "shell", quiet)
    config = userconfig.path()
    config.parent.mkdir(parents=True)
    config.write_text('[scan]\nconfig = "vault/item/scan"\n')
    monkeypatch.setattr(secrets, "read", scan_text)
    return path


def test_main_without_host_refuses(
    brief: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ship, "send", forbid)
    monkeypatch.setattr(transport, "call", forbid)
    with pytest.raises(Invalid, match="--host"):
        command.main(launch_argv(brief)[2:], PROG)
    assert not metadata.metadata_path("sample").exists()
    assert command.main(["--help"], PROG) == 0


@pytest.mark.parametrize("name", ["prepare-EXAMPLE-MACOS", "prepare-EXAMPLEHOST01"])
def test_host_name_in_run_name_refuses_before_saving_or_shipping(
    brief: Path, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    monkeypatch.setattr(socket, "gethostname", lambda: "examplehost01.example.test")
    monkeypatch.setattr(ship, "send", forbid)
    monkeypatch.setattr(transport, "call", forbid)
    argv = launch_argv(brief)
    argv[-2] = name
    with pytest.raises(Invalid, match="run name contains a host name"):
        command.main(argv, PROG)
    assert not metadata.metadata_path(name).exists()


def test_host_name_in_start_ref_refuses_before_saving_or_shipping(
    brief: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(socket, "gethostname", lambda: "examplehost01.example.test")
    monkeypatch.setattr(ship, "send", forbid)
    monkeypatch.setattr(transport, "call", forbid)
    argv = launch_argv(brief, "--start-ref", "refs/heads/agent/topic-EXAMPLEHOST01")
    with pytest.raises(Invalid, match="start ref contains a host name"):
        command.main(argv, PROG)
    assert not metadata.metadata_path("sample").exists()


@pytest.mark.parametrize(
    "error",
    [Invalid("bad commit"), OSError("unreadable"), pkg.PackageNotFoundError("tbhbdev")],
)
def test_pack_failure_refuses_before_saving_or_shipping(
    brief: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    monkeypatch.setattr(cli_bundle, "installed", raising(error))
    monkeypatch.setattr(ship, "send", forbid)
    monkeypatch.setattr(transport, "call", forbid)
    with pytest.raises(Invalid, match=str(error)):
        command.main(launch_argv(brief), PROG)
    assert not metadata.metadata_path("sample").exists()


@pytest.mark.parametrize(
    ("extra", "harness"),
    [
        (("--model", "claude-sonnet-5-5", "--reason", "example"), "claude"),
        (
            ("--model", "claude-sonnet-5-5", "--harness", "claude", "--reason", "x"),
            "claude",
        ),
        (("--model", "gpt-5-codex"), "codex"),
    ],
)
def test_launch_resolves_the_harness_from_the_model(
    brief: Path, monkeypatch: pytest.MonkeyPatch, extra: tuple[str, ...], harness: str
) -> None:
    shipped: list[str] = []

    def fake_send(_cfg: object, _host: object, run: Run, *_rest: object) -> None:
        shipped.append(run.request.harness.value)

    monkeypatch.setattr(ship, "send", fake_send)
    monkeypatch.setattr(transport, "call", noop)
    monkeypatch.setattr(startup, "poll_launch", zero)
    assert command.main(launch_argv(brief, *extra), PROG) == 0
    assert shipped == [harness]


def test_launch_refuses_codex_for_a_claude_model_before_host_work(
    brief: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transport, "shell", forbid)
    monkeypatch.setattr(ship, "send", forbid)
    monkeypatch.setattr(transport, "call", forbid)
    argv = launch_argv(brief, "--model", "claude-sonnet-5-5", "--harness", "codex")
    with pytest.raises(Invalid, match=r"claude-sonnet-5-5.*Claude"):
        command.main(argv, PROG)
    assert not metadata.metadata_path("sample").exists()


def test_successful_launch_saves_ships_starts_and_polls_in_order(
    brief: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg, real_save = settings(), metadata.save
    events: list[str] = []
    recorded: dict[str, tuple[object, ...]] = {}

    def fake_save(run: Run) -> None:
        assert (run.cli_commit, run.cli_sha256) == (COMMIT, DIGEST)
        events.append("save")
        real_save(run)

    def fake_send(*args: object) -> None:
        recorded["ship"] = (*args, metadata.metadata_path("sample").exists())
        events.append("ship")

    def fake_call(*args: object, **_kwargs: object) -> str:
        recorded["start"] = args
        events.append("start")
        return ""

    def fake_poll(*_args: object) -> int:
        events.append("poll")
        return 0

    monkeypatch.setattr(agent_settings, "load", lambda: cfg)
    monkeypatch.setattr(metadata, "save", fake_save)
    monkeypatch.setattr(ship, "send", fake_send)
    monkeypatch.setattr(transport, "call", fake_call)
    monkeypatch.setattr(startup, "poll_launch", fake_poll)

    assert command.main(launch_argv(brief), PROG) == 0
    assert events == ["save", "ship", "start", "poll"]
    record = json.loads(metadata.metadata_path("sample").read_text())
    assert (record["cli_commit"], record["cli_sha256"]) == (COMMIT, DIGEST)
    got_cfg, got_host, _run, got_bundle, got_inputs, got_t, got_scan, existed = (
        recorded["ship"]
    )
    assert (got_cfg, got_host, got_bundle, existed) == (cfg, LINUX, BUNDLE, True)
    assert got_scan == SCAN_TEXT
    assert isinstance(got_t, float)
    assert got_t > 0
    assert isinstance(got_inputs, transport.Inputs)
    assert got_inputs.schema is None
    got_cmd = recorded["start"][2]
    assert isinstance(got_cmd, tuple)
    script: object = got_cmd[2]
    assert isinstance(script, str)
    tokens = shlex.split(script.splitlines()[-1])
    assert tokens[tokens.index("--cli-sha256") + 1] == DIGEST
    owner = transport.Stdin(metadata.load(cfg, "sample").owner)
    scan_sha256 = hashlib.sha256(SCAN_TEXT.encode()).hexdigest()
    start = bootstrap.start(
        "sample", cfg.sockets_dir, LINUX.name, (DIGEST, scan_sha256)
    )
    assert recorded["start"] == (cfg, LINUX, start, owner)


def test_attr_flags_reach_the_launch_record_and_the_shipped_request(
    brief: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shipped: list[transport.Inputs] = []

    def capture(*args: object) -> None:
        assert isinstance(args[4], transport.Inputs)
        shipped.append(args[4])

    monkeypatch.setattr(ship, "send", capture)
    monkeypatch.setattr(transport, "call", noop)
    monkeypatch.setattr(startup, "poll_launch", zero)
    argv = launch_argv(
        brief,
        "--attr",
        "tbhb.brief.template=ci-fix",
        "--attr",
        "tbhb.run.loop=7",
    )
    assert command.main(argv, PROG) == 0
    expected = {
        "tbhb.brief.template": "ci-fix",
        "tbhb.run.loop": "7",
        "tbhb.brief.name": "brief",
    }
    record = json.loads(metadata.metadata_path("sample").read_text())
    assert record["attributes"] == expected
    assert json.loads(shipped[0].request)["attributes"] == expected
    loaded = metadata.load(settings(), "sample")
    assert loaded.request.attributes == tuple(expected.items())


def test_scratch_launch_ships_a_request_without_a_repo_or_commit(
    brief: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shipped: list[transport.Inputs] = []

    def capture(*args: object) -> None:
        assert isinstance(args[4], transport.Inputs)
        shipped.append(args[4])

    monkeypatch.setattr(ship, "send", capture)
    monkeypatch.setattr(transport, "call", noop)
    monkeypatch.setattr(startup, "poll_launch", zero)
    monkeypatch.setattr(launch, "listing", forbid)
    assert command.main(scratch_argv(brief), PROG) == 0
    sent = json.loads(shipped[0].request)
    assert (sent["profile"], sent["repo"], sent["commit"]) == ("scratch", "", None)
    assert (sent["expect_commit"], sent["fetch_refs"]) == (False, [])


def test_launch_stores_job_kind_from_flag(
    brief: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    shipped: list[transport.Inputs] = []

    def capture(*args: object) -> None:
        assert isinstance(args[4], transport.Inputs)
        shipped.append(args[4])

    monkeypatch.setattr(ship, "send", capture)
    monkeypatch.setattr(transport, "call", noop)
    monkeypatch.setattr(startup, "poll_launch", zero)
    monkeypatch.setattr(launch, "listing", forbid)
    assert command.main(scratch_argv(brief, "--job-kind", "mech-fix"), PROG) == 0
    sent = json.loads(shipped[0].request)
    assert sent["job_kind"] == "mech-fix"
    assert metadata.load(settings(), "sample").request.job_kind == "mech-fix"


@pytest.mark.parametrize("flag", ["--repo", "--ref", "--fetch-ref"])
def test_scratch_launch_refuses_a_repository_option(
    brief: Path, monkeypatch: pytest.MonkeyPatch, flag: str
) -> None:
    monkeypatch.setattr(ship, "send", forbid)
    with pytest.raises(Invalid, match="a scratch run takes no repository option"):
        command.main(scratch_argv(brief, flag, "example-org/example-repo"), PROG)
    assert not metadata.metadata_path("sample").exists()


def test_a_repository_launch_without_repo_refuses(
    brief: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ship, "send", forbid)
    argv = scratch_argv(brief)
    argv[argv.index("scratch")] = "build"
    with pytest.raises(Invalid, match="--repo is required"):
        command.main(argv, PROG)


@pytest.mark.parametrize(
    ("attr", "match"),
    [
        ("tbhb.other.key=x", "tbhb.brief"),
        ("service.name=x", "tbhb.brief"),
        ("tbhb.brief.template", "KEY=VALUE"),
        ("tbhb.brief.template=a,b=c", "value"),
    ],
)
def test_attr_outside_the_allowed_keys_refuses_before_saving(
    brief: Path, monkeypatch: pytest.MonkeyPatch, attr: str, match: str
) -> None:
    monkeypatch.setattr(ship, "send", forbid)
    monkeypatch.setattr(transport, "call", forbid)
    with pytest.raises(Invalid, match=match):
        command.main(launch_argv(brief, "--attr", attr), PROG)
    assert not metadata.metadata_path("sample").exists()


def test_launch_passes_schema_warnings_and_review_commit(
    brief: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    brief.write_text("Work on a branch named other-branch.\n")
    schema = tmp_path / "schema.json"
    schema.write_text('{"type":"object"}')
    shipped: list[transport.Inputs] = []

    def capture(*args: object) -> None:
        assert isinstance(args[4], transport.Inputs)
        shipped.append(args[4])

    monkeypatch.setattr(ship, "send", capture)
    monkeypatch.setattr(transport, "call", noop)
    monkeypatch.setattr(startup, "poll_launch", zero)
    argv = launch_argv(
        brief, "--ref", COMMIT, "--schema", str(schema), profile="review"
    )
    assert command.main(argv, PROG) == 0
    assert "warning:" in capsys.readouterr().err
    assert shipped[0].schema == '{"type":"object"}'
    assert json.loads(shipped[0].request)["commit"] == COMMIT


@pytest.mark.parametrize(
    ("extra", "asked", "listed"),
    [
        (("--ref", "topic"), "topic", f"{COMMIT} refs/heads/topic\n"),
        (
            ("--ref", "v1"),
            "v1",
            f"{'b' * 40} refs/tags/v1\n{COMMIT} refs/tags/v1^{{}}\n",
        ),
        ((), "HEAD", f"{COMMIT} HEAD\n"),
    ],
    ids=["branch", "tag", "no-ref"],
)
def test_review_ref_resolves_to_one_commit_on_the_host(
    brief: Path,
    monkeypatch: pytest.MonkeyPatch,
    extra: tuple[str, ...],
    asked: str,
    listed: str,
) -> None:
    shipped: list[transport.Inputs] = []
    lookups: list[tuple[str, str]] = []

    def capture(*args: object) -> None:
        assert isinstance(args[4], transport.Inputs)
        shipped.append(args[4])

    def listing(repository: str, ref: str) -> str:
        lookups.append((repository, ref))
        return listed

    monkeypatch.setattr(launch, "listing", listing)
    monkeypatch.setattr(ship, "send", capture)
    monkeypatch.setattr(transport, "call", noop)
    monkeypatch.setattr(startup, "poll_launch", zero)
    assert command.main(launch_argv(brief, *extra, profile="review"), PROG) == 0
    assert lookups == [("example-org/example-repo", asked)]
    assert json.loads(shipped[0].request)["commit"] == COMMIT


def test_review_ref_that_names_two_commits_refuses_before_saving_or_shipping(
    brief: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    listed = f"{COMMIT} refs/heads/topic\n{'b' * 40} refs/tags/topic\n"

    def listing(_repository: str, _ref: str) -> str:
        return listed

    monkeypatch.setattr(launch, "listing", listing)
    monkeypatch.setattr(ship, "send", forbid)
    monkeypatch.setattr(transport, "call", forbid)
    argv = launch_argv(brief, "--ref", "topic", profile="review")
    with pytest.raises(Invalid, match="doesn't resolve to one commit"):
        command.main(argv, PROG)
    assert not metadata.metadata_path("sample").exists()


def test_transfer_and_poll_errors(
    brief: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    recovered: list[str] = []
    unconfirmed: list[tuple[str, str]] = []

    def rec(_settings: object, run: Run) -> None:
        recovered.append(run.name)

    def unc(_settings: object, run: Run, phase: str) -> int:
        unconfirmed.append((run.name, phase))
        return 1

    monkeypatch.setattr(ship, "send", raising(transport.CollisionError("taken")))
    with pytest.raises(Invalid, match="taken"):
        command.main(launch_argv(brief), PROG)
    assert not metadata.metadata_path("sample").exists()

    monkeypatch.setattr(ship, "send", raising(transport.TransportError("offline")))
    monkeypatch.setattr(startup, "recover_transfer", rec)
    assert command.main(launch_argv(brief), PROG) == 75
    assert recovered == ["sample"]
    assert "launch unconfirmed" in capsys.readouterr().out
    metadata.metadata_path("sample").unlink()

    monkeypatch.setattr(ship, "send", noop)
    monkeypatch.setattr(transport, "call", noop)
    monkeypatch.setattr(
        startup, "poll_launch", raising(transport.CollisionError("taken"))
    )
    with pytest.raises(Invalid, match="not owner"):
        command.main(launch_argv(brief), PROG)

    monkeypatch.setattr(
        startup, "poll_launch", raising(transport.TransportError("offline"))
    )
    monkeypatch.setattr(startup, "unconfirmed", unc)
    assert command.main(launch_argv(brief), PROG) == 1
    assert unconfirmed == [("sample", "unreachable")]


@pytest.fixture
def admitting(brief: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    assert brief.is_file()
    monkeypatch.setattr(ship, "send", noop)
    monkeypatch.setattr(transport, "call", noop)
    monkeypatch.setattr(startup, "poll_launch", zero)
    monkeypatch.setattr(version_heal, "heal_candidate", forbid)
    tags: dict[str, object] = {}
    monkeypatch.setattr(telemetry, "attributes", tags.update)
    return tags


def probe(monkeypatch: pytest.MonkeyPatch, answer: str) -> list[str]:
    scripts: list[str] = []

    def shell(_settings: object, _host: object, script: str, **_kw: object) -> str:
        scripts.append(script.splitlines()[0])
        return answer

    monkeypatch.setattr(transport, "shell", shell)
    return scripts


def test_busy_host_refuses_with_reason_and_numbers_before_saving(
    brief: Path, admitting: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    probe(monkeypatch, BUSY)
    monkeypatch.setattr(ship, "send", forbid)
    with pytest.raises(Invalid, match="load 9 >= limit 4"):
        command.main(launch_argv(brief), PROG)
    assert admitting["tbhb.agent.reason"] == "load"
    assert admitting["tbhb.agent.host.held_slots"] == 3
    assert not metadata.metadata_path("sample").exists()


def test_ignore_limits_records_the_reading_and_tags_the_span_without_healing(
    brief: Path, admitting: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    scripts = probe(monkeypatch, BUSY)
    assert command.main(launch_argv(brief, "--ignore-limits"), PROG) == 0
    assert scripts == ["# tbhbdev-limits"]
    assert metadata.load(settings(), "sample").admission == READING
    assert admitting["tbhb.agent.host.load"] == 9.0
    assert "tbhb.agent.reason" not in admitting


def test_disabled_host_refuses_without_probing(
    brief: Path, admitting: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    assert not admitting
    off = dataclasses.replace(LINUX, max_concurrent_runs=0)
    cfg = dataclasses.replace(settings(), hosts=(off,))
    monkeypatch.setattr(agent_settings, "load", lambda: cfg)
    monkeypatch.setattr(transport, "shell", forbid)
    with pytest.raises(Invalid, match="max_concurrent_runs is 0"):
        command.main(launch_argv(brief), PROG)
    assert not metadata.metadata_path("sample").exists()


STOP_CONFIGS = {
    "no config file": None,
    "no operator section": '[agent]\nname = "example"\n',
    "operator section": '[operator]\nstate_dir = "/var/lib/example/state"\n',
}


@pytest.fixture(params=list(STOP_CONFIGS))
def stop_config(request: pytest.FixtureRequest, config_file: Path) -> None:
    text = STOP_CONFIGS[request.param]
    if text is not None:
        config_file.write_text(text)


@pytest.mark.usefixtures("stop_config")
def test_launch_refuses_while_the_stop_switch_exists(
    brief: Path,
    stop_switch: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    stop_switch.parent.mkdir()
    stop_switch.touch()
    tags: dict[str, object] = {}
    monkeypatch.setattr(telemetry, "attributes", tags.update)
    monkeypatch.setattr(transport, "shell", forbid)
    monkeypatch.setattr(ship, "send", forbid)
    monkeypatch.setattr(transport, "call", forbid)
    assert command.main(launch_argv(brief), PROG) == 1
    err = capsys.readouterr().err
    assert f"the factory is stopped: remove {stop_switch}" in err
    assert tags == {
        "tbhb.agent.outcome": "refused",
        "tbhb.agent.reason": "factory-stopped",
    }
    assert not metadata.metadata_path("sample").exists()


@pytest.mark.usefixtures("stop_config")
def test_launch_starts_once_the_stop_switch_is_removed(
    brief: Path, stop_switch: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stop_switch.parent.mkdir()
    stop_switch.touch()
    execute = Mock(return_value=0)
    monkeypatch.setattr(command, "_execute", execute)
    assert command.main(launch_argv(brief), PROG) == 1
    execute.assert_not_called()
    stop_switch.unlink()
    assert command.main(launch_argv(brief), PROG) == 0
    execute.assert_called_once()


def test_launch_refuses_when_the_stop_switch_cannot_be_read(
    brief: Path,
    stop_switch: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    stop_switch.parent.write_text("a file, so the switch's folder is not one")
    execute = Mock(return_value=0)
    monkeypatch.setattr(command, "_execute", execute)
    assert command.main(launch_argv(brief), PROG) == 1
    assert "can't be read" in capsys.readouterr().err
    execute.assert_not_called()


def test_brief_refusal_tags_the_span_refused_with_a_reason(
    brief: Path, admitting: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    brief.write_text("Use op://example/item/field to sign in.\n")
    monkeypatch.setattr(ship, "send", forbid)
    with pytest.raises(Invalid, match="1Password reference"):
        command.main(launch_argv(brief), PROG)
    assert admitting["tbhb.agent.outcome"] == "refused"
    assert admitting["tbhb.agent.reason"] == "brief"


def test_schema_refusal_tags_the_span_refused_with_a_reason(
    brief: Path,
    admitting: dict[str, object],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schema = tmp_path / "schema.json"
    schema.write_text('{"description":"op://example/item/field"}')
    monkeypatch.setattr(ship, "send", forbid)
    with pytest.raises(Invalid, match="1Password reference"):
        command.main(launch_argv(brief, "--schema", str(schema)), PROG)
    assert admitting["tbhb.agent.outcome"] == "refused"
    assert admitting["tbhb.agent.reason"] == "schema"


def test_malformed_schema_tags_the_span_refused_with_a_reason(
    brief: Path,
    admitting: dict[str, object],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schema = tmp_path / "schema.json"
    schema.write_text('{"type":')
    monkeypatch.setattr(ship, "send", forbid)
    with pytest.raises(Invalid):
        command.main(launch_argv(brief, "--schema", str(schema)), PROG)
    assert admitting["tbhb.agent.outcome"] == "refused"
    assert admitting["tbhb.agent.reason"] == "schema"


@pytest.mark.parametrize(("code", "reason"), [(200, "slot-full"), (201, "reserve")])
def test_slot_full_and_reserve_exits_tag_the_span_refused_with_a_reason(
    brief: Path,
    admitting: dict[str, object],
    monkeypatch: pytest.MonkeyPatch,
    code: int,
    reason: str,
) -> None:

    def poll(*_args: object) -> int:
        return code

    monkeypatch.setattr(startup, "poll_launch", poll)
    assert command.main(launch_argv(brief), PROG) == code
    assert admitting["tbhb.agent.outcome"] == "refused"
    assert admitting["tbhb.agent.reason"] == reason


def test_launch_ships_the_scan_config_and_records_only_its_hash_and_rules(
    brief: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[object] = []
    tags: dict[str, str] = {}

    def capture(*args: object) -> None:
        sent.append(args[-1])

    monkeypatch.setattr(ship, "send", capture)
    monkeypatch.setattr(transport, "call", noop)
    monkeypatch.setattr(startup, "poll_launch", zero)
    monkeypatch.setattr(telemetry, "attributes", tags.update)

    assert command.main(launch_argv(brief), PROG) == 0

    assert sent == [SCAN_TEXT]
    assert (
        tags["tbhb.scan_config.sha256"]
        == hashlib.sha256(SCAN_TEXT.encode()).hexdigest()
    )
    assert tags["tbhb.scan_config.rules"] == "2"
    assert SCAN_TEXT not in metadata.metadata_path("sample").read_text()


@pytest.mark.parametrize("text", [None, '[[rules]]\nid = "other"\n'])
def test_a_failing_client_or_a_text_without_the_canary_refuses_the_launch(
    brief: Path, monkeypatch: pytest.MonkeyPatch, text: str | None
) -> None:
    def read(_reference: str, **_kwargs: object) -> str:
        if text is None:
            raise secrets.SecretsError
        return text

    monkeypatch.setattr(secrets, "read", read)
    monkeypatch.setattr(ship, "send", forbid)
    monkeypatch.setattr(transport, "call", forbid)
    with pytest.raises(Invalid, match="private scan config"):
        command.main(launch_argv(brief), PROG)
    assert not metadata.metadata_path("sample").exists()


def test_build_without_scan_config_refuses_before_host_contact(
    brief: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    userconfig.path().write_text("[scan]\n")
    monkeypatch.setattr(cli_bundle, "installed", forbid)
    monkeypatch.setattr(transport, "shell", forbid)
    monkeypatch.setattr(ship, "send", forbid)
    monkeypatch.setattr(transport, "call", forbid)

    with pytest.raises(Invalid, match=r"configure \[scan\] config"):
        command.main(launch_argv(brief), PROG)
    assert not metadata.metadata_path("sample").exists()


@pytest.mark.parametrize("profile", ["review", "scratch"])
def test_launch_without_a_scan_section_warns_and_ships_the_public_config(
    brief: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    profile: str,
) -> None:
    userconfig.path().write_text("")
    sent: list[object] = []

    def capture(*args: object) -> None:
        sent.append(args[-1])

    monkeypatch.setattr(ship, "send", capture)
    monkeypatch.setattr(transport, "call", noop)
    monkeypatch.setattr(startup, "poll_launch", zero)
    monkeypatch.setattr(secrets, "read", forbid)

    argv = (
        scratch_argv(brief)
        if profile == "scratch"
        else launch_argv(brief, "--ref", COMMIT, profile=profile)
    )
    assert command.main(argv, PROG) == 0

    assert sent == ['[extend]\npath = ".gitleaks.toml"\n']
    assert "public scan config" in capsys.readouterr().err


def _agy_argv(brief: Path) -> list[str]:
    return launch_argv(brief, "--harness", "agy", "--model", "gemini-example")


def _stub_agy_usage(
    *windows: usage.AgyWindow,
) -> Callable[[str], tuple[usage.AgyWindow, ...]]:
    def read(_account: str) -> tuple[usage.AgyWindow, ...]:
        return windows

    return read


def test_agy_launch_refuses_when_gemini_window_reaches_limit(
    brief: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = time.time()
    reset = now + 1800
    expected_reset = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(reset))
    window = usage.AgyWindow(
        window="5h",
        bucket="gemini",
        utilization=0.97,
        reset_time=reset,
        sample_time=now,
    )
    monkeypatch.setattr(usage, "read_agy_usage", _stub_agy_usage(window))
    monkeypatch.setattr(ship, "send", forbid)
    monkeypatch.setattr(transport, "call", forbid)

    with pytest.raises(Invalid, match=expected_reset):
        command.main(_agy_argv(brief), PROG)
    assert not metadata.metadata_path("sample").exists()


@pytest.mark.parametrize(
    "case",
    [
        ("gemini", 0.96, 1800, 0, "fresh"),
        ("gemini", 0.99, 1800, 1801, "fresh"),
        ("gemini", 0.99, 1800, 0, "carried"),
        ("gemini", 0.99, -60, 0, "fresh"),
        ("3p", 0.99, 1800, 0, "fresh"),
    ],
    ids=["below-limit", "stale-age", "carried", "past-reset", "3p-bucket"],
)
def test_agy_launch_allows_below_limit_stale_past_reset_and_3p(
    brief: Path,
    monkeypatch: pytest.MonkeyPatch,
    case: tuple[str, float, int, int, str],
) -> None:
    bucket, utilization, reset_offset, age, freshness = case
    now = time.time()
    window = usage.AgyWindow(
        window="5h",
        bucket=bucket,
        utilization=utilization,
        reset_time=now + reset_offset,
        sample_time=now - age,
        freshness=freshness,
    )
    monkeypatch.setattr(usage, "read_agy_usage", _stub_agy_usage(window))
    monkeypatch.setattr(ship, "send", noop)
    monkeypatch.setattr(transport, "call", noop)
    monkeypatch.setattr(startup, "poll_launch", zero)

    assert command.main(_agy_argv(brief), PROG) == 0


def test_agy_launch_allows_and_warns_when_usage_source_is_unreadable(
    brief: Path, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(usage, "read_agy_usage", raising(OSError("connection refused")))
    monkeypatch.setattr(ship, "send", noop)
    monkeypatch.setattr(transport, "call", noop)
    monkeypatch.setattr(startup, "poll_launch", zero)

    assert command.main(_agy_argv(brief), PROG) == 0
    assert "unreadable" in capsys.readouterr().err


class _FakeResponse:
    def __init__(self, status: int, body: object) -> None:
        self.status = status
        self._body = json.dumps(body).encode()

    def read(self) -> bytes:
        return self._body


class _FakeConn:
    def __init__(self, responses: list[_FakeResponse | Exception]) -> None:
        self.calls: list[tuple[str, str]] = []
        self._responses = responses

    def __call__(self, host: str, timeout: int) -> _FakeConn:
        del host, timeout
        return self

    def request(self, method: str, path: str) -> None:
        self.calls.append((method, path))
        first = self._responses[0]
        if isinstance(first, Exception):
            self._responses.pop(0)
            raise first

    def getresponse(self) -> _FakeResponse:
        resp = self._responses.pop(0)
        assert isinstance(resp, _FakeResponse)
        return resp

    def close(self) -> None:
        pass


def test_read_agy_usage_requires_url_and_valid_scheme(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TBHB_MIMIR_URL", raising=False)
    with pytest.raises(OSError, match="TBHB_MIMIR_URL is not set"):
        usage.read_agy_usage("acct")
    monkeypatch.setenv("TBHB_MIMIR_URL", "ftp://mimir")
    with pytest.raises(ValueError, match="invalid mimir URL"):
        usage.read_agy_usage("acct")


def test_read_agy_usage_queries_mimir_and_parses_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    util = {
        "status": "success",
        "data": {
            "result": [
                {
                    "metric": {
                        "agent_plan_window": "5h",
                        "agent_plan_bucket": "gemini",
                        "agent_capacity_freshness": "fresh",
                    },
                    "value": [100.0, "0.97"],
                }
            ]
        },
    }
    reset = {
        "status": "success",
        "data": {
            "result": [
                {
                    "metric": {
                        "agent_plan_window": "5h",
                        "agent_plan_bucket": "gemini",
                    },
                    "value": [100.0, "200.0"],
                }
            ]
        },
    }
    conn = _FakeConn([_FakeResponse(200, util), _FakeResponse(200, reset)])
    monkeypatch.setattr(http.client, "HTTPConnection", conn)
    monkeypatch.setenv("TBHB_MIMIR_URL", "http://mimir.example.net:9009")

    windows = usage.read_agy_usage("acct")
    assert windows == (usage.AgyWindow("5h", "gemini", 0.97, 200.0, 100.0, "fresh"),)
    assert all(path.startswith("/api/v1/query?query=") for _, path in conn.calls)
    selector = 'agent_plan_vendor="google",agent_account="acct"'
    queries = [
        urllib.parse.parse_qs(urllib.parse.urlsplit(path).query)["query"][0]
        for _, path in conn.calls
    ]
    assert queries == [
        f"agent_capacity_window_utilization_ratio{{{selector}}}",
        f"agent_capacity_window_reset_time_seconds{{{selector}}}",
    ]


@pytest.mark.parametrize(
    ("response", "exc_type", "match"),
    [
        (OSError("down"), OSError, "mimir query failed"),
        (_FakeResponse(500, {}), OSError, "mimir returned HTTP 500"),
        (_FakeResponse(200, {"status": "error"}), ValueError, "did not succeed"),
        (
            _FakeResponse(200, {"status": "success", "data": []}),
            OSError,
            "missing result list",
        ),
    ],
)
def test_read_agy_usage_rejects_mimir_errors(
    monkeypatch: pytest.MonkeyPatch,
    response: _FakeResponse | Exception,
    exc_type: type[Exception],
    match: str,
) -> None:
    conn = _FakeConn([response])
    monkeypatch.setattr(http.client, "HTTPSConnection", conn)
    monkeypatch.setenv("TBHB_MIMIR_URL", "https://mimir.example.net/prometheus/")
    with pytest.raises(exc_type, match=match):
        usage.read_agy_usage("acct")
    assert conn.calls[0][1].startswith("/prometheus/api/v1/query?query=")


REPO = "example-org/example-repo"
BASE = "a" * 40
PRIOR = "c" * 40
REPORT = "| module | before | after |\n| tbhbdev.review | 3 | {4} |\n"
STALE = "d" * 40


def zipped(name: str, text: str) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        archive.writestr(name, text)
    return out.getvalue()


def fake_github(
    *, head: str = COMMIT, base: str = BASE, event: str = "pull_request"
) -> Callable[[str], bytes]:
    """One unexpired design-report artifact from one CI run, as GitHub reports it."""
    root = f"repos/{REPO}"
    answers: dict[str, bytes] = {
        f"{root}/pulls/7": json.dumps(
            {"base": {"sha": BASE}, "head": {"sha": COMMIT}}
        ).encode(),
        f"{root}/actions/artifacts?name=design-report&per_page=100": json.dumps(
            {
                "artifacts": [
                    {
                        "id": 5,
                        "expired": False,
                        "workflow_run": {"id": 9, "head_sha": head},
                    },
                    {
                        "id": 6,
                        "expired": True,
                        "workflow_run": {"id": 9, "head_sha": head},
                    },
                ]
            }
        ).encode(),
        f"{root}/actions/runs/9": json.dumps(
            {
                "event": event,
                "head_sha": head,
                "repository": {"full_name": REPO},
                "pull_requests": [{"number": 7, "base": {"sha": base}}],
            }
        ).encode(),
        f"{root}/actions/artifacts/5/zip": zipped("design-report.md", REPORT),
    }

    def get(path: str) -> bytes:
        return answers[path]

    return get


def unreachable(path: str) -> NoReturn:
    raise OSError(path)


def review_brief(*, delta: bool) -> str:
    fields = {
        "run": "sample",
        "provider": "example",
        "model": "example-model",
        "host": "example-host",
        "head": COMMIT,
        "repo": REPO,
        "pr": 7,
    }
    if delta:
        fields["base_reviewed"] = PRIOR
    return review_prompt.render(1, delta, "a", fields)


def shipped_prompt(
    brief: Path,
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    github: Callable[[str], bytes],
) -> str:
    brief.write_text(text)
    shipped: list[transport.Inputs] = []

    def capture(*args: object) -> None:
        assert isinstance(args[4], transport.Inputs)
        shipped.append(args[4])

    monkeypatch.setattr(design_report, "api", github)
    monkeypatch.setattr(ship, "send", capture)
    monkeypatch.setattr(transport, "call", noop)
    monkeypatch.setattr(startup, "poll_launch", zero)
    argv = launch_argv(brief, "--ref", COMMIT, profile="review")
    assert command.main(argv, PROG) == 0
    return shipped[0].prompt


@pytest.mark.parametrize("delta", [False, True], ids=["initial", "delta"])
def test_review_brief_ships_the_matching_design_report(
    brief: Path, monkeypatch: pytest.MonkeyPatch, *, delta: bool
) -> None:
    text = review_brief(delta=delta)
    prompt = shipped_prompt(brief, monkeypatch, text, fake_github())
    assert f"Design report for {COMMIT}:\n{REPORT}\n" in prompt
    assert "No design report" not in prompt
    assert prompt == text.replace(
        f"No design report is available for {COMMIT}.\n",
        f"Design report for {COMMIT}:\n{REPORT}\n",
    )
    assert ("Base-reviewed: " + PRIOR in prompt) is delta
    assert prompt.rstrip().endswith(f"VERDICT: BLOCK {COMMIT}")


@pytest.mark.parametrize("delta", [False, True], ids=["initial", "delta"])
@pytest.mark.parametrize(
    "github",
    [
        fake_github(head=STALE),
        fake_github(base=STALE),
        fake_github(event="push"),
        unreachable,
    ],
    ids=["wrong-head", "wrong-base", "not-a-pull-request-run", "unreachable"],
)
def test_review_brief_states_a_missing_design_report(
    brief: Path,
    monkeypatch: pytest.MonkeyPatch,
    github: Callable[[str], bytes],
    *,
    delta: bool,
) -> None:
    text = review_brief(delta=delta)
    prompt = shipped_prompt(brief, monkeypatch, text, github)
    assert prompt == text
    assert f"No design report is available for {COMMIT}.\n" in prompt


def test_brief_without_a_pull_request_is_shipped_unchanged(
    brief: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompt = shipped_prompt(brief, monkeypatch, "Review it.\n", raising(OSError()))
    assert prompt == "Review it.\n"
