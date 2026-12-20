"""Build and verify a uv tool environment before switching the live entry point."""

import inspect
import shlex

from tbhbdev.support import resolve

# This program runs even when the host's installed CLI cannot be imported.
_INSTALL = r"""
import fcntl
import os
import plistlib
import pwd
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import time
import tomllib
import traceback
from pathlib import Path
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

SHA = r"[0-9a-f]{40}"


def requirement(row):
    name = row["name"]
    if row.get("extras"):
        name += "[" + ",".join(row["extras"]) + "]"
    if "editable" in row:
        return ["--with-editable", str(Path(row["editable"]).resolve())]
    url = row.get("url")
    fragments = {}
    if "git" in row:
        git = urlsplit(row["git"])
        options = dict(parse_qsl(git.query))
        ref = git.fragment or next(
            (options[key] for key in ("rev", "branch", "tag") if key in options), ""
        )
        path = git.path + ("@" + quote(ref, safe="/") if ref else "")
        url = "git+" + urlunsplit(git._replace(path=path, query="", fragment=""))
        fragments = {key: options[key] for key in ("subdirectory", "lfs", "path")
                     if key in options}
    for key in ("path", "directory"):
        if key in row:
            url = Path(row[key]).absolute().as_uri()
    if "subdirectory" in row:
        fragments["subdirectory"] = row["subdirectory"]
    if url and fragments:
        url += ("&" if "#" in url else "#") + urlencode(fragments, safe="/")
    pin = f" @ {url}" if url else row.get("specifier", "")
    marker = f" ; {row['marker']}" if row.get("marker") else ""
    return ["--with", name + pin + marker]


# Workspace libraries the CLI imports. Outside the monorepo they come from git.
LIBRARIES = {"tbhb-telemetry": "lib/telemetry", "tbhb-semconv": "lib/semconv"}


def extras(entry):
    # The installer re-supplies the CLI and its libraries from the target revision.
    skipped = {"tbhbdev", *LIBRARIES}
    receipt = entry.resolve().parent.parent / "uv-receipt.toml"
    if not receipt.is_file():
        return []
    rows = tomllib.loads(receipt.read_text())["tool"]["requirements"]
    return [
        arg for row in rows
        if re.sub(r"[-_.]+", "-", row["name"]).lower() not in skipped
        for arg in requirement(row)
    ]


def replace_link(link, target):
    staged = link.with_name(f".{link.name}.{secrets.token_hex(8)}")
    staged.symlink_to(target)
    try:
        os.replace(staged, link)
    finally:
        staged.unlink(missing_ok=True)


def output(entry, *args):
    return subprocess.check_output([entry, *args], text=True).strip()


def stamp(entry):
    found = re.fullmatch(r"tbhbdev \S+ \((" + SHA + r")\)", output(entry, "--version"))
    return found[1] if found else "unknown"


def prune(builds, entry, previous):
    admitted = subprocess.run(
        [entry, "agent", "admitted"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        check=False,
    )
    if admitted.returncode != 0 or admitted.stdout.split()[:1] != ["0"]:
        return
    candidates = [
        path for path in builds.iterdir()
        if re.fullmatch(SHA, path.name) and not path.is_symlink() and path.is_dir()
    ]
    pinned = (entry.resolve(), previous.resolve())
    candidates.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    candidates.sort(key=lambda path: any(p.is_relative_to(path) for p in pinned),
                    reverse=True)
    for old in candidates[3:]:
        shutil.rmtree(old)


def libraries(revision, repo_url):
    rows = (
        {"name": name, "git": f"{repo_url}@{revision}", "subdirectory": path}
        for name, path in LIBRARIES.items()
    )
    return [arg for row in rows for arg in requirement(row)]


def install_admin(admin, live):
    python = shlex.quote(str(admin.with_name("python")))
    home = Path.home()
    owner = pwd.getpwuid(os.getuid()).pw_name == "opadmin"
    entries = [(admin.name, "authorize"), ("op-admin-signin", "signin")]
    for name, function in entries if owner else [(admin.name, "main")]:
        path = admin.with_name(name)
        main = f"import tbhbdev.guard.op.admin as a; raise SystemExit(a.{function}())"
        clean = "/usr/bin/env -i HOME=/Users/opadmin PATH=/usr/bin:/bin "
        prefix = clean if owner else ""
        cmd = f"{prefix}{python} -I -c {shlex.quote(main)}"
        path.write_text(f'#!/bin/sh\nexec {cmd} "$@"\n')
        path.chmod(0o700)
        if owner:
            replace_link(live.with_name(name), path)
    if owner:
        return
    base = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
    config = base / "tbhbdev/config.toml"
    if sys.platform != "darwin" or not config.exists():
        return
    settings = tomllib.loads(config.read_text()).get("op", {})
    if not settings.get("admin_email"):
        return
    state = home / ".local/state/tbhb/guard"
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    label = "dev.tbhb.op-admin-keepalive"
    plist = home / "Library/LaunchAgents" / (label + ".plist")
    plist.parent.mkdir(parents=True, exist_ok=True)
    probe = r'''if "$1" whoami >/dev/null 2>&1; then
    status=success
else
    status="session lapsed: run /Users/opadmin/.local/bin/op-admin-signin once"
fi
printf '%s %s\n' "$(/bin/date -u +%FT%TZ)" "$status" >> "$2"
'''
    plist.write_bytes(plistlib.dumps({
        "Label": label, "StartInterval": 600,
        "ProgramArguments": ["/bin/sh", "-c", probe, label, str(admin),
                             str(state / "op-admin-keepalive.log")],
        "EnvironmentVariables": {"XDG_CONFIG_HOME": str(config.parent.parent)},
    }))
    domain = f"gui/{os.getuid()}"
    subprocess.run(["/bin/launchctl", "bootout", f"{domain}/{label}"], check=False)
    # launchd can still be unloading the old job when bootout returns.
    for attempt in range(11):
        result = subprocess.run(["/bin/launchctl", "bootstrap", domain, plist],
                                check=attempt == 10)
        if not result.returncode:
            break
        time.sleep(0.2)


def install(revision, source, repo_url, live, builds, log, lock):
    build = builds / revision
    entry = build / "bin/tbhbdev"
    verified = build / ".verified"
    old = live.resolve()
    already_live = old.is_relative_to(build)
    if build.is_symlink():
        raise ValueError("build directory is a symlink")
    if not already_live and not verified.is_file():
        cwd = Path.cwd()
        top = next((p for p in (cwd, *cwd.parents) if (p / ".git").exists()), cwd)
        uv = resolve("uv", top)
        # uv entry points contain absolute paths. Retry unfinished builds in place.
        if build.exists():
            shutil.rmtree(build)
        env = dict(
            os.environ, UV_TOOL_DIR=str(build), UV_TOOL_BIN_DIR=str(entry.parent)
        )
        # Keep the lock held if uv outlives a cancelled installer.
        subprocess.run(
            [
                uv, "tool", "install", "--no-config",
                # [tool.uv.sources] names the workspace, which a git build lacks.
                "--no-sources", source,
                *libraries(revision, repo_url), *extras(live),
            ],
            env=env, stdout=log, stderr=log, check=True, pass_fds=(lock.fileno(),),
        )
    elif not already_live and extras(live) != extras(entry):
        raise ValueError("retained build has different extra requirements")
    if stamp(entry) != revision:
        raise ValueError("new entry point did not report the requested revision")
    admin = entry.resolve().with_name("tbhb-op-admin")
    # Rewrite the hook files first so the probe covers what sessions will load.
    run_candidate(entry, "install", "--hooks-only", log=log)
    run_candidate(entry, "guard-gh-poll", log=log, payload="{}\n")
    install_admin(admin, live)
    previous = builds / "previous"
    if not already_live:
        verified.touch()
        os.utime(build, None)
        live.parent.mkdir(parents=True, exist_ok=True)
        if old.is_file():
            replace_link(previous, old)
        replace_link(live, entry)
    return entry, previous


def run_candidate(entry, *args, log, payload=""):
    result = subprocess.run(
        [entry, *args], input=payload, stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT, text=True, check=False,
    )
    log.write(result.stdout)
    if result.returncode:
        raise ValueError(
            f"{' '.join(args)} exited {result.returncode}: {result.stdout.strip()}"
        )


def prune_builds(entry, builds, previous, log):
    try:
        prune(builds, entry, previous)
    except (OSError, subprocess.SubprocessError):
        traceback.print_exc(file=log)


def main(revision, source, repo_url):
    started = time.monotonic()
    home = Path.home()
    live = home / ".local/bin/tbhbdev"
    builds = (home / ".local/share/tbhbdev/builds").resolve()
    log_path = home / ".local/state/tbhbdev/install-cli.log"
    before = after = "unknown"
    result = "failed"
    try:
        if not re.fullmatch(SHA, revision):
            raise ValueError("revision must be a full commit SHA")
        for key in ("PYTHONHOME", "PYTHONPATH"):
            os.environ.pop(key, None)
        os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        builds.mkdir(parents=True, exist_ok=True)
        with log_path.open("a") as log, (builds / ".lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            print(f"Installing {revision}", file=log, flush=True)
            try:
                before = after = stamp(live)
            except (OSError, subprocess.SubprocessError):
                traceback.print_exc(file=log)
            try:
                entry, previous = install(
                    revision, source, repo_url, live, builds, log, lock
                )
                after = revision
                prune_builds(entry, builds, previous, log)
                result = "ok"
            except (Exception, SystemExit) as exc:
                print(f"tbhbdev install cli: {exc} (log: {log_path})", file=sys.stderr)
                traceback.print_exc(file=log)
    finally:
        print(f"{before} {after} {result} {time.monotonic() - started:.1f}s")
    return result != "ok"


sys.exit(main(*sys.argv[1:]))
"""


def script(revision: str, repo_url: str) -> str:
    """Return the standalone installer for the account that executes it."""
    source = f"git+{repo_url}@{revision}#subdirectory=factory/cli"
    args = shlex.join((revision, source, repo_url))
    resolver = inspect.getsource(resolve)
    return (
        "python=python3\n"
        'if ! "$python" -I -c "import tomllib" >/dev/null 2>&1; then\n'
        '    entry=$(readlink "$HOME/.local/bin/tbhbdev") ||\n'
        '        { echo "unknown unknown failed 0.0s"; exit 1; }\n'
        '    bin=$(dirname "$entry")\n'
        '    python="$bin/python"\n'
        '    if ! test -x "$python"; then python="$bin/../tbhbdev/bin/python"; fi\n'
        '    test -x "$python" || { echo "unknown unknown failed 0.0s"; exit 1; }\n'
        "fi\n"
        f"exec \"$python\" -I - {args} <<'PY'\n{resolver}{_INSTALL}PY\n"
    )
