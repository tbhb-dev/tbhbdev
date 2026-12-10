"""Prepare a launch and transfer it to the selected host."""

import errno
import locale
import os
import re
import secrets
import shlex
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid7

from tbhbdev import telemetry
from tbhbdev.agent.decisions import repo
from tbhbdev.agent.decisions.remote import remote_shell
from tbhbdev.agent.launch import launcher, usage
from tbhbdev.agent.launch.decisions import launch as plan
from tbhbdev.agent.launch.decisions.hosts import select_host
from tbhbdev.agent.launch.decisions.launcher import check as check_launcher
from tbhbdev.agent.launch.decisions.metadata import Run, check_name
from tbhbdev.agent.metadata import (
    metadata_path,
)
from tbhbdev.agent.model import Invalid, Profile
from tbhbdev.agent.worktree import errors as worktree_errors
from tbhbdev.support import process, ssh

if TYPE_CHECKING:
    import argparse

    from tbhbdev.agent.model import Host, Settings


_LOOKUP_SECONDS = 30
_LABEL_LIMIT = 63
_ID_DIGITS = 8
_NOT_LABEL = re.compile(r"[^a-z0-9]+")
# The launching account's HTTPS credential: `gh` reads its own config.
_CREDENTIAL_HELPER = "credential.helper=!gh auth git-credential"
_LOOKUP_ENV = (
    "HOME",
    "GH_CONFIG_DIR",
    "XDG_CONFIG_HOME",
    "HTTPS_PROXY",
    "SSL_CERT_FILE",
    "GIT_SSL_CAINFO",
)


def listing(repository: str, ref: str) -> str:
    """The `ls-remote` lines for REF and its peeled tag, as the launching account."""
    git_host, owner, project = repo.parts(repository)
    url = f"https://{git_host}/{owner}/{project}.git"
    command = [
        ssh.executable("git"),
        *shlex.split(remote_shell.GIT_FLAGS)[1:],
        "-c",
        _CREDENTIAL_HELPER,
        "ls-remote",
        "--exit-code",
        "--",
        url,
        ref,
        ref + "^{}",
    ]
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
    done = process.run(
        command,
        cwd=Path("/"),
        timeout=_LOOKUP_SECONDS,
        options=process.Options(env=env),
    )
    if done.outcome is process.Outcome.TIMED_OUT:
        message = f"ref lookup timed out after {_LOOKUP_SECONDS} seconds"
        raise Invalid(message)
    if done.outcome is process.Outcome.MISSING:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), command[0])
    encoding = locale.getpreferredencoding(do_setlocale=False)
    if done.returncode:
        detail = (
            worktree_errors.safe_stderr_detail(done.stderr.decode(encoding))
            or "no error output"
        )
        message = f"ref lookup failed ({done.returncode}): {detail}"
        raise Invalid(message)
    return done.stdout.decode(encoding)


def run_slug(name: str, run_id: str) -> str:
    """A DNS label: the shortened NAME and the random tail of RUN_ID."""
    tail = run_id.replace("-", "")[-_ID_DIGITS:]
    room = _LABEL_LIMIT - _ID_DIGITS - 1
    short = _NOT_LABEL.sub("-", name.lower()).strip("-")[:room].rstrip("-")
    return f"{short or 'run'}-{tail}"


def prepare(
    settings: Settings, args: argparse.Namespace, *, host: Host | None = None
) -> Run:
    check_name(args.name)
    if host is None:
        host = select_host(settings, args.host, args.account)
    reviewer = plan.check_options(args, Profile(args.profile))
    launched_by = launcher.session(args.worker_workflow, settings.worker_path)
    if reviewer:
        check_launcher(launched_by[0])
    run = plan.launch_request(settings, args, host)
    run = plan.check(
        run,
        settings,
        host,
        existing_name=args.name if metadata_path(args.name).exists() else None,
        ref=args.ref,
    )
    usage.check_launch_usage(run)
    result = Run(
        args.name,
        host,
        run,
        datetime.now(UTC).isoformat(),
        secrets.token_hex(16),
    )
    result.run_id = str(uuid7())
    result.run_slug = run_slug(args.name, result.run_id)
    result.launched_by = launched_by
    result.ignore_limits = args.ignore_limits
    return result


def launch_attributes(run: Run) -> None:
    telemetry.attributes(
        **{
            "tbhb.agent.host": run.host.name,
            "tbhb.agent.harness": run.request.harness.value,
            "tbhb.agent.model": run.request.model,
            "tbhb.agent.profile": run.request.profile.value,
            "tbhb.run.id": run.name,
        }
    )
