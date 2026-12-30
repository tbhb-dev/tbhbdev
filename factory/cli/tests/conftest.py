"""Fakes for the tests of plugins, secrets and agent hosts.

`installed` hides every installed tbhbdev plugin from each test and registers
stub plugins in their place. `config_file` is the user config in a temporary
XDG_CONFIG_HOME, which no test has until it writes one, and `config` writes
one of example values there. `connect` starts in-memory 1Password Connect APIs
on 127.0.0.1. `plain` turns argparse color off for tests that compare help
and usage exactly.
"""

import inspect
import json
import os
import shutil
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, cast, override

import pytest

from tbhbdev import plugins
from tbhbdev.testing.fakes.connect import FakeConnect
from tbhbdev.testing.fakes.plugins import Installed
from tbhbdev.testing.fixtures.fake_tool import pr_git_baseline as pr_git_baseline  # noqa: PLC0414

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from pytest_mock import MockerFixture, MockType

    from tbhbdev.support.json import JSON


@pytest.fixture
def pr_checkout(
    pr_git_baseline: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """A checkout seeded with a commit and the origin's tracking refs."""
    root = tmp_path / "repo"
    shutil.copytree(pr_git_baseline, root / ".git")
    monkeypatch.chdir(root)
    for role in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{role}_NAME", "Example")
        monkeypatch.setenv(f"GIT_{role}_EMAIL", "example@example.test")
    return root


@pytest.fixture
def private_issue_scans(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> list[tuple[str, str]]:
    """Record issue scans and isolate writes for a private repository."""
    seen: list[tuple[str, str]] = []

    def scan(
        text: str, what: str, *, root: Path, gitleaks: str, visibility: str
    ) -> None:
        assert (root, gitleaks) == (tmp_path, "gitleaks")
        assert visibility == "PRIVATE"
        seen.append((text, what))

    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))

    def git(*_args: str, **_kwargs: object) -> tuple[int, str]:
        return 0, str(tmp_path)

    def resolve(name: str, *_args: object, **_kwargs: object) -> str:
        return name

    monkeypatch.setattr("tbhbdev.content.issues.git", git)
    monkeypatch.setattr("tbhbdev.content.issues.resolve", resolve)
    monkeypatch.setattr("tbhbdev.content.issues.secret_scan.scan", scan)
    return seen


# Guarded Bazel targets redirect HOME before this module is imported.
_account_home = os.environ.get("CLI_TEST_ACCOUNT_HOME")
ACCOUNT_CODEX_HOME = (Path(_account_home) if _account_home else Path.home()) / ".codex"
type FilePath = str | bytes | os.PathLike[str] | os.PathLike[bytes]


def account_auth_write() -> bool:
    frame = inspect.currentframe()
    while frame is not None:
        if frame.f_globals.get(
            "__name__"
        ) == "tbhbdev.agent.credentials" and frame.f_code.co_name in {
            "auth_copy",
            "auth_write_back",
        }:
            return True
        frame = frame.f_back
    return False


def check_account_codex_write(path: FilePath) -> None:
    absolute = Path(os.fsdecode(path)).absolute()
    if absolute.is_relative_to(ACCOUNT_CODEX_HOME) and not account_auth_write():
        message = "tests must not write account Codex state"
        raise AssertionError(message)


def checked_move(operation: Callable[..., None]) -> Callable[..., None]:
    def move(
        source: FilePath, destination: FilePath, *args: object, **kwargs: object
    ) -> None:
        check_account_codex_write(source)
        check_account_codex_write(destination)
        operation(source, destination, *args, **kwargs)

    return move


