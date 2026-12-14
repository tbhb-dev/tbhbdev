"""`tbhbdev host check`: one cheap, read-only verdict on this host.

Writes `~/.local/state/tbhbdev/host-fitness.json` and prints a table, or one JSON
line with `--json`. Exit status: 0 when fit, 1 when unfit, 2 when the check failed.
Load, swap and memory pressure hold a host, so it is unfit while any is past its
limit. The admitted-run count is information only.
"""

import argparse
import getpass
import json
import os
import pwd
import socket
import subprocess  # nosec B404
import sys
import tempfile
import time
from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from importlib import import_module, metadata
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev import command, userconfig, version
from tbhbdev.agent import admission, credentials, settings
from tbhbdev.agent import host_tools as agent_host_tools
from tbhbdev.agent.bundle import home as bundle_home
from tbhbdev.agent.decisions import limits, remote_host, repo
from tbhbdev.agent.model import DEFAULT_RUN_MEMORY_MIB, OS, Harness, Host, Invalid
from tbhbdev.host import pressure, repair, setup
from tbhbdev.pinned_tools import pins as tool_pins
from tbhbdev.support import git as git_repo
from tbhbdev.support import host_tools, ssh
from tbhbdev.support.timestamps import utc_offset_now

if TYPE_CHECKING:
    from collections.abc import Callable

    from tbhbdev.support.json import JSON

# Each limit is one constant; change it here.
MAX_COMMITS_BEHIND = 50
MAX_HOURS_BEHIND = 6
MIN_FREE_PERCENT = 15
MAX_INODE_PERCENT = 80
PINS_FILE = "mise.toml"
REPOSITORY = "tbhb-dev/tbhbdev"
REPAIR_FAILURES = ("needs-hands:", "failed:")


@dataclass(frozen=True)
class Check:
    """One verdict. REPAIR is a one-word hint, `none` when OK."""

    name: str
    ok: bool
    value: str
    limit: str
    repair: str = "none"
    detail: dict[str, float | bool | str] | None = None


def _verdict(name: str, value: str, limit: str, repair: str, *, ok: bool) -> Check:
    return Check(name, ok, value, limit, "none" if ok else repair)


def _git(clone: Path, *args: str) -> str:
    done = tool_pins.tool_command(
        ["git", "-C", str(clone), *args],
        env={**os.environ, **git_repo.NO_PROMPT},
        timeout=10,
    )
    if done.returncode:
        raise OSError(done.stderr.strip() or f"git {args[0]} failed")
    return done.stdout


def revision() -> str:
    """The running build, or `unknown`."""
    try:
        return version.line().partition("(")[2].removesuffix(")") or version.UNKNOWN
    except metadata.PackageNotFoundError, OSError, ValueError:
        return version.UNKNOWN


def cli_check() -> Check:
    """The running CLI knows its revision and every command module imports."""
    broken = []
    for module, _ in command.COMMAND_MODULES.values():
        try:
            import_module(module)
        except ImportError, SyntaxError, OSError, ValueError:
            broken.append(module)
    found = revision()
    value = f"cannot import {', '.join(broken)}" if broken else found
    ok = not broken and found != version.UNKNOWN
    return _verdict("cli", value, "known revision", "reinstall-cli", ok=ok)


def clone_check(clone: Path, *, fetch: bool | Callable[[Path], None]) -> Check:
    """The clone has an origin whose main it is not too far behind, after a fetch."""
    limit = f"{MAX_COMMITS_BEHIND} commits, {MAX_HOURS_BEHIND} hours"
    if not clone.is_dir():
        return _verdict("clone", "missing", limit, "fetch-clone", ok=False)
    try:
        if callable(fetch):
            fetch(clone)
        else:
            _git(clone, "remote", "get-url", "origin")
            if fetch:
                _git(clone, "fetch", "-q", "--no-tags", "origin", repair.REFSPEC)
        behind = int(_git(clone, "rev-list", "--count", "main..origin/main"))
        times = _git(clone, "show", "-s", "--format=%ct", "main", "origin/main").split()
        hours = max(0, int(times[1]) - int(times[0])) / 3600 if behind else 0
    except (OSError, ValueError, IndexError) as exc:
        return _verdict("clone", str(exc), limit, "fetch-clone", ok=False)
    ok = behind <= MAX_COMMITS_BEHIND and hours <= MAX_HOURS_BEHIND
    value = f"{behind} commits, {hours:.1f} hours behind"
    return _verdict("clone", value, limit, "fetch-clone", ok=ok)


