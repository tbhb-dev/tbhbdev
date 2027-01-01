"""Static imports that include command modules in the CLI binary."""

from tbhbdev.agent import command as agent
from tbhbdev.agent import run_stop_hook, session_context
from tbhbdev.build_launch import brief, ledger
from tbhbdev.cutover import command as cutover
from tbhbdev.gh_app import command as gh_app
from tbhbdev.gh_app import shim as gh_shim
from tbhbdev.guard import (
    agent_model,
    gh_config_dir,
    pre_push_guard,
    state,
)
from tbhbdev.guard.gh_poll import command as guard_gh_poll
from tbhbdev.guard.gh_pr import command as guard_gh_pr
from tbhbdev.guard.op import command as guard_op
from tbhbdev.guard.scripts import command as guard_scripts
from tbhbdev.host import command as host
from tbhbdev.identity import dispatcher as identity
from tbhbdev.identity import verify_range
from tbhbdev.install import command as install
from tbhbdev.install import version_check, version_repair
from tbhbdev.merge import command as merge
from tbhbdev.merge import remove as merge_queue_remove
from tbhbdev.monorepo import command as monorepo
from tbhbdev.monorepo import worktree_sweep
from tbhbdev.pr_ready import command as pr_ready
from tbhbdev.pull_request import close, rerun
from tbhbdev.pull_request import command as pull_request
from tbhbdev.repo import bootstrap as repo_bootstrap
from tbhbdev.review import review

__all__ = [
    "agent",
    "agent_model",
    "brief",
    "close",
    "cutover",
    "gh_app",
    "gh_config_dir",
    "gh_shim",
    "guard_gh_poll",
    "guard_gh_pr",
    "guard_op",
    "guard_scripts",
    "host",
    "identity",
    "install",
    "ledger",
    "merge",
    "merge_queue_remove",
    "monorepo",
    "pr_ready",
    "pre_push_guard",
    "pull_request",
    "repo_bootstrap",
    "rerun",
    "review",
    "run_stop_hook",
    "session_context",
    "state",
    "verify_range",
    "version_check",
    "version_repair",
    "worktree_sweep",
]
