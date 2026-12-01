"""Synchronize a version mismatch once before the driver launches a run."""

import os
import shlex
import subprocess  # nosec B404
import sys
import time
from pathlib import Path
from pwd import getpwuid
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from tbhbdev import version
from tbhbdev.agent.decisions import remote_host, remote_shell
from tbhbdev.alpha.agent import transport, worktree_errors
from tbhbdev.alpha.agent.decisions import repo
from tbhbdev.alpha.agent.driver.decisions.hosts import select_host
from tbhbdev.alpha.agent.launch.decisions.launch import check_retry, same_version
from tbhbdev.alpha.agent.model import Invalid
from tbhbdev.install import cli_build, version_check

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import NoReturn

    from tbhbdev.alpha.agent.model import Host, Settings

_RETRY = "_TBHB_AGENT_VERSION_HEAL"
_INSTALL_TIMEOUT = 300
_FAILED = "install failed"
_PROBE_MARKER = "# tbhbdev-heal-probe\n"
# TemporaryDirectory creates the private cwd under this fixed parent.
_TEMP_ROOT = "/tmp"  # noqa: S108  # nosec B108
_LOOKUP_SECONDS = 30
# The launching account's HTTPS credential: `gh` reads its own config.
_CREDENTIAL_HELPER = "credential.helper=!gh auth git-credential"
_NETWORK_ENV = ("HTTPS_PROXY", "SSL_CERT_FILE", "GIT_SSL_CAINFO")
_LOOKUP_ENV = ("HOME", "GH_CONFIG_DIR", "XDG_CONFIG_HOME", *_NETWORK_ENV)
_ATTEMPTED: dict[tuple[str, str], tuple[str | None, str | None]] = {}


def reset() -> None:
    _ATTEMPTED.clear()


def heal_env(cwd: str) -> dict[str, str]:
    home = getpwuid(os.getuid()).pw_dir
    return {
        "HOME": home,
        "PATH": f"{version_check.TOOL_PATH}:{home}/.local/bin",
        "GIT_CEILING_DIRECTORIES": str(Path(cwd).parent),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "/bin/false",
        **{key: os.environ[key] for key in _NETWORK_ENV if key in os.environ},
    }


def read_origin(argv: list[str], timeout: float) -> tuple[int, str]:
    flags = ("-c", "credential.helper=", "-c", "http.extraHeader=")
    try:
        with TemporaryDirectory(dir=_TEMP_ROOT) as cwd:
            result = subprocess.run(  # nosec B603
                [argv[0], *flags, *argv[1:]],
                cwd=cwd,
                env=heal_env(cwd),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                errors="replace",
                timeout=timeout,
                check=False,
            )
    except OSError, subprocess.TimeoutExpired:
        return 1, ""
    return result.returncode, result.stdout


def retrying() -> bool:
    return _RETRY in os.environ


def restart(mismatch: str) -> NoReturn:
    os.environ[_RETRY] = mismatch
    try:
        entry = Path(getpwuid(os.getuid()).pw_dir) / ".local/bin/tbhbdev"
        os.execv(entry, [str(entry), *sys.argv[1:]])  # noqa: S606  # nosec B606
    finally:
        os.environ.pop(_RETRY, None)


def report_install(summary: str, *, failed: bool) -> None:
    if failed:
        raise OSError(summary or _FAILED)
    print(f"version heal: {summary}", file=sys.stderr, flush=True)


def _remaining(deadline: float | None) -> float:
    if deadline is None:
        return _INSTALL_TIMEOUT
    if (left := deadline - time.monotonic()) <= 0:
        message = "launch deadline exceeded"
        raise TimeoutError(message)
    return min(_INSTALL_TIMEOUT, left)


def _installed(settings: Settings, host: Host, timeout: float = 30) -> str:
    script = _PROBE_MARKER + remote_host.installed(host)
    return transport.shell(settings, host, script, timeout=timeout).strip()


def sync(
    settings: Settings,
    host: Host,
    local: str,
    installed: str,
    deadline: float | None = None,
) -> str:
    """Return the target commit after syncing, or restart if the driver updates."""
    timeout = min(version_check.TIMEOUT, _remaining(deadline))
    head = version_check.latest(lambda argv: read_origin(argv, timeout))
    if head is None:
        message = f"cannot read main of {version_check.REPO_URL}"
        raise LookupError(message)
    host_commit = version_check.parse_stamp(installed) or version.UNKNOWN
    driver_commit = version_check.parse_stamp(local) or version.UNKNOWN
    install = cli_build.script(head, version_check.REPO_URL)
    if host_commit != head:
        # SSH drops stdout on a nonzero exit. Carry the status in-band.
        script = remote_shell.PREFIX + f"(\n{install}) || printf '%s\\n' '{_FAILED}'\n"
        summary = transport.shell(
            settings, host, script, timeout=_remaining(deadline)
        ).strip()
        failed = summary.endswith(_FAILED)
        report_install(summary.removesuffix(_FAILED).strip(), failed=failed)
    if driver_commit != head:
        if retrying():
            message = "driver already restarted once"
            raise OSError(message)
        with TemporaryDirectory(dir=_TEMP_ROOT) as cwd:
            result = subprocess.run(  # nosec B603
                ["/bin/sh", "-c", install],
                cwd=cwd,
                env=heal_env(cwd),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                errors="replace",
                timeout=_remaining(deadline),
                check=False,
            )
        report_install(result.stdout.strip(), failed=result.returncode != 0)
        restart(f"version mismatch: driver {local!r}; host {installed!r}")
    return head