def tools_check(clone: Path, home: Path) -> Check:
    """Every check tool is installed at the pin in origin/main."""
    limit = f"pins in origin/main:{PINS_FILE}"
    env = {"PATH": ":".join(host_tools.account_path(str(home))), "HOME": str(home)}
    try:
        text = _git(clone, "show", f"origin/main:{PINS_FILE}")
        with tempfile.TemporaryDirectory() as top:
            (Path(top) / PINS_FILE).write_text(text)
            pins, problems = tool_pins.installed_check_tools(Path(top), env, home)
    except (OSError, ValueError, TypeError) as exc:
        value = f"cannot read pins: {exc}"
        return _verdict("tools", value, limit, "fetch-clone", ok=False)
    value = "; ".join(problems.values()) or f"{len(pins)} tools at their pins"
    return _verdict("tools", value, limit, "install-tools", ok=not problems)


def disk_check(home: Path) -> Check:
    """Free space on the home filesystem and the Bazel output root."""
    roots = {"home": home, "bazel": home / ".cache/bazel"}
    stats = {name: os.statvfs(path) for name, path in roots.items() if path.exists()}
    free = {name: 100 * stat.f_bavail / stat.f_blocks for name, stat in stats.items()}
    value = ", ".join(f"{name} {percent:.0f}% free" for name, percent in free.items())
    ok = all(percent >= MIN_FREE_PERCENT for percent in free.values())
    return _verdict("disk", value, f">= {MIN_FREE_PERCENT}% free", "clean-disk", ok=ok)


def inode_check() -> Check:
    """Inode use of the temporary directory, `/tmp` unless TMPDIR says otherwise."""
    stat = os.statvfs(tempfile.gettempdir())
    used = 100 * (stat.f_files - stat.f_ffree) / stat.f_files if stat.f_files else 0
    limit = f"< {MAX_INODE_PERCENT}% used"
    ok = used < MAX_INODE_PERCENT
    return _verdict("tmp-inodes", f"{used:.0f}% used", limit, "clean-tmp", ok=ok)


def _shells(accounts: tuple[str, ...]) -> dict[str, str]:
    """The login shell's name of each of ACCOUNTS that the machine has."""
    shells = {}
    for account in accounts:
        with suppress(KeyError):
            shells[account] = Path(pwd.getpwnam(account).pw_shell).name
    return shells


def _host() -> tuple[Host, int]:
    """This host's entry in the local settings, else the defaults, with the memory."""
    here = socket.gethostname().partition(".")[0]
    try:
        loaded = settings.load()
    except userconfig.ConfigError, OSError, ValueError:
        loaded = None
    memory = loaded.run_memory_mib if loaded else DEFAULT_RUN_MEMORY_MIB
    for host in loaded.hosts if loaded else ():
        if host.name == here:
            return host, memory
    user = getpass.getuser()
    system = OS.MACOS if sys.platform == "darwin" else OS.LINUX
    host = Host(here, system, _shells((user,)).get(user, "sh"), user, (user,))
    return host, memory


def _probe(host: Host) -> str:
    """The launcher's probe, run here."""
    return tool_pins.tool_command(["sh", "-c", remote_host.limits(host)]).stdout


def load_checks() -> list[Check]:
    """Load, swap and memory pressure, which hold the host, and its admitted runs."""
    host, memory = _host()
    text, _ = limits.split_unfit(_probe(host))  # the check writes that verdict
    found, admitted, recent = limits.parse_probe(text)
    if isinstance(found, str):  # reported, but not held: the probe may be what broke
        held = Check(
            "pressure",
            ok=True,
            value=f"unreadable: {found}",
            limit="host limits",
            detail={"unreadable": found},
        )
    else:
        decision = limits.judge(host, found, memory, recent=recent, ignore=False)
        now = pressure.read(found, decision)
        value = (
            f"load {now.load_per_core:g}/core, swap {now.swap_used_percent:g}% used, "
            f"{now.memory_available_kib} KiB available"
        )
        held = _verdict(
            "pressure", value, "host limits", "wait-for-pressure", ok=not now.held
        )
        held = replace(held, detail=asdict(now))
    return [held, Check("admitted", ok=True, value=str(admitted), limit="none")]


