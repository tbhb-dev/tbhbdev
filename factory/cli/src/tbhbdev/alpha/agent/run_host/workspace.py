"""Prepare the private workspace and its harness configuration."""

import json
from pathlib import Path

from tbhbdev.agent.run_host import telemetry
from tbhbdev.alpha.agent import (
    credentials,
    push,
    runfiles,
    worktree_checkout,
    worktree_errors,
)
from tbhbdev.alpha.agent.bundle import home as bundle_home
from tbhbdev.alpha.agent.decisions import repo
from tbhbdev.alpha.agent.model import Harness, Profile, RunPaths
from tbhbdev.alpha.agent.run_host import bazel_cache, environment, preflight
from tbhbdev.alpha.agent.run_host.paths import planned_paths
from tbhbdev.alpha.agent.run_host.state import Prepared, Run
from tbhbdev.install import hooks, trust


def prepare_workspace(run: Run) -> Prepared:
    paths = planned_paths(run)
    value, _ = preflight.resolve_harness(run, paths)
    if run.request.profile is Profile.SCRATCH:
        # A scratch run has no repository: no clone, mirror, branch or push.
        with worktree_errors.preparation_step("scratch directory"):
            workspace = Path(paths.worktree)
            runfiles.private_dir(workspace.parent)
            workspace.mkdir(mode=0o700)
    else:
        workspace = worktree_checkout.create(
            Path(repo.clone_path(run.home, run.request.repo)),
            run.files.name,
            run.request,
            lambda: credentials.fetch_token(run.request, run.settings),
            hook_env=environment.hook_environment(value),
        )
    with worktree_errors.preparation_step("credential delivery"):
        delivery = credentials.deliver(run.request, run.settings, run.tmpdir)
    paths = RunPaths(
        home=str(run.home),
        worktree=str(workspace.resolve()),
        tmpdir=str(run.tmpdir),
        codex_home=paths.codex_home,
        audit_dir=environment.resolve(str(run.home), run.settings.sandbox.audit_dir),
        signing_socket=str(run.tmpdir / "ssh.sock")
        if delivery.signing is not None
        else None,
        run_log=str(run.files.path("log")),
    )
    with worktree_errors.preparation_step("audit directory"):
        runfiles.private_dir(Path(paths.audit_dir))
    before = None
    if run.request.harness is Harness.CODEX:
        with worktree_errors.preparation_step("codex auth copy"):
            runfiles.private_dir(Path(paths.codex_home))
            source = runfiles.private_dir(run.home / ".codex") / "auth.json"
            before = credentials.auth_copy(source, Path(paths.codex_home) / "auth.json")
        with worktree_errors.preparation_step("codex config"):
            prepare_codex_config(Path(paths.codex_home), run.settings.otel_endpoint)
    start = None
    if run.request.profile is Profile.BUILD and not run.request.no_commit:
        with worktree_errors.preparation_step("stop hook baseline"):
            start = push.head(workspace, f"agent/{run.files.name}")
    return Prepared(
        paths,
        delivery,
        before,
        bazel_cache.bazel_bases(run.home, str(workspace)),
        start,
    )


def prepare_codex_config(home: Path, endpoint: str | None) -> None:
    text = telemetry.otel_config(endpoint) if endpoint is not None else ""
    path = home / "hooks.json"
    config = {"hooks": hooks.run_hooks("codex", program=bundle_home.program())}
    runfiles.atomic(path, json.dumps(config))
    text = trust.trusted_text(text, path, trust.our_hashes(path, config))
    runfiles.atomic(home / "config.toml", text)
