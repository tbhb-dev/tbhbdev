"""Plan and validate launch requests from the available facts."""

import re
from dataclasses import replace
from typing import TYPE_CHECKING

from tbhbdev.agent.decisions import request
from tbhbdev.agent.launch.decisions.launcher import is_reviewer
from tbhbdev.agent.model import (
    SPIKE_ROLE,
    Harness,
    Invalid,
    Profile,
    RunKind,
    RunRequest,
)
from tbhbdev.config import agent as config
from tbhbdev.identity import models as identity

if TYPE_CHECKING:
    import argparse

    from tbhbdev.agent.model import Host, Settings


COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
CLAUDE_MODEL = "claude-"


def check(
    run: RunRequest,
    settings: Settings,
    _host: Host,
    *,
    existing_name: str | None,
    ref: str | None,
) -> RunRequest:
    if existing_name is not None:
        message = (
            "run metadata already exists. "
            f"Run `tbhbdev agent clean --force {existing_name}`"
        )
        raise Invalid(message)
    if ref is not None and run.profile is Profile.BUILD:
        message = (
            "--ref applies only to a review or read run. "
            "For a build run use --fetch-ref REF --start-ref REF"
        )
        raise Invalid(message)
    if not ref and run.profile is Profile.REVIEW:
        message = "a review run needs --ref with the full commit hash to review"
        raise Invalid(message)
    if run.harness is Harness.CLAUDE:
        name = (
            settings.claude.default_profile
            if run.claude_profile is None
            else run.claude_profile
        )
        profile = config.find_profile(settings.claude.profiles, name)
        if profile is None:
            message = f"Claude capacity source {name!r} isn't defined"
            raise Invalid(message)
        run = replace(run, claude_profile=profile.name)
    request.validate(run)
    return run


def same_version(local: str, remote: str) -> None:
    if local != remote:
        message = f"version mismatch: driver {local!r}; host {remote!r}"
        raise Invalid(message)


def check_retry(local: str, installed: str, original: str) -> None:
    try:
        same_version(local, installed)
    except Invalid as exc:
        message = f"{original} (after one sync)"
        raise Invalid(message) from exc


def resolve_ref(ref: str, text: str) -> str:
    if COMMIT.fullmatch(ref):
        return ref
    lines = [line.split() for line in text.splitlines()]
    # Prefer a peeled tag; a branch and tag may name the same commit.
    records = {name: sha for sha, name in lines}
    commits = {sha for name, sha in records.items() if name + "^{}" not in records}
    if len(commits) != 1 or not COMMIT.fullmatch(next(iter(commits))):
        message = f"ref {ref!r} doesn't resolve to one commit"
        raise Invalid(message)
    return commits.pop()


def harness_for(args: argparse.Namespace) -> Harness:
    """The harness named by --harness, else Claude for a claude-* model, else Codex."""
    if args.harness is not None:
        return Harness(args.harness)
    return Harness.CLAUDE if args.model.startswith(CLAUDE_MODEL) else Harness.CODEX


def check_model(harness: Harness, model: str, *, allow_non_gemini: bool) -> None:
    if harness is Harness.CODEX and model.startswith(CLAUDE_MODEL):
        message = f"model {model!r} is a Claude model: use --harness claude"
        raise Invalid(message)
    if (
        harness is Harness.AGY
        and not model.startswith("gemini-")
        and not allow_non_gemini
    ):
        available = "\n  ".join(identity.AGY_MODELS)
        message = (
            "agy requires a gemini-* model or --allow-non-gemini\n"
            f"Models reported by agy\n  {available}"
        )
        raise Invalid(message)


def agy_timeout(settings: Settings, harness: Harness, profile: Profile) -> int | None:
    if harness is not Harness.AGY:
        return None
    if profile is Profile.BUILD:
        return settings.agy_build_timeout_seconds
    return settings.agy_timeout_seconds