def accounts_check() -> Check:
    """Each account of this host has the login shell the settings expect."""
    host, _ = _host()
    drift = setup.account_drift(host, _shells(host.accounts))
    value = "; ".join(drift) or "as expected"
    return _verdict("accounts", value, "settings", "fix-accounts", ok=not drift)


def expected_tools_check(home: Path) -> Check:
    """Every expected tool resolves on the account's path or in mise."""
    search = ":".join(host_tools.account_path(str(home)))
    found = {
        name: _resolve(name, search) or tool_pins.installed_tool(name, home)
        for name in setup.EXPECTED_TOOLS
    }
    missing = setup.missing_tools(found)
    value = f"missing {', '.join(missing)}" if missing else "all present"
    return _verdict(
        "expected-tools",
        value,
        "tools of the settings",
        "install-tools",
        ok=not missing,
    )


def run_all(
    clone: Path, home: Path, *, fetch: bool | Callable[[Path], None]
) -> list[Check]:
    return [
        cli_check(),
        clone_check(clone, fetch=fetch),
        tools_check(clone, home),
        disk_check(home),
        inode_check(),
        accounts_check(),
        expected_tools_check(home),
        *load_checks(),
    ]


def _all_checks(
    clone: Path, home: Path, *, fetch: bool | Callable[[Path], None]
) -> list[Check]:
    return [
        *run_all(clone, home, fetch=fetch),
        *_harness_checks(clone, home),
        _push_credential_check(),
    ]