@pytest.fixture(autouse=True)
def launching_session(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests run as a named session, whatever pane they run in."""

    def session(*_: object) -> tuple[str, str]:
        return "tools", "session-1"

    # The driver imports launcher when the test module loads.
    launcher = sys.modules.get("tbhbdev.agent.launch.launcher")
    if launcher is not None:
        monkeypatch.setattr(launcher, "session", session)


@pytest.fixture(autouse=True)
def vale_clean(monkeypatch: pytest.MonkeyPatch) -> None:
    """Issue writes pass Vale unless a test sets findings; none runs the binary."""

    def clean(_text: str) -> list[tuple[int, str]]:
        return []

    prose = sys.modules.get("tbhbdev.content.issue_client")
    if prose is not None:
        monkeypatch.setattr(prose, "vale_errors", clean)


@pytest.fixture(autouse=True)
def no_repository_variable(monkeypatch: pytest.MonkeyPatch) -> None:
    """A launch finds no PR_SIZE_EXEMPT on GitHub unless a test reads one."""

    def unset(_repo: str, _name: str) -> tuple[str, str]:
        return "", ""

    launch = sys.modules.get("tbhbdev.agent.launch.command")
    if launch is not None:
        monkeypatch.setattr(launch, "actions_variable", unset)


@pytest.fixture(autouse=True)
def disable_telemetry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep agent launch tests independent of the host's telemetry settings."""
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")


@pytest.fixture(autouse=True)
def guard_account_codex_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[[FilePath], None]:
    open_file: Callable[..., object] = Path.open
    make_directory: Callable[..., None] = Path.mkdir
    open_descriptor: Callable[..., int] = os.open

    def checked_open(
        path: Path, mode: str = "r", *args: object, **kwargs: object
    ) -> object:
        if any(flag in mode for flag in "wax+"):
            check_account_codex_write(path)
        return open_file(path, mode, *args, **kwargs)

    def checked_mkdir(path: Path, *args: object, **kwargs: object) -> None:
        check_account_codex_write(path)
        make_directory(path, *args, **kwargs)

    def checked_descriptor(
        path: FilePath, flags: int, *args: object, **kwargs: object
    ) -> int:
        if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
            check_account_codex_write(path)
        return open_descriptor(path, flags, *args, **kwargs)

    monkeypatch.setattr(Path, "open", checked_open)
    monkeypatch.setattr(Path, "mkdir", checked_mkdir)
    monkeypatch.setattr(os, "open", checked_descriptor)
    for name in ("rename", "replace"):
        monkeypatch.setattr(os, name, checked_move(getattr(os, name)))
    return check_account_codex_write


@pytest.fixture
def isolated_home(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> Path:
    """Point HOME, the XDG directories and CLAUDE_CONFIG_DIR into pytest's tmp.

    The directory sits beside tmp_path, not inside it, because tests list that.
    A module opts in with `pytestmark`.

    A test that reaches the install code without its own fixture then reads and
    writes a temporary home, never the operator's settings.
    """
    home = tmp_path_factory.mktemp("isolated-home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(home / ".claude"))
    for name in ("CONFIG", "DATA", "STATE", "CACHE"):
        monkeypatch.setenv(f"XDG_{name}_HOME", str(home / f".xdg-{name.lower()}"))
    return home


@pytest.fixture(autouse=True)
def no_operator_credentials(
    tmp_path: Path,
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bare op calls fail without reaching the desktop app or an SSH agent.

    The stub's directory is outside tmp_path, which tests list; the agent
    socket path under tmp_path is never created.
    """
    directory = tmp_path_factory.mktemp("no-credentials")
    stub = directory / "op"
    stub.write_text(
        '#!/bin/sh\necho "tests: real 1Password access is disabled" >&2\nexit 1\n'
    )
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{directory}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("SSH_AUTH_SOCK", str(tmp_path / "no-ssh-agent"))


def _handler(fake: FakeConnect) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _serve(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length else b""
            body = cast("JSON", json.loads(raw)) if raw else None
            auth = self.headers.get("Authorization") or ""
            if fake.raw is not None:
                self.send_response(200)
                self.send_header("Content-Length", str(len(fake.raw)))
                self.end_headers()
                self.wfile.write(fake.raw)
                return
            answer = fake.handle(self.command, self.path, auth, body)
            status = answer if isinstance(answer, int) else 200
            data = b"" if answer is None else json.dumps(answer).encode()
            if isinstance(answer, int):
                data = json.dumps({"status": answer, "message": "fake"}).encode()
            self.send_response(204 if answer is None else status)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        # http.server calls these by name, which vulture can't see.
        do_GET = do_POST = do_PUT = do_DELETE = _serve  # noqa: N815, V107

        @override  # noqa: V105
        def log_message(self, format: str, *args: object) -> None:  # noqa: V107
            """Keep the request log out of the tests' captured stderr."""

    return Handler


@pytest.fixture
def connect() -> Iterator[Callable[[], FakeConnect]]:
    """Start fake Connect APIs; each call starts one more."""
    servers: list[ThreadingHTTPServer] = []

    def start() -> FakeConnect:
        fake = FakeConnect()
        server = ThreadingHTTPServer(("127.0.0.1", 0), _handler(fake))
        fake.url = f"http://127.0.0.1:{server.server_address[1]}"
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        servers.append(server)
        return fake

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


@pytest.fixture
def plain(monkeypatch: pytest.MonkeyPatch) -> None:
    """Help and usage at 80 columns, without color, even under -E or FORCE_COLOR."""
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.setenv("COLUMNS", "80")


@pytest.fixture(autouse=True)
def installed(monkeypatch: pytest.MonkeyPatch) -> Iterator[Installed]:
    """No installed plugin, only the stubs a test adds."""
    found = Installed()

    def entry_points(*, group: str) -> list[object]:
        return found.points if group == plugins.GROUP else []

    monkeypatch.setattr(plugins, "entry_points", entry_points)
    plugins.load.cache_clear()
    yield found
    plugins.load.cache_clear()


def example_config(urls: list[str] | None = None) -> str:
    """A complete user config of example values that lists the endpoints URLS.

    Without URLS it has no endpoints, as the operator's config doesn't.
    """
    lines = ",\n".join(f'  "{url}"' for url in urls or [])
    listed = f"endpoints = [\n{lines},\n]\n" if urls else ""
    head = (
        '[op]\naccount = "example.1password.com"\n'
        '[connect]\nserver = "example-connect"\n'
    )
    return (
        head
        + listed
        + (
            'server_hosts = ["nas-a", "nas-b"]\n'
            'token_prefix = "example-host"\n'
            '[agent]\nhost_tag = "tag:example-agents"\n'
            '[vaults]\nall = "vault-all"\nhost_prefix = "vault-"\n'
            '[gitleaks]\nowners = ["example-org", "example-user"]\n'
            'session_sockets = ["/tmp/example-socks/"]\n'
        )
    )


@pytest.fixture(autouse=True)
def config_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The user config's path, in a temporary XDG_CONFIG_HOME, not yet written."""
    xdg = tmp_path / "xdg"
    (xdg / "tbhbdev").mkdir(parents=True)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg))
    return xdg / "tbhbdev" / "config.toml"


@pytest.fixture
def stop_switch(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Move the fixed operator stop switch into tmp and return its path, absent."""
    switch = tmp_path / "operator" / "factory.stopped"
    monkeypatch.setattr("tbhbdev.agent.driver.dispatch.SWITCH", switch, raising=True)
    return switch


STOP_CONFIGS = {
    "no config file": None,
    "no operator section": '[agent]\nname = "example"\n',
    "operator section": '[operator]\nstate_dir = "/var/lib/example/state"\n',
    "empty operator section": "[operator]\n",
}


@pytest.fixture(params=list(STOP_CONFIGS))
def stop_config(request: pytest.FixtureRequest, config_file: Path) -> None:
    """Write each user config the stop switch must ignore."""
    text = STOP_CONFIGS[request.param]
    if text is not None:
        config_file.write_text(text)


@pytest.fixture
def config(config_file: Path) -> Callable[[list[str] | None], None]:
    """Write a user config of example values that lists the endpoints URLS."""

    def supply(urls: list[str] | None) -> None:
        config_file.write_text(example_config(urls))

    return supply


@pytest.fixture
def isolated_agent_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep host protocol tests inside one temporary account and repository."""
    monkeypatch.chdir(tmp_path)
    for key in (
        "HOME",
        "XDG_CONFIG_HOME",
        "XDG_STATE_HOME",
        "XDG_CACHE_HOME",
        "XDG_DATA_HOME",
    ):
        monkeypatch.setenv(key, str(tmp_path / key.lower()))
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR"):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture
def stub_gitleaks(mocker: MockerFixture) -> MockType:
    """Clear every review post's secret scan; the mock is the scan itself."""
    mocker.patch("tbhbdev.pull_request.tools.find_tool", return_value="gitleaks")
    # Run-host finds its scanner through host_tools, in the targets that have it.
    if (host_tools := sys.modules.get("tbhbdev.agent.host_tools")) is not None:
        mocker.patch.object(host_tools, "account_tool", return_value="gitleaks")
    return mocker.patch("tbhbdev.pull_request.publish.secret_scan.scan")
