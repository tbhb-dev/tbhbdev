"""Bundle transfer streams owner, inputs, and the CLI archive.

A launched review brief also ships with the design report CI built for its commit.
"""

import hashlib
import io
import json
import subprocess
import sys
import tarfile
import zipfile
from typing import TYPE_CHECKING, NoReturn

import pytest
from agent_example import LINUX, settings
from unit.agent.decisions.test_request import BUILD

from tbhbdev import pr_loop_review_brief, secrets, userconfig
from tbhbdev.agent import cli_bundle, transport
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.decisions import request
from tbhbdev.agent.driver import design_report, startup
from tbhbdev.agent.driver.decisions.metadata import Run
from tbhbdev.agent.launch import command, ship
from tbhbdev.agent.launch.decisions import bootstrap
from tbhbdev.agent.model import Invalid
from tbhbdev.agent.transport import Inputs
from tbhbdev.review import review_prompt

if TYPE_CHECKING:
    from collections.abc import Callable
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
COMMIT = "0123456789abcdef0123456789abcdef01234567"
BUNDLE_DIGEST = "b" * 64
QUIET = "0.5 4 33554432 16777216 100 0 - -"
SCAN_TEXT = '[[rules]]\nid = "tbhb-private-canary"\n'


def launch_argv(prompt: Path, *extra: str) -> list[str]:
    base = ("--host", LINUX.name, "--repo", "example-org/example-repo")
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
def brief(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_home: Path) -> Path:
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
    argv = launch_argv(brief, "--ref", COMMIT)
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


LOOP_BRIEFS = {
    "initial": (1, None, None),
    "delta": (2, PRIOR, None),
    "merge": (3, PRIOR, PRIOR),
}


def loop_brief(kind: str) -> str:
    """The PR loop's own brief: no generic PR sentence and no placeholder."""
    round_number, previous, merged = LOOP_BRIEFS[kind]
    return pr_loop_review_brief.review_brief(
        "example", 7, COMMIT, "main", round_number, previous, merged
    )


@pytest.mark.parametrize("kind", LOOP_BRIEFS)
def test_loop_brief_ships_the_matching_design_report(
    brief: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    text = loop_brief(kind)
    assert "No design report" not in text
    prompt = shipped_prompt(brief, monkeypatch, text, fake_github())
    section = f"Design report for {COMMIT}:\n{REPORT}\n"
    assert prompt.startswith(text.rstrip("\n"))
    assert prompt.endswith(section)
    assert prompt.count(REPORT) == 1
    assert "No design report" not in prompt


@pytest.mark.parametrize("kind", LOOP_BRIEFS)
@pytest.mark.parametrize(
    "github",
    [fake_github(head=STALE), fake_github(base=STALE), unreachable],
    ids=["wrong-head", "wrong-base", "unreachable"],
)
def test_loop_brief_states_a_missing_design_report_once(
    brief: Path,
    monkeypatch: pytest.MonkeyPatch,
    github: Callable[[str], bytes],
    kind: str,
) -> None:
    text = loop_brief(kind)
    prompt = shipped_prompt(brief, monkeypatch, text, github)
    notice = f"No design report is available for {COMMIT}.\n"
    assert prompt.startswith(text.rstrip("\n"))
    assert prompt.endswith(notice)
    assert prompt.count("No design report") == 1
    assert "Design report for" not in prompt


def test_brief_without_a_pull_request_is_shipped_unchanged(
    brief: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompt = shipped_prompt(brief, monkeypatch, "Review it.\n", unreachable)
    assert prompt == "Review it.\n"


def test_api_reads_a_path_through_gh(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []

    def run(argv: list[str], **_: object) -> subprocess.CompletedProcess[bytes]:
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=b"{}")

    def executable(name: str) -> str:
        return name

    monkeypatch.setattr(transport, "executable", executable)
    monkeypatch.setattr(design_report.gh_command, "run", run)
    assert design_report.api("repos/a/b") == b"{}"
    assert calls == [["gh", "api", "--method", "GET", "repos/a/b"]]


def test_report_is_not_fetched_from_a_host_other_than_github(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(design_report, "api", unreachable)
    text = loop_brief("initial")
    prompt = design_report.with_report(text, "git.example.test/org/repo", COMMIT)
    assert prompt.endswith(f"No design report is available for {COMMIT}.\n")