def heal_candidate(
    settings: Settings,
    host: Host,
    timeout: float,
    deadline: float | None = None,
) -> tuple[str | None, str | None] | None:
    """Heal HOST once before limits and return any failure."""
    key = (host.name, host.account)
    if (prior := _ATTEMPTED.get(key)) is not None:
        return prior if prior[1] is not None else None
    local, mismatch_text = version.line(), None
    try:
        installed = _installed(settings, host, timeout)
        try:
            same_version(local, installed)
        except Invalid as mismatch:
            mismatch_text = str(mismatch)
            end = time.monotonic() + timeout if deadline is None else deadline
            sync(settings, host, local, installed, end)
    except (LookupError, OSError, subprocess.SubprocessError) as exc:
        _ATTEMPTED[key] = (mismatch_text, str(exc))
        return _ATTEMPTED[key]
    _ATTEMPTED[key] = (mismatch_text, None)
    return None


def heal_hosts(settings: Settings, names: Sequence[str]) -> int:
    """Sync each named host to origin main and print before/after versions."""
    local, failed = version.line(), False
    try:
        for name in names:
            try:
                host = select_host(settings, name, None)
                before = _installed(settings, host)
                # A driver update restarts this run, so keep the original version.
                print(f"{name}: before {before}", flush=True)
                head = sync(settings, host, local, before)
                after = before
                if version_check.parse_stamp(before) != head:
                    after = _installed(settings, host)
            except (Invalid, LookupError, OSError, subprocess.SubprocessError) as exc:
                print(f"{name}: heal failed: {exc}")
                failed = True
                continue
            if version_check.parse_stamp(after) != head:
                print(f"{name}: heal failed: expected {head}, got {after}")
                failed = True
            else:
                print(f"{name}: after {after}")
    finally:
        os.environ.pop(_RETRY, None)
    return 1 if failed else 0


def check(settings: Settings, host: Host, local: str, installed: str) -> str | None:
    """Check parity and return the original error if the host needs a reread."""
    previous = os.environ.pop(_RETRY, None)
    if previous is not None:
        check_retry(local, installed, previous)
        return None
    try:
        same_version(local, installed)
    except Invalid as mismatch:
        key = (host.name, host.account)
        if (prior := _ATTEMPTED.get(key)) and prior[0] is not None:
            message = f"{prior[0]} (after one sync)"
            raise Invalid(message) from mismatch
        try:
            sync(settings, host, local, installed)
        except LookupError:
            raise mismatch from None
        except (OSError, subprocess.SubprocessError) as exc:
            message = f"{mismatch} (version sync failed: {exc})"
            raise Invalid(message) from None
        return str(mismatch)
    return None


def listing(repository: str, ref: str) -> str:
    """The `ls-remote` lines for REF and its peeled tag, as the launching account."""
    git_host, owner, project = repo.parts(repository)
    url = f"https://{git_host}/{owner}/{project}.git"
    command = (
        transport.executable("git"),
        *shlex.split(remote_shell.GIT_FLAGS)[1:],
        "-c",
        _CREDENTIAL_HELPER,
        "ls-remote",
        "--exit-code",
        "--",
        url,
        ref,
        ref + "^{}",
    )
    env = {key: os.environ[key] for key in _LOOKUP_ENV if key in os.environ}
    env.update(
        PATH=os.pathsep.join(
            ("/usr/bin", "/bin", "/usr/local/bin", "/opt/homebrew/bin")
        ),
        LANG="C",
        LC_ALL="C",
        GIT_TERMINAL_PROMPT="0",
        GIT_NO_LAZY_FETCH="1",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_ASKPASS="/bin/false",
    )
    try:
        done = subprocess.run(  # nosec B603
            command,
            env=env,
            cwd="/",
            capture_output=True,
            text=True,
            timeout=_LOOKUP_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        message = f"ref lookup timed out after {_LOOKUP_SECONDS} seconds"
        raise Invalid(message) from None
    if done.returncode:
        detail = worktree_errors.safe_stderr_detail(done.stderr) or "no error output"
        message = f"ref lookup failed ({done.returncode}): {detail}"
        raise Invalid(message)
    return done.stdout
