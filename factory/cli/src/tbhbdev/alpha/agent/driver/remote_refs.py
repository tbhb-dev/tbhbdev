"""List a review ref on the launching side, which can read private repositories."""

import os
import shlex
import subprocess  # nosec B404

from tbhbdev.alpha.agent import transport, worktree_errors
from tbhbdev.alpha.agent.decisions import repo
from tbhbdev.alpha.agent.decisions.remote_shell import GIT_FLAGS
from tbhbdev.alpha.agent.model import Invalid

LOOKUP_SECONDS = 30


def listing(repository: str, ref: str) -> str:
    """The `ls-remote` lines for REF and its peeled tag, as the launching account."""
    git_host, owner, project = repo.parts(repository)
    url = f"git@{git_host}:{owner}/{project}.git"
    command = (
        transport.executable("git"),
        *shlex.split(GIT_FLAGS)[1:],
        "ls-remote",
        "--exit-code",
        "--",
        url,
        ref,
        ref + "^{}",
    )
    env = {
        key: os.environ[key] for key in ("HOME", "SSH_AUTH_SOCK") if key in os.environ
    }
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
        SSH_ASKPASS="/bin/false",
        GIT_SSH_COMMAND="ssh -o BatchMode=yes",
    )
    try:
        done = subprocess.run(  # nosec B603
            command,
            env=env,
            cwd="/",
            capture_output=True,
            text=True,
            timeout=LOOKUP_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired:
        message = f"ref lookup timed out after {LOOKUP_SECONDS} seconds"
        raise Invalid(message) from None
    if done.returncode:
        detail = worktree_errors.safe_stderr_detail(done.stderr) or "no error output"
        message = f"ref lookup failed ({done.returncode}): {detail}"
        raise Invalid(message)
    return done.stdout