def check_steer(args: argparse.Namespace) -> None:
    non_codex = args.harness not in (None, Harness.CODEX.value) or (
        args.harness is None and (args.model or "").startswith(CLAUDE_MODEL)
    )
    if args.steer and (
        non_codex or args.profile != Profile.BUILD or args.schema is not None
    ):
        message = "exec --steer requires a Codex build without --schema"
        raise Invalid(message)


def check_repo(args: argparse.Namespace) -> None:
    """Refuse a repository option on a scratch run, and a repository run without one."""
    if args.no_tools:
        request.check_no_tools(Profile(args.profile), args.harness)
    if args.profile != Profile.SCRATCH:
        if not args.repo:
            message = "--repo is required"
            raise Invalid(message)
        return
    if args.repo or args.ref or args.fetch_ref or args.start_ref:
        message = (
            "a scratch run takes no repository option: "
            "--repo, --ref, --fetch-ref or --start-ref"
        )
        raise Invalid(message)


def apply_spike(args: argparse.Namespace, launch_profile: str) -> None:
    """Make ARGS a spike run: no commit, and the spike role."""
    if launch_profile != "spike":
        if args.role == SPIKE_ROLE:
            message = "--role spike applies to the spike profile only"
            raise Invalid(message)
        return
    if args.expect_commit or args.role not in (None, SPIKE_ROLE):
        message = "a spike takes neither --expect-commit nor another --role"
        raise Invalid(message)
    args.expect_commit, args.role = False, SPIKE_ROLE


def check_options(args: argparse.Namespace, profile: Profile) -> bool:
    if profile is Profile.REVIEW and args.expect_commit is not None:
        message = "request expect_commit applies only to a build run"
        raise Invalid(message)
    reviewer = is_reviewer(args.role, profile)
    if args.worker_workflow and not reviewer:
        message = "--worker-workflow applies to reviewer-role runs only"
        raise Invalid(message)
    return reviewer


def with_attributes(run: RunRequest, items: list[str]) -> RunRequest:
    """RUN with the `--attr KEY=VALUE` ITEMS, in the order given, validated."""
    pairs: list[tuple[str, str]] = []
    for item in items:
        key, equals, value = item.partition("=")
        if not equals:
            message = f"--attr {item!r} must be KEY=VALUE"
            raise Invalid(message)
        pairs.append((key, value))
    run = replace(run, attributes=tuple(pairs))
    request.check_attributes(run.attributes)
    return run


def launch_request(
    settings: Settings, args: argparse.Namespace, host: Host
) -> RunRequest:
    harness = harness_for(args)
    profile = Profile(args.profile)
    expect_commit = args.expect_commit
    check_model(harness, args.model, allow_non_gemini=args.allow_non_gemini)
    # A review or read run's final commit is read remotely after all local checks.
    commit = "0" * 40 if profile in {Profile.REVIEW, Profile.READ} else None
    run = RunRequest(
        kind=RunKind.EXEC,
        repo=args.repo or "",
        commit=commit,
        harness=harness,
        model=args.model,
        effort=args.effort,
        profile=profile,
        claude_profile=args.claude_profile,
        reason=args.reason,
        account=host.account,
        timeout=args.timeout
        if args.timeout is not None
        else agy_timeout(settings, harness, profile),
        class_=args.class_,
        variant=args.variant,
        role=args.role,
        unsandboxed=True,
        authorized_by=args.unsandboxed,
        startup_deadline_seconds=settings.launch_wait_seconds,
        fetch_refs=tuple(args.fetch_ref),
        start_ref=args.start_ref,
        max_concurrent_runs=host.max_concurrent_runs,
        expect_commit=profile is Profile.BUILD
        if expect_commit is None
        else expect_commit,
        no_commit=expect_commit is False,
        no_tools=args.no_tools,
        job_kind=getattr(args, "job_kind", None),
        plan_model=getattr(args, "plan_model", None),
    )
    request.check_start_ref(run)
    return run
