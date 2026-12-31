"""Git commands and the GitHub `tbhb-dev` origin check."""

import base64
import os
import re
import subprocess  # nosec B404
lazy from pathlib import Path

from tbhbdev.support.model import Invalid

# git@github.com:tbhb-dev/x, ssh://git@github.com/tbhb-dev/x(.git) and
# https://github.com/tbhb-dev/x, with an optional user, port and trailing slash,
# and whitespace around it.
#
# One POSIX ERE serves both checks, so they can't drift. The identity git hook
# shims, which have to work without tbhbdev, grep a whole origin with it under
# LC_ALL=C. Python matches a whole origin against it, with [:space:] spelled \s,
# under re.ASCII so the classes and the case folding are the C locale's.
TBHB_DEV_ORIGIN_ERE = (
    r"[[:space:]]*"
    r"((https|ssh|git\+ssh)://([^@/[:space:]]+@)?(ssh\.)?github\.com(:[0-9]+)?/"
    r"|[^@/:[:space:]]+@github\.com:)tbhb-dev/[^/[:space:]]+/?"
    r"[[:space:]]*"
)
TBHB_DEV_ORIGIN = re.compile(
    TBHB_DEV_ORIGIN_ERE.replace("[:space:]", r"\s"), re.IGNORECASE | re.ASCII
)


def git(
    *args: str, cwd: Path | None = None, executable: str = "git"
) -> tuple[int, str]:
    """Run git; return its exit code and stdout without trailing newlines.

    A `cwd` that no longer exists is exit 128, git's own status for a
    directory it can't use.
    """
    try:
        result = subprocess.run(  # nosec B603 B607
            [executable, *args],
            capture_output=True,
            text=True,
            cwd=cwd,
            check=False,
        )
    except OSError:
        return 128, ""
    return result.returncode, result.stdout.strip("\n")


GIT_OVERRIDES = (
    "gc.auto=0",
    "transfer.fsckObjects=true",
    "maintenance.auto=false",
    "core.hooksPath=/dev/null",
    "core.fsmonitor=false",
    "core.sshCommand=ssh",
    "protocol.ext.allow=never",
    "core.pager=cat",
    "credential.helper=",
    "core.askPass=",
    "protocol.file.allow=user",
    "remote.origin.uploadpack=git-upload-pack",
    "fetch.recurseSubmodules=false",
    "submodule.recurse=false",
)


def git_token_env(token: str | None) -> dict[str, str]:
    """Pass an HTTP token to Git without exposing it in the argument list."""
    if token is None:
        return {}
    basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
    return {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.extraheader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Basic {basic}",
    }


# Git must fail rather than ask a person for credentials.
NO_PROMPT = {"GIT_TERMINAL_PROMPT": "0"}


def hardened_env(path: str) -> dict[str, str]:
    """A Git child environment with no prompts, system or global config."""
    env = {key: os.environ[key] for key in ("HOME", "LANG") if key in os.environ}
    env.update(NO_PROMPT)
    env.update(
        PATH=path,
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL="/dev/null",
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_NO_LAZY_FETCH="1",
        GIT_ASKPASS="/bin/false",
        SSH_ASKPASS="/bin/false",
    )
    return env


def hardened_command(
    clone: Path, *args: str, executable: str, path: str, token: str | None = None
) -> tuple[list[str], dict[str, str], int]:
    """The hardened command, environment and timeout that run `args` on `clone`."""
    env = hardened_env(path)
    env.update(git_token_env(token))
    command = [executable]
    command += [item for value in GIT_OVERRIDES for item in ("-c", value)]
    directory = clone / ".git"
    command += (
        ["--git-dir", str(directory), "--work-tree", str(clone)]
        if directory.is_dir()
        else ["--git-dir", str(clone)]
    )
    # A moved repository answers with a redirect, and the owner gate checks only
    # the requested name, so an online command never follows one.
    offline = [*command, "-c", "protocol.allow=never"]
    online = args[0] in ("fetch", "ls-remote")
    invocation = [*command, "-c", "http.followRedirects=false"] if online else offline
    # A loaded host needs minutes for the commands that write the checkout.
    slow = args[0] in ("fetch", "clone", "worktree", "checkout")
    timeout = 300 if slow else 30
    if args[0] == "init":
        return [*invocation, *args], env, timeout
    query = ("config", "--null", "--name-only", "--get-regexp", r"^(filter|merge)\.")
    try:
        keys = subprocess.check_output(  # nosec B603
            [*offline, *query],
            env=env,
            cwd="/",
            text=True,
            stderr=subprocess.PIPE,
            timeout=30,
        )
    except subprocess.CalledProcessError as exc:
        if exc.returncode != 1:
            raise
        keys = ""
    return [*invocation, *driver_overrides(keys), *args], env, timeout


def run_git(
    clone: Path, *args: str, executable: str, path: str, token: str | None = None
) -> str:
    """Run `executable` as Git on `clone` with hardened options; return stdout."""
    command, env, timeout = hardened_command(
        clone, *args, executable=executable, path=path, token=token
    )
    try:
        return subprocess.check_output(  # nosec B603
            command,
            env=env,
            cwd="/",
            text=True,
            stderr=subprocess.PIPE,
            timeout=timeout,
        ).strip()
    except subprocess.TimeoutExpired as exc:
        # Name the command and the limit; a preparation error shows stderr.
        message = f"git {args[0]} ran out of time after {timeout} seconds"
        raise subprocess.TimeoutExpired(
            exc.cmd, timeout, output=exc.output, stderr=message
        ) from None


def read_bytes(clone: Path, *args: str, executable: str, path: str) -> bytes:
    """Like `run_git`, but return the exact bytes of stdout.

    Raises:
        Invalid: Git can't run, fails or takes too long.
    """
    try:
        command, env, timeout = hardened_command(
            clone, *args, executable=executable, path=path
        )
        return subprocess.check_output(  # nosec B603
            command, env=env, cwd="/", stderr=subprocess.PIPE, timeout=timeout
        )
    except (OSError, subprocess.SubprocessError) as exc:
        message = f"git {args[0]} failed in {clone}"
        raise Invalid(message) from exc


def driver_overrides(keys: str) -> list[str]:
    values: list[str] = []
    for key in dict.fromkeys(keys.split("\0")):
        group, _, field = key.rpartition(".")
        if group.startswith("filter."):
            values.extend(f"{group}.{name}=" for name in ("smudge", "clean", "process"))
            values.append(f"{group}.required=false")
        elif group.startswith("merge.") and field == "driver":
            values.append(f"{group}.driver=")
    return [item for value in dict.fromkeys(values) for item in ("-c", value)]


def is_tbhb_dev_url(url: str) -> bool:
    """Whether a remote URL names a repository of the GitHub tbhb-dev org."""
    return TBHB_DEV_ORIGIN.fullmatch(url) is not None


def in_tbhb_dev(cwd: Path | None = None) -> bool:
    """Whether `cwd` is in a repository whose origin is a tbhb-dev repository."""
    code, url = git("remote", "get-url", "--push", "origin", cwd=cwd)
    return code == 0 and is_tbhb_dev_url(url)
