"""Synchronize a version mismatch once before the driver launches a run."""

import locale
import os
import sys
import time
from pathlib import Path
from pwd import getpwuid
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from tbhbdev import version
from tbhbdev.agent import transport
from tbhbdev.agent.decisions import remote_host
from tbhbdev.agent.decisions.remote import remote_shell
from tbhbdev.agent.launch.decisions.hosts import select_host
from tbhbdev.agent.launch.decisions.launch import check_retry, same_version
from tbhbdev.agent.model import Invalid
from tbhbdev.install import cli_build, version_check
from tbhbdev.support import process

if TYPE_CHECKING:
    from collections.abc import Sequence
    from typing import NoReturn

    from tbhbdev.agent.model import Host, Settings

_RETRY = "_TBHB_AGENT_VERSION_HEAL"
_INSTALL_TIMEOUT = 300
_REPAIR_TIMEOUT = 600
_FAILED = "install failed"
_PROBE_MARKER = "# tbhbdev-heal-probe\n"
# TemporaryDirectory creates the private cwd under this fixed parent.
_TEMP_ROOT = "/tmp"  # noqa: S108  # nosec B108
_NETWORK_ENV = ("HTTPS_PROXY", "SSL_CERT_FILE", "GIT_SSL_CAINFO")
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


def _run_isolated(argv: list[str], timeout: float) -> process.Result:
    with TemporaryDirectory(dir=_TEMP_ROOT) as cwd:
        return process.run(
            argv,
            cwd=Path(cwd),
            stdin=b"",
            timeout=timeout,
            options=process.Options(env=heal_env(cwd), capture="stdout"),
        )


def read_origin(argv: list[str], timeout: float) -> tuple[int, str]:
    flags = ("-c", "credential.helper=", "-c", "http.extraHeader=")
    try:
        result = _run_isolated([argv[0], *flags, *argv[1:]], timeout)
    except OSError:
        return 1, ""
    if result.returncode is None:
        return 1, ""
    return result.returncode, result.stdout.decode(
        locale.getpreferredencoding(do_setlocale=False), errors="replace"
    )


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


def _main_revision(deadline: float | None = None) -> str:
    timeout = min(version_check.TIMEOUT, _remaining(deadline))
    head = version_check.latest(lambda argv: read_origin(argv, timeout))
    if head is None:
        message = f"cannot read main of {version_check.REPO_URL}"
        raise LookupError(message)
    return head


def _install_host(
    settings: Settings,
    host: Host,
    target: str,
    deadline: float | None = None,
) -> None:
    install = cli_build.script(target, version_check.REPO_URL)
    # SSH drops stdout on a nonzero exit. Carry the status in-band.
    script = remote_shell.PREFIX + f"(\n{install}) || printf '%s\\n' '{_FAILED}'\n"
    summary = transport.shell(
        settings, host, script, timeout=_remaining(deadline)
    ).strip()
    failed = summary.endswith(_FAILED)
    report_install(summary.removesuffix(_FAILED).strip(), failed=failed)


def _install_driver(
    local: str, installed: str, target: str, deadline: float | None = None
) -> None:
    if retrying():
        message = "driver already restarted once"
        raise OSError(message)
    install = cli_build.script(target, version_check.REPO_URL)
    result = _run_isolated(["/bin/sh", "-c", install], _remaining(deadline))
    if result.outcome is process.Outcome.TIMED_OUT:
        message = "local install timed out"
        raise TimeoutError(message)
    if result.outcome is process.Outcome.MISSING:
        message = "local install shell could not start"
        raise FileNotFoundError(message)
    summary = result.stdout.decode(
        locale.getpreferredencoding(do_setlocale=False), errors="replace"
    ).strip()
    report_install(summary, failed=not result.ok)
    restart(f"version mismatch: driver {local!r}; host {installed!r}")


def sync(
    settings: Settings,
    host: Host,
    local: str,
    installed: str,
    deadline: float | None = None,
) -> None:
    """Sync to the driver's commit, falling back to main for unstamped drivers."""
    driver_commit = version_check.parse_stamp(local)
    target = driver_commit or _main_revision(deadline)
    if version_check.parse_stamp(installed) != target:
        _install_host(settings, host, target, deadline)
    if driver_commit is None:
        _install_driver(local, installed, target, deadline)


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
    except (LookupError, OSError) as exc:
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
                head = _main_revision()
                stale = version_check.parse_stamp(before) != head
                if stale:
                    _install_host(settings, host, head)
                if version_check.parse_stamp(local) != head:
                    _install_driver(local, before, head)
                after = _installed(settings, host) if stale else before
                if version_check.parse_stamp(after) != head:
                    print(f"{name}: heal failed: expected {head}, got {after}")
                    failed = True
                    continue
                transport.shell(
                    settings, host, remote_host.repair(host), timeout=_REPAIR_TIMEOUT
                )
                print(f"{name}: after {after}")
            except (Invalid, LookupError, OSError) as exc:
                print(f"{name}: heal failed: {exc}")
                failed = True
                continue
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
        except OSError as exc:
            message = f"{mismatch} (version sync failed: {exc})"
            raise Invalid(message) from None
        return str(mismatch)
    return None