def write(path: Path, data: JSON) -> None:
    """Replace PATH with DATA as JSON, so a reader never sees half a file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=".host-fitness-")
    try:
        with os.fdopen(fd, "w") as out:
            json.dump(data, out)
        Path(name).replace(path)
    finally:
        Path(name).unlink(missing_ok=True)


def _attempt_repair(clone: Path, hint: str, action: Callable[[Path], str]) -> str:
    try:
        return action(clone)
    except TimeoutError:
        return f"failed: {hint} timed out"
    except OSError as exc:
        reason = str(exc)
        return reason if reason.startswith(REPAIR_FAILURES) else f"failed: {hint}"


def _repair_results(
    clone: Path, before: list[Check], *, dry_run: bool, admitted: int
) -> dict[str, str]:
    hints = {check.repair for check in before if not check.ok}
    if "install-tools" in hints:
        hints.add("fetch-clone")
    results = {hint: f"not repaired: {hint}" for hint in hints}
    if admitted:
        return results
    for hint, action in (
        ("fetch-clone", repair.fetch_clone),
        ("install-tools", repair.install_tools),
    ):
        if hint not in hints:
            continue
        if dry_run:
            results[hint] = f"would run: {hint}"
        elif hint != "install-tools" or results["fetch-clone"] == "repaired":
            results[hint] = _attempt_repair(clone, hint, action)
    return results


def _print_repair(
    rows: list[tuple[Check, Check, str]], *, fit: bool, deferred: str, json_output: bool
) -> None:
    if json_output:
        checks = [
            {"before": asdict(old), "after": asdict(new), "repair": result}
            for old, new, result in rows
        ]
        print(json.dumps({"fit": fit, "status": deferred, "checks": checks}))
        return
    if deferred:
        print(deferred)
        return
    for old, new, result in rows:
        first, last = ("ok" if check.ok else "FAIL" for check in (old, new))
        row = f"{old.name:<10} {first} {old.value} -> {last} {new.value}  {result}"
        print(row.rstrip())


_FITNESS_FILE = ".local/state/tbhbdev/host-fitness.json"


def _write_fitness(home: Path, checks: list[Check], start: float) -> JSON:
    report: JSON = {
        "checked_at": utc_offset_now(),
        "revision": revision(),
        "fit": all(check.ok for check in checks),
        "seconds": round(time.monotonic() - start, 2),
        "checks": [asdict(check) for check in checks],
    }
    write(home / _FITNESS_FILE, report)
    return report


def _repair(
    clone: Path, home: Path, *, dry_run: bool, json_output: bool, start: float
) -> int:
    host, _ = _host()
    admitted, _ = admission.active_count(admission.ROOT, host.accounts)
    fetch = False if admitted or dry_run else repair.refresh_clone
    before = _all_checks(clone, home, fetch=fetch)
    result = _repair_results(clone, before, dry_run=dry_run, admitted=admitted)
    deferred = f"deferred: {admitted} admitted" if admitted else ""
    after = _all_checks(clone, home, fetch=False) if fetch else before
    fit = all(check.ok for check in after)
    failed = any(value.startswith(REPAIR_FAILURES) for value in result.values())
    if not dry_run and not admitted and (not fit or not failed):
        _write_fitness(home, after, start)
    rows = [
        (old, new, result.get("fetch-clone" if old.name == "clone" else old.repair, ""))
        for old, new in zip(before, after, strict=True)
    ]
    _print_repair(rows, fit=fit, deferred=deferred, json_output=json_output)
    return int(bool(admitted) or not fit or failed)


def _resolve(name: str, search: str) -> str | None:
    with suppress(Invalid, OSError):
        return host_tools.resolve(name, search, follow_symlinks=False)
    return None


def _harness_checks(clone: Path, home: Path) -> list[Check]:
    pinned: dict[str, str] = {}
    with suppress(Invalid):
        _, pinned = agent_host_tools.pinned_check_tools(clone, home)
    bundle_bin = bundle_home.bin_dir()
    shipped = () if bundle_bin is None else (str(bundle_bin),)
    search = agent_host_tools.harness_path(
        ":".join(host_tools.account_path(str(home))), shipped, pinned
    )
    checks: list[Check] = []
    for harness in Harness:
        executable = _resolve(harness.value, search)
        checks.append(
            _verdict(
                f"harness-{harness.value}",
                executable or "unavailable",
                "executable",
                "install-harness",
                ok=executable is not None,
            )
        )
    return checks


def _push_credential_check() -> Check:
    usable = False
    with suppress(userconfig.ConfigError, Invalid):
        account = getpass.getuser()
        references = next(
            (c for c in settings.load().credentials if c.account == account), None
        )
        if references is not None:
            usable = bool(credentials.push_token(REPOSITORY, references))
    return _verdict(
        "push-credential",
        "available" if usable else "unavailable",
        "usable by build runs",
        "configure-push-credential",
        ok=usable,
    )


def _probe_remote(host_name: str, remote: str) -> int:
    host = next(
        (host for host in settings.load().hosts if host.name == host_name), None
    )
    if host is None:
        message = f"host {host_name!r} isn't configured"
        raise Invalid(message)
    code, output, stderr = ssh.probe(
        host.name, remote, account=host.account, login_shell=host.shell
    )
    sys.stdout.write(output.decode(errors="replace"))
    sys.stderr.write(stderr.decode(errors="replace"))
    return code


def main(argv: list[str], prog: str) -> int:
    parser = argparse.ArgumentParser(prog=prog)
    subparsers = parser.add_subparsers(dest="verb", required=True)
    for verb, option in (("check", "--no-fetch"), ("repair", "--dry-run")):
        subparser = subparsers.add_parser(verb)
        subparser.add_argument("--json", action="store_true")
        subparser.add_argument(option, action="store_true")
    probe_parser = subparsers.add_parser("probe")
    probe_parser.add_argument("host")
    probe_parser.add_argument("remote")
    args = parser.parse_args(argv)
    home, start = Path.home(), time.monotonic()
    try:
        if args.verb == "probe":
            return _probe_remote(args.host, args.remote)
        clone = Path(repo.clone_path(home, REPOSITORY))
        if args.verb == "repair":
            return _repair(
                clone, home, dry_run=args.dry_run, json_output=args.json, start=start
            )
        found = _all_checks(clone, home, fetch=not args.no_fetch)
        report = _write_fitness(home, found, start)
    except (
        userconfig.ConfigError,
        OSError,
        ValueError,
        subprocess.SubprocessError,
    ) as exc:
        line = " ".join(str(exc).splitlines())
        print(f"{prog}: {line}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report))
    else:
        for check in found:
            print(f"{'ok  ' if check.ok else 'FAIL'} {check.name:<10} {check.value}")
        print(f"fit={report['fit']} {report['seconds']}s")
    return 0 if report["fit"] else 1
