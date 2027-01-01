"""The `tbhbdev` commands that are lazy-loaded from other modules.

These commands are interim. They may change or go away without notice, and
only the tbhb-dev harness hooks and agents in tbhb-dev repositories should
call them.
"""

import importlib
import os
import sys
from functools import partial
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from collections.abc import Callable

COMMAND_MODULES = {
    "identity": ("tbhbdev.identity.dispatcher", "run"),
    "guard-gh-pr": ("tbhbdev.guard.gh_pr.command", "main"),
    "guard-op": ("tbhbdev.guard.op.command", "main"),
    "state-guard": ("tbhbdev.guard.state", "main"),
    "session-context": ("tbhbdev.agent.session_context", "main"),
    "worktree-sweep": ("tbhbdev.monorepo.worktree_sweep", "main"),
    "guard-gh-poll": ("tbhbdev.guard.gh_poll.command", "main"),
    "guard-gh-config-dir": ("tbhbdev.guard.gh_config_dir", "main"),
    "guard-scripts": ("tbhbdev.guard.scripts.command", "main"),
    "guard-agent-model": ("tbhbdev.guard.agent_model", "main"),
    "gh-shim": ("tbhbdev.gh_app.shim", "main"),
    "agent-env": ("tbhbdev.gh_app.shim", "agent_env"),
    "quota-protocol": ("tbhbdev.gh_app.shim", "quota_protocol"),
    "pr": ("tbhbdev.pull_request.command", "main"),
    "pr-ready": ("tbhbdev.pr_ready.command", "main"),
    "review": ("tbhbdev.review.review", "main"),
    "run": ("tbhbdev.pull_request.rerun", "main"),
    "issue": ("tbhbdev.pull_request.close", "main"),
    "gh-app": ("tbhbdev.gh_app.command", "main"),
    "repo": ("tbhbdev.repo.bootstrap", "main"),
    "host": ("tbhbdev.host.command", "main"),
    "merge": ("tbhbdev.merge.command", "main"),
    "merge-queue-remove": ("tbhbdev.merge.remove", "main"),
    "monorepo": ("tbhbdev.monorepo.command", "main"),
    "verify-range": ("tbhbdev.identity.verify_range", "main"),
    "version-check": ("tbhbdev.install.version_check", "main"),
    "install": ("tbhbdev.install.command", "main"),
    "host-version-repair": ("tbhbdev.install.version_repair", "main"),
    "pre-push-guard": ("tbhbdev.guard.pre_push_guard", "main"),
    "agent": ("tbhbdev.agent.command", "main"),
    "run-stop-hook": ("tbhbdev.agent.run_stop_hook", "main"),
    "brief": ("tbhbdev.build_launch.brief", "main"),
    "cutover-report": ("tbhbdev.cutover.command", "main"),
    "build-ledger": ("tbhbdev.build_launch.ledger", "main"),
}


def _run(
    name: str, prog: str, /, *args: object, hook: bool = False, **kwargs: object
) -> int:
    # The harness blocks an action only on exit 2, so a hook that cannot start
    # must exit 2 rather than let the action it should judge go ahead.
    module_name, function_name = COMMAND_MODULES[name]
    try:
        module = importlib.import_module(module_name)
        command = cast("Callable[..., int]", getattr(module, function_name))
    except Exception as exc:
        if hook:
            sys.stderr.write(f"{prog}: cannot start: {type(exc).__name__}: {exc}\n")
            return 2
        if (
            isinstance(exc, ModuleNotFoundError)
            and (missing := exc.name) is not None
            and (module_name == missing or module_name.startswith(f"{missing}."))
        ):
            sys.stderr.write(f"{prog}: cannot load module {module_name!r}\n")
            return 1
        raise
    return command(*args, **kwargs)


def _standard(name: str, argv: list[str], prog: str) -> int:
    hook = name == "run-stop-hook" or (name == "install" and "--hook" in argv)
    return _run(name, prog, argv, prog, hook=hook)


def _hook(name: str, _argv: list[str], prog: str) -> int:
    return _run(name, prog, hook=True)


def _keyword_prog(name: str, argv: list[str], prog: str) -> int:
    return _run(name, prog, argv, prog=prog)


def identity_command(argv: list[str], prog: str) -> int:
    return _run("identity", prog, argv, os.environ, hook=argv[:1] == ["record"])


def pr(argv: list[str], prog: str) -> int:
    # Every close goes through close.py's checks: agent session, open PR, ledger.
    if argv[:1] == ["close"]:
        return _run("issue", prog, ["pr", *argv], prog=prog)
    # Queueing takes the merge package, which the pull_request package may not
    # import, so this table routes `pr ready` above both.
    if argv[:1] == ["ready"]:
        return _run("pr-ready", prog, argv, prog)
    return _run("pr", prog, argv, prog=prog, hook=argv[:1] == ["hook"])


def host(argv: list[str], prog: str) -> int:
    # Installing a build is the install package's work; the host package may not
    # import it, so this table routes `host version repair` there.
    if argv[:2] == ["version", "repair"]:
        return _run("host-version-repair", prog, argv[2:], f"{prog} version repair")
    return _standard("host", argv, prog)


COMMANDS: dict[str, Callable[[list[str], str], int]] = {
    name: partial(_standard, name)
    for name in COMMAND_MODULES
    if name not in {"issue", "host-version-repair", "pr-ready"}
}
COMMANDS.update(
    {
        "host": host,
        "identity": identity_command,
        "guard-gh-pr": partial(_hook, "guard-gh-pr"),
        "guard-op": partial(_hook, "guard-op"),
        "state-guard": partial(_hook, "state-guard"),
        "session-context": partial(_hook, "session-context"),
        "guard-gh-poll": partial(_hook, "guard-gh-poll"),
        "guard-gh-config-dir": partial(_hook, "guard-gh-config-dir"),
        "guard-scripts": partial(_hook, "guard-scripts"),
        "guard-agent-model": partial(_hook, "guard-agent-model"),
        "pr": pr,
        "review": partial(_keyword_prog, "review"),
        "repo": partial(_keyword_prog, "repo"),
        "merge": partial(_keyword_prog, "merge"),
        "merge-queue-remove": partial(_keyword_prog, "merge-queue-remove"),
    }
)
