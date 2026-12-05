"""Plan and validate launch requests from the available facts."""

import http
import http.client
import json
import os
import re
import sys
import time
import urllib.parse
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, cast

from tbhbdev.agent.decisions import config, request
from tbhbdev.agent.launch.decisions.launcher import is_reviewer
from tbhbdev.agent.model import (
    Harness,
    Invalid,
    Profile,
    RunKind,
    RunRequest,
)
from tbhbdev.identity import models as identity

if TYPE_CHECKING:
    import argparse

    from tbhbdev.agent.model import Host, Settings


COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
DEFAULT_READ_REF = "main"
CLAUDE_MODEL = "claude-"
AGY_UTILIZATION_LIMIT = 0.97
AGY_STALE_SECONDS = 1800
AGY_QUERY_TIMEOUT_SECONDS = 5


@dataclass(frozen=True)
class AgyWindow:
    """One Antigravity quota window reading from the usage source."""

    window: str
    bucket: str
    utilization: float
    reset_time: float | None
    sample_time: float
    freshness: str = "fresh"


def _mimir_get(base_url: str, query: str) -> str:
    """Send an instant-query GET to Mimir `/api/v1/query` and return the body."""
    scheme, sep, rest = base_url.rstrip("/").partition("://")
    if not sep or scheme not in {"http", "https"} or not rest:
        message = f"invalid mimir URL: {base_url!r}"
        raise ValueError(message)
    host_port, _, prefix = rest.partition("/")
    encoded = urllib.parse.quote(query, safe="-_.~")
    path = (f"/{prefix}" if prefix else "") + "/api/v1/query?query=" + encoded
    conn_cls = (
        http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    )
    conn = conn_cls(host_port, timeout=AGY_QUERY_TIMEOUT_SECONDS)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read().decode()
    except (OSError, http.client.HTTPException, UnicodeDecodeError) as exc:
        message = f"mimir query failed: {exc}"
        raise OSError(message) from exc
    finally:
        conn.close()
    if resp.status != http.HTTPStatus.OK:
        message = f"mimir returned HTTP {resp.status}"
        raise OSError(message)
    return body


def _mimir_rows(body: str) -> list[tuple[dict[str, str], float, float]]:
    """Parse a Mimir instant-query JSON body into `(labels, sample_time, value)`."""
    payload: object = json.loads(body)
    if not isinstance(payload, dict) or payload.get("status") != "success":
        message = "mimir query did not succeed"
        raise ValueError(message)
    data: object = payload.get("data")
    results: object = data.get("result") if isinstance(data, dict) else None
    if not isinstance(results, list):
        message = "mimir response missing result list"
        raise OSError(message)
    rows: list[tuple[dict[str, str], float, float]] = []
    for entry in cast("list[dict[str, object]]", results):
        metric = cast("dict[object, object]", entry["metric"])
        ts, raw = cast("list[float | str]", entry["value"])
        labels = {str(k): str(v) for k, v in metric.items()}
        rows.append((labels, float(ts), float(raw)))
    return rows


def _query_mimir(
    base_url: str, query: str
) -> list[tuple[dict[str, str], float, float]]:
    """Query Mimir `/api/v1/query` and return `(labels, sample_time, value)` rows."""
    return _mimir_rows(_mimir_get(base_url, query))


def read_agy_usage(account: str) -> tuple[AgyWindow, ...]:
    """Read Antigravity quota windows for ACCOUNT from Mimir."""
    base_url = os.environ.get("TBHB_MIMIR_URL", "").strip()
    if not base_url:
        message = "TBHB_MIMIR_URL is not set"
        raise OSError(message)
    selector = f'agent_plan_vendor="google",agent_account="{account}"'
    util_rows = _query_mimir(
        base_url, f"agent_capacity_window_utilization{{{selector}}}"
    )
    reset_rows = _query_mimir(
        base_url, f"agent_capacity_window_reset_time{{{selector}}}"
    )
    resets = {
        (labels.get("agent_plan_window", ""), labels.get("agent_plan_bucket", "")): val
        for labels, _ts, val in reset_rows
    }
    windows: list[AgyWindow] = []
    for labels, sample_time, utilization in util_rows:
        window = labels.get("agent_plan_window", "")
        bucket = labels.get("agent_plan_bucket", "")
        windows.append(
            AgyWindow(
                window=window,
                bucket=bucket,
                utilization=utilization,
                reset_time=resets.get((window, bucket)),
                sample_time=sample_time,
                freshness=labels.get("agent_capacity_freshness", "fresh"),
            )
        )
    return tuple(windows)


def _refused_reset(window: AgyWindow, now: float) -> float | None:
    if window.bucket != "gemini":
        return None
    if window.freshness != "fresh" or now - window.sample_time > AGY_STALE_SECONDS:
        return None
    if window.reset_time is None or window.reset_time <= now:
        return None
    return window.reset_time if window.utilization >= AGY_UTILIZATION_LIMIT else None


def check_agy_usage(account: str) -> None:
    """Refuse an agy launch while its account has a fresh gemini window >= 0.97."""
    try:
        windows = read_agy_usage(account)
    except (OSError, ValueError) as exc:
        print(
            f"warning: agy usage source unreadable: {exc}; launching anyway",
            file=sys.stderr,
        )
        return
    current = time.time()
    for window in windows:
        reset_time = _refused_reset(window, current)
        if reset_time is not None:
            reset = datetime.fromtimestamp(reset_time, tz=UTC).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            )
            message = (
                f"agy account {account!r} {window.window} window at "
                f"{window.utilization:.2f} (limit {AGY_UTILIZATION_LIMIT:.2f}); "
                f"resets {reset}"
            )
            raise Invalid(message)


def check_launch_usage(run: RunRequest) -> None:
    """Check provider usage limits for a launch request when applicable."""
    if run.harness is Harness.AGY:
        check_agy_usage(run.account)


def ref_for(profile: Profile, ref: str | None) -> str:
    """The ref to resolve: REF, else main for a read run, else HEAD."""
    return ref or (DEFAULT_READ_REF if profile is Profile.READ else "HEAD")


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
            message = f"claude profile {name!r} isn't defined"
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
    if args.steer and (harness_for(args), args.profile, args.schema) != (
        Harness.CODEX,
        Profile.BUILD,
        None,
    ):
        message = "exec --steer requires a Codex build without --schema"
        raise Invalid(message)


def check_repo(args: argparse.Namespace) -> None:
    """Refuse a repository option on a scratch run, and a repository run without one."""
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
    )
    request.check_start_ref(run)
    return run
