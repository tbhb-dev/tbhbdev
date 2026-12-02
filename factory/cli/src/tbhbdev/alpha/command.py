"""`tbhbdev`: interim agent tools, ported from an earlier interim toolset.

Alpha commands are interim. They may change or go away without notice, and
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

__all__ = ["main"]

USAGE = """usage: {prog} <command> [args...]

Alpha commands are interim: they may change or go away without notice.

commands:
  identity     agent identity: record <harness> | trailer MSGFILE [SOURCE]
               | consume | check MSGFILE | stamp-docs
  guard-gh-pr  PreToolUse hook: block gh pr create|edit|merge|ready|close,
               gh issue close, gh run rerun, gh api branch deletes and
               pull request approvals through gh
  guard-op     PreToolUse hook: require the configured 1Password account
  guard-sendmessage-clock PreToolUse hook: block stale or future SendMessage stamps
  guard-ops-no-lazy-stop Stop hook: ask the assistant to verify marked claims
  state-guard  Claude Code hook: block sign-off and co-author trailers
  session-context
               SessionStart hook: name the host, the other hosts and the time
  worktree-sweep classify and clean up merged worktrees
  guard-gh-poll PreToolUse hook: block bulk GitHub reads and token unsets
  guard-gh-config-dir PreToolUse hook: require nonempty GH_CONFIG_DIR for gh
  guard-scripts PreToolUse hook: keep scripts for the operator in
               ~/.local/libexec/tbhb
  guard-agent-model PreToolUse hook: require a model on Agent launches, and
               a fork only on a session model that isn't costly
  gh-shim      budget gh calls made by agent sessions and their scripts
  agent-env    launch a harness with the gh shim first on PATH
  pr           check | create | edit | hook: the pull request draft
               | rerun N [--stuck]: rerun failed jobs of the head; --stuck reruns
               a run of only this PR with a job in progress over an hour,
               cancelled first and rerun in full
               | triage N [--reruns K]: classify CI failures at the current head
               | delete-branch N: delete a finished PR's head branch on origin
               | delete-orphan-branch BRANCH --expect SHA: delete an origin branch
               with no open or merged PR, when it is still at SHA
               | retitle N TITLE: change a pull request's title and nothing else
               | close N --reason TEXT: close a pull request
  run          rerun RUN_ID --failed: rerun only the failed jobs of a workflow run
  review       draft N [--force] | check N: the review draft
  issue        close N --reason completed|not-planned: close an issue
               | create --repo OWNER/REPO --type TYPE --title TEXT --body-file FILE
               [--label L ...] [--parent N|OWNER/REPO#N] [--reason TEXT] [--dry-run]
               | link-sub PARENT CHILD | unlink-sub PARENT CHILD
               | block BLOCKED --by BLOCKER | unblock BLOCKED --by BLOCKER
               Relationship commands accept --dry-run and owner/repo#N or #N.
               For dependencies, --blocked-by aliases --by, and
               --blocking takes BLOCKED with BLOCKER as the positional issue.
  gh-app       APP OWNER/REPO [--fresh] [--dry-run] [--all-repos]: mint a GitHub
               App installation token through Connect | APP --cooldown-until
               EPOCH | APP --cooldown-status
  repo         bootstrap [--dry-run] [--create --private|--public] ORG/REPO:
               apply the standard repository settings
  host         check [--json] [--no-fetch]: can this host take a run
  merge        merge an approved pull request
  merge-queue-remove N --reason TEXT [--dry-run]: take an open pull request out
               of its merge queue; it stays open and approved. Re-queue with merge
  monorepo     map CLONE COMMIT --dest FOLDER | import CLONE@COMMIT --map MAP
               --into CLONE | verify CLONE@COMMIT --map MAP --tree CLONE:
               import a public repository into the monorepo
  verify-range BASE TIP [-C PATH]: check every agent commit in a range
  version-check [--host NAME ...] [--expect SHA|latest] [--json]: compare the
               installed build on each host
  agent        exec | wait | status | kill | clean: headless runs
  run-stop-hook <claude|codex|antigravity>: check whether an exec run can stop
  pre-push-guard REMOTE URL: refuse protected-branch and unfetched-rewrite pushes
  brief        new | check: peer-run briefs with required safeguards
  install      install the git hooks and the user-level harness hooks
"""


COMMAND_MODULES = {
    "identity": ("tbhbdev.identity.dispatcher", "run"),
    "guard-gh-pr": ("tbhbdev.guard.gh_pr.command", "main"),
    "guard-op": ("tbhbdev.guard.op.command", "main"),
    "state-guard": ("tbhbdev.guard.state", "main"),
    "session-context": ("tbhbdev.agent.session_context", "main"),
    "worktree-sweep": ("tbhbdev.monorepo.worktree_sweep", "main"),
    "guard-gh-poll": ("tbhbdev.guard.gh_poll.command", "main"),
    "guard-gh-config-dir": ("tbhbdev.guard.gh_config_dir", "main"),
    "guard-sendmessage-clock": ("tbhbdev.guard.sendmessage_clock", "main"),
    "guard-ops-no-lazy-stop": ("tbhbdev.guard.ops_no_lazy_stop", "main"),
    "guard-scripts": ("tbhbdev.guard.scripts.command", "main"),
    "guard-agent-model": ("tbhbdev.guard.agent_model", "main"),
    "gh-shim": ("tbhbdev.gh_app.shim", "main"),
    "agent-env": ("tbhbdev.gh_app.shim", "agent_env"),
    "pr": ("tbhbdev.pull_request.command", "main"),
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
    "pre-push-guard": ("tbhbdev.guard.pre_push_guard", "main"),
    "agent": ("tbhbdev.agent.command", "main"),
    "run-stop-hook": ("tbhbdev.agent.run_stop_hook", "main"),
    "brief": ("tbhbdev.build_launch.brief", "main"),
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
    return _run("pr", prog, argv, prog=prog, hook=argv[:1] == ["hook"])


def issue(argv: list[str], prog: str) -> int:
    # `tbhbdev issue` is also a tool: its module adds `import` to the close and
    # relationship subcommands that `close` serves.
    module = importlib.import_module("tbhbdev.issue")
    return cast("Callable[[list[str], str], int]", module.main)(argv, prog)


COMMANDS: dict[str, Callable[[list[str], str], int]] = {
    name: partial(_standard, name) for name in COMMAND_MODULES
}
COMMANDS.update(
    {
        "identity": identity_command,
        "guard-gh-pr": partial(_hook, "guard-gh-pr"),
        "guard-op": partial(_hook, "guard-op"),
        "state-guard": partial(_hook, "state-guard"),
        "session-context": partial(_hook, "session-context"),
        "guard-gh-poll": partial(_hook, "guard-gh-poll"),
        "guard-gh-config-dir": partial(_hook, "guard-gh-config-dir"),
        "guard-sendmessage-clock": partial(_hook, "guard-sendmessage-clock"),
        "guard-ops-no-lazy-stop": partial(_hook, "guard-ops-no-lazy-stop"),
        "guard-scripts": partial(_hook, "guard-scripts"),
        "guard-agent-model": partial(_hook, "guard-agent-model"),
        "pr": pr,
        "review": partial(_keyword_prog, "review"),
        "issue": issue,
        "repo": partial(_keyword_prog, "repo"),
        "merge": partial(_keyword_prog, "merge"),
        "merge-queue-remove": partial(_keyword_prog, "merge-queue-remove"),
    }
)


def main(argv: list[str], prog: str) -> int:
    """Run the alpha command argv names, passing it the rest of argv."""
    if not argv or argv[0] in {"-h", "--help"}:
        stream = sys.stdout if argv else sys.stderr
        stream.write(USAGE.format(prog=prog))
        return 0 if argv else 2
    command = COMMANDS.get(argv[0])
    if command is None:
        sys.stderr.write(f"{prog}: unknown command {argv[0]!r}\n")
        sys.stderr.write(USAGE.format(prog=prog))
        return 2
    return command(argv[1:], f"{prog} {argv[0]}")
