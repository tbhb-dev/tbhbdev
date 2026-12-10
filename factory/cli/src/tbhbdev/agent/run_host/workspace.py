"""Prepare the private workspace and its harness configuration."""

import json
from pathlib import Path

from tbhbdev.agent import credentials, push, runfiles
from tbhbdev.agent.bundle import home as bundle_home
from tbhbdev.agent.decisions import repo
from tbhbdev.agent.model import Harness, Profile, RunPaths
from tbhbdev.agent.run_host import bazel_cache, environment, preflight, telemetry
from tbhbdev.agent.run_host.paths import planned_paths
from tbhbdev.agent.run_host.state import Prepared, Run
from tbhbdev.agent.worktree import (
    checkout as worktree_checkout,
)
from tbhbdev.agent.worktree import (
    errors as worktree_errors,
)
from tbhbdev.install import hooks, trust


def prepare_workspace(run: Run) -> Prepared:
    paths = planned_paths(run)
    value, _ = preflight.resolve_harness(run, paths)
    steps = dict.fromkeys(("hook install", "hook verification"), 0.0)
    token = worktree_errors.step_seconds.set(steps)
    try:
        with run.measure_setup("worktree"):
            if run.request.profile is Profile.SCRATCH:
                # A scratch run has no repository.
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
    finally:
        worktree_errors.step_seconds.reset(token)
    hooks_seconds = sum(steps.values())
    run.setup_steps["hooks"] = hooks_seconds
    run.setup_steps["worktree"] -= hooks_seconds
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
        with (
            run.measure_setup("hooks"),
            worktree_errors.preparation_step("codex config"),
        ):
            prepare_codex_config(Path(paths.codex_home), run.settings.otel_endpoint)
    start = None
    if run.request.profile is Profile.BUILD and not run.request.no_commit:
        with worktree_errors.preparation_step("stop hook baseline"):
            start = push.head(workspace, f"agent/{run.files.name}")
    with run.measure_setup("caches"):
        bases = bazel_cache.bazel_bases(run.home, str(workspace))
    return Prepared(paths, delivery, before, bases, start, run.setup_steps)


def prepare_codex_config(home: Path, endpoint: str | None) -> None:
    text = telemetry.otel_config(endpoint) if endpoint is not None else ""
    path = home / "hooks.json"
    config = {"hooks": hooks.run_hooks("codex", program=bundle_home.program())}
    runfiles.atomic(path, json.dumps(config))
    text = trust.trusted_text(text, path, trust.our_hashes(path, config))
    runfiles.atomic(home / "config.toml", text)
