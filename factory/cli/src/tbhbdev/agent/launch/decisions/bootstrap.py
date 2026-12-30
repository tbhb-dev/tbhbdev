"""Commands for receiving, starting, and removing the CLI bundle."""

import shlex
from typing import TYPE_CHECKING

from tbhbdev.agent.decisions import runfiles_names
from tbhbdev.agent.decisions.remote.remote_shell import (
    ENSURE_RUN_DIR,
    PREFIX,
    ROOT,
    owned,
    socket_root,
)
from tbhbdev.agent.model import NAME, Invalid

if TYPE_CHECKING:
    from tbhbdev.agent.model import Host, Profile

_ENTRY_POINTS = r""""$cli/venv/bin/python" -I - "$cli" <<'PY'
import shlex
import sys
import sysconfig
from pathlib import Path

cli = Path(sys.argv[1])
site = Path(sysconfig.get_path("purelib"))
(site / "tbhbdev-bundle.pth").write_text(f"{cli / 'lib'}\n", encoding="utf-8")
python = shlex.quote(str(cli / "venv/bin/python"))
entry = cli / "bin" / "tbhbdev"
entry.write_text(
    f'#!/bin/sh\nexec {python} -I -m tbhbdev "$@"\n', encoding="utf-8"
)
entry.chmod(0o700)
admin = cli / "venv/bin/tbhb-op-admin"
main = "from tbhbdev.guard.op.admin import main; raise SystemExit(main())"
admin.write_text(
    f'#!/bin/sh\nexec {python} -I -c {shlex.quote(main)} "$@"\n', encoding="utf-8"
)
admin.chmod(0o700)
PY
"""


def _cli_path(name: str) -> str:
    if not NAME.fullmatch(name):
        message = f"run name {name!r} must match {NAME.pattern}"
        raise Invalid(message)
    return f"$d/{name}.cli"


def _check_digest(sha256: str, path: str = "$archive") -> str:
    return f"""if command -v sha256sum >/dev/null 2>&1; then
    digest=$(sha256sum < "{path}")
else
    digest=$(shasum -a 256 < "{path}")
fi
test "${{digest%% *}}" = {shlex.quote(sha256)} || exit 65
"""


def secure_scan(name: str, sha256: str) -> str:
    """Restrict the received scan config to its owner, then check its digest."""
    path = f"$d/{name}{runfiles_names.SCAN_CONFIG}"
    return f"""test ! -L "{path}" && test -f "{path}" || exit 65
chmod 600 "{path}"
""" + _check_digest(sha256, path)


def verify(cli: str, sha256: str) -> str:
    """Verify the retained archive and restore its library before launch."""
    return (
        f"""set -e
cli="{cli}"
archive="$cli/bundle.tar"
test ! -L "$archive" && test -f "$archive" || exit 65
"""
        + _check_digest(sha256)
        + """rm -rf "$cli/lib"
mkdir "$cli/lib"
tar -xf "$archive" -C "$cli/lib"
"""
    )


def receive(
    name: str, sockets_dir: str, sha256: str, python: str, *, scan_sha256: str
) -> str:
    cli = _cli_path(name)
    return (
        socket_root(sockets_dir)
        + f"""tmux_state has-session ag-{name}
test "$present" -eq 0 || exit 73
"""
        + ENSURE_RUN_DIR
        + f"""# Claim the name before extracting any input.
IFS= read -r given || exit 73
test -n "$given" || exit 73
set -C
for p in "$d/{name}."*; do
    # A launcher on this machine keeps its own record in the same folder.
    if test "$p" = "$d/{name}.json"; then continue; fi
    if test -e "$p" || test -L "$p"; then exit 73; fi
done
( printf '%s\\n' "$given" > "$d/{name}.owner" ) || exit 73
set -e
tar -xf - -C "$d"
archive="{cli}.tar"
safe_file "$archive"
"""
        + secure_scan(name, scan_sha256)
        + _check_digest(sha256)
        + f"""cli="{cli}"
mkdir "$cli"
trap 'rm -rf "$cli"' EXIT
mv "$archive" "$cli/bundle.tar"
mkdir "$cli/lib" "$cli/bin"
tar -xf "$cli/bundle.tar" -C "$cli/lib"
uv venv --python {shlex.quote(python)} "$cli/venv"
uv pip install --python "$cli/venv/bin/python" -r "$cli/lib/requirements.txt"
"""
        + _ENTRY_POINTS
        + "trap - EXIT\n"
    )


def start(
    name: str,
    sockets_dir: str,
    host_name: str,
    digests: tuple[str, str],
    *,
    steer: bool = False,
) -> tuple[str, ...]:
    """Start the bundle from DIGESTS, reading the owner and ship time on stdin.

    A tmux server that already runs doesn't give a new session the variables of its
    caller, so the command names the state folder itself.
    """
    sha256, scan_sha256 = digests
    cli = _cli_path(name)
    command = shlex.join(
        (
            "agent",
            "run",
            name,
            "--host",
            host_name,
            "--owned",
            "--cli-sha256",
            sha256,
            "--scan-sha256",
            scan_sha256,
        )
    )
    if steer:
        command += " --steer"
    script = (
        owned(name)
        + "IFS= read -r bundle_seconds || exit 65\n"
        + socket_root(sockets_dir)
        + verify(cli, sha256)
        + f'tmux -S "$s/agents" -f /dev/null new-session -d -s ag-{name} '
        + '/usr/bin/env "TBHBDEV_CLI_BUNDLE_SECONDS=$bundle_seconds" '
        + '${XDG_STATE_HOME:+"XDG_STATE_HOME=$state"} '
        + f'"{cli}/bin/tbhbdev" {command}'
    )
    return ("/bin/sh", "-c", script)


def check_slot(name: str, host: Host, profile: Profile, sha256: str) -> str:
    cli = _cli_path(name)
    arguments = shlex.join(
        (host.name, profile, str(host.max_concurrent_runs), "--", *host.accounts)
    )
    return (
        "# tbhbdev-check-slot\n"
        + PREFIX
        + ROOT
        + verify(cli, sha256)
        + f'exec "{cli}/bin/tbhbdev" agent check-slot {arguments}\n'
    )


def remove_cli(name: str) -> str:
    return PREFIX + ROOT + f'rm -rf "{_cli_path(name)}"\n'
