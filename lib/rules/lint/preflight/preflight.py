# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:words gometrics servicecheck

import argparse
import asyncio
import errno
import os
import re
import shlex
import shutil
import signal
import sys
import tempfile
import time
from contextlib import suppress
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Final, Literal, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

DEFAULT_BASE = "origin/main"
SELECTION = "selection"
RUN_ENV = "TBHBDEV_AGENT_RUN"  # Set by exec in every agent run's environment.
RUN_REFUSAL = (
    "Run only the affected tests: "
    "bazelisk run //:preflight -- --check affected-tests. CI is the full check."
)
CLI_COVERAGE_INPUTS = {"factory/cli/BUILD.bazel", "factory/cli/combine_coverage.sh"}
# A selected label under the CLI package; select.sh may spell the main
# repository with a leading @@.
CLI_TARGET = re.compile(r"(@@)?//factory/cli([:/]|$)")
clock = time.monotonic
PROSE_DEBT = Path(".github/prose-lint-debt.txt")
AFFECTED = Path(".github/actions/affected-targets")
DRAFT = Path(".github/PULL_REQUEST_DRAFT.md")
BAZEL_TEST = ("bazelisk", "test", "--config=ci")
BAZEL_RUN = ("bazelisk", "run", "--config=ci")
BAZEL_SHUTDOWN_SECONDS = 30
LOCAL_TEST_LIMIT = 300
# Leave time in a 40-minute build for edits, Bazel startup and publication.
AGENT_STAGE_SECONDS = {
    "affected-tests": 720,
    "gazelle": 240,
    "prose": 240,
    "lint-baselines": 240,
}
# The selector has a watchdog of its own, including up to 60 s to stop tools.
AGENT_SELECTION_SECONDS = 480
GO_METRICS = "//factory/cli/cmd/gometrics:report"
FIXED_COMMANDS = {
    "gazelle": ("bazelisk", "run", "//:gazelle", "--", "-mode=diff"),
    "actionlint": (*BAZEL_TEST, "//:actionlint_test"),
    "gitleaks-history": (
        *BAZEL_RUN,
        "//:gitleaks_history",
        "--",
        "--log-opts=--diff-merges=first-parent HEAD",
    ),
    "github-metrics-vulnerabilities": (
        *BAZEL_TEST,
        "//factory/github-metrics:govulncheck_test",
    ),
    "pyrefly-cli": (*BAZEL_TEST, "//factory/cli:pyrefly_test"),
    "agent-capacity-images": (
        *BAZEL_TEST,
        "-c",
        "opt",
        "//factory/agent-capacity/container:image_multiarch",
        "//factory/agent-capacity/container:image_config_test",
    ),
}
RANGE_TARGETS = {
    "commit-subjects": "@tbhb_rules//lint:commit_messages",
    "lint-baselines": "@tbhb_rules//lint:lint_baselines",
}
# Type checks of other packages run when a path under the package changes.
TYPE_CHECKS = {
    "pyrefly-ansible": ("lib/ansible/", "//lib/ansible:pyrefly_test"),
    "pyrefly-telemetry": ("lib/telemetry/", "//lib/telemetry:pyrefly_test"),
}
# The draft changes and advisories appear between runs, so these always run.
LIVE = frozenset({"gitleaks-text", "agent-capacity-vulnerabilities"})
AGENT_CHECKS = (
    "affected-tests",
    "gazelle",
    "prose",
    "lint-baselines",
    "pr-size",
    "design-report",
    "commit-subjects",
)
ROOT_MODULE_FILES = frozenset({"MODULE.bazel", "MODULE.bazel.lock"})
ALWAYS = (
    *RANGE_TARGETS,
    *FIXED_COMMANDS,
    "pr-size",
    "design-report",
    "prose",
    "agent-capacity-vulnerabilities",
    "module-tidy",
)


def type_checks_for(paths: list[str]) -> tuple[str, ...]:
    return tuple(
        name
        for name, (prefix, _) in TYPE_CHECKS.items()
        if any(path.startswith(prefix) for path in paths)
    )


def cli_paths_changed(paths: list[str]) -> bool:
    return any(path.startswith("factory/cli/") for path in paths)


def agent_checks_for(paths: list[str]) -> tuple[str, ...]:
    """The stages a run records before a push.

    cli-coverage joins for a factory/cli change: CI's coverage job took a median
    of 3 m 14 s over five recent factory/cli PR heads, under the 5 m limit.
    module-tidy joins for module files.
    """
    module_changed = any(
        path in ROOT_MODULE_FILES or path.rpartition("/")[2] == "go.mod"
        for path in paths
    )
    coverage = ("cli-coverage",) if cli_paths_changed(paths) else ()
    tidy = ("module-tidy",) if module_changed else ()
    return (*AGENT_CHECKS, *coverage, *tidy)


def checks_for(paths: list[str], *, has_draft: bool) -> tuple[str, ...]:
    affected = ("affected-tests", "cli-coverage") if paths else ()
    text = ("gitleaks-text",) if has_draft else ()
    types = type_checks_for(paths)
    return (*affected, *text, *types, *ALWAYS)


# None means the stage was unaffected. Pending means the tests still need to run.
PENDING: Final = "PENDING"
Outcome = bool | Literal["PENDING"] | None
STATUS = {True: "PASS", False: "FAIL", None: "SKIP", PENDING: PENDING}


def summary(results: list[tuple[str, Outcome]], base: str) -> str:
    lines = []
    for name, passed in results:
        command = f"bazelisk run //:preflight -- --check {shlex.join((name, base))}"
        lines.append(f"{STATUS[passed]} {name}  {command}")
    return "\n".join(lines)


class CheckError(Exception):
    """A check command exited unsuccessfully."""

    def __init__(self, message: str = "", returncode: int = 1) -> None:
        super().__init__(message)
        self.returncode = returncode


class SelectionTooLargeError(Exception):
    """The test selection exceeds the local preflight budget."""


class Revisions(NamedTuple):
    base: str
    merge_base: str
    head: str
    ref: str

    @property
    def stage_record_header(self) -> str:
        return f"base {self.base} merge-base {self.merge_base}"


async def run(
    *command: str | Path,
    seconds: int = 1500,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    stdin: bytes | None = None,
    capture: bool = False,
) -> bytes:
    if not (hasattr(os, "killpg") and hasattr(signal, "SIGKILL")):
        message = "Preflight requires POSIX process groups."
        raise RuntimeError(message)
    process = await asyncio.create_subprocess_exec(
        *command,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.PIPE if stdin is not None else None,
        stdout=asyncio.subprocess.PIPE if capture else None,
        start_new_session=True,
    )
    try:
        output, _ = await asyncio.wait_for(process.communicate(stdin), seconds)
    except (TimeoutError, asyncio.CancelledError) as error:
        if process.returncode is None:
            os.killpg(process.pid, signal.SIGKILL)
            await process.communicate()
        if isinstance(error, TimeoutError):
            message = f"{shlex.join(map(str, command))} timed out after {seconds} s"
            raise TimeoutError(message) from error
        raise
    if process.returncode:
        message = f"{shlex.join(map(str, command))} exited {process.returncode}"
        raise CheckError(message, process.returncode)
    return output or b""


async def git(*args: str) -> str:
    return os.fsdecode(await run("git", *args, capture=True)).rstrip("\n")


async def shutdown_bazel(workspace: Path) -> None:
    try:
        await run(
            "bazelisk",
            "shutdown",
            seconds=BAZEL_SHUTDOWN_SECONDS,
            cwd=workspace,
        )
    except (OSError, CheckError) as error:
        message = str(error) or "timed out"
        sys.stderr.write(f"Failed to stop Bazel server in {workspace}: {message}\n")


def write_record(path: Path, text: str) -> None:
    path.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as directory:
        temporary = Path(directory) / path.name
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(path)


def read_passed_stages(path: Path, header: str) -> set[str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return set()
    if not lines or lines[0] != header:
        return set()
    return {
        stage
        for line in lines[1:]
        if line.endswith(" PASS") and (stage := line.removesuffix(" PASS")) not in LIVE
    }


def update_stage_record(
    path: Path, header: str, name: str, *, passed: bool
) -> set[str]:
    stages = read_passed_stages(path, header)
    if passed:
        stages.add(name)
    elif name not in stages:
        return stages
    else:
        stages.discard(name)
    if stages:
        body = "".join(f"{stage} PASS\n" for stage in sorted(stages))
        write_record(path, f"{header}\n{body}")
    else:
        path.unlink(missing_ok=True)
    return stages


async def record_target(revisions: Revisions) -> Path | None:
    head, base = revisions.head, revisions.merge_base
    if base == head or await git("rev-parse", "HEAD") != head:
        return None
    if await git("status", "--porcelain", "--untracked-files=no"):
        return None
    return Path(await git("rev-parse", "--git-common-dir")) / "tbhbdev-preflight"


async def load_passed_stages(revisions: Revisions) -> set[str]:
    records = await record_target(revisions)
    if records is None:
        return set()
    return await asyncio.to_thread(
        read_passed_stages,
        records / f"{revisions.head}.stages",
        revisions.stage_record_header,
    )


async def record_stage(
    revisions: Revisions, name: str, *, passed: bool
) -> set[str] | None:
    records = await record_target(revisions) if name not in LIVE else None
    if records is None:
        return None
    return await asyncio.to_thread(
        update_stage_record,
        records / f"{revisions.head}.stages",
        revisions.stage_record_header,
        name,
        passed=passed,
    )


async def record_result(
    revisions: Revisions,
    results: list[tuple[str, Outcome]],
    *,
    suffix: str = "",
) -> None:
    records = await record_target(revisions)
    if records is None:
        return
    tree = await git("rev-parse", f"{revisions.head}^{{tree}}")
    failed = " ".join(name for name, passed in results if passed is False)
    result = f"fail {failed}" if failed else "pass"
    await asyncio.to_thread(
        write_record,
        records / f"{revisions.head}{suffix}",
        f"tree {tree}\nbase {revisions.merge_base}\nresult {result}\n",
    )


async def invalidate_passing_records(revisions: Revisions) -> None:
    records = await record_target(revisions)
    if records is None:
        return

    def _clear() -> None:
        (records / f"{revisions.head}.agent").unlink(missing_ok=True)
        full = records / revisions.head
        try:
            lines = full.read_text(encoding="utf-8").splitlines()
        except OSError:
            return
        if lines[2:] == ["result pass"]:
            full.unlink(missing_ok=True)

    await asyncio.to_thread(_clear)


def selected_file(selection: str) -> str:
    lines = selection.splitlines()
    return next((line[5:] for line in lines if line.startswith("file=")), "")


async def cli_tests_affected(scratch: Path, paths: list[str]) -> bool:
    """Whether changed paths or the test selection require CLI coverage."""
    if CLI_COVERAGE_INPUTS.intersection(paths):
        return True
    try:
        selection = await asyncio.to_thread((scratch / SELECTION).read_text)
        # A fallback selection lists patterns such as //... and not labels.
        target_file = selected_file(selection)
        if "all=false" not in selection.splitlines() or not target_file:
            return True
        targets = await asyncio.to_thread(Path(target_file).read_text)
    except OSError, ValueError:
        return True
    return any(CLI_TARGET.match(line) for line in targets.splitlines())


async def exclude_covered_cli_tests(targets: Path, scratch: Path) -> Path | None:
    labels = await run(
        "bazelisk",
        "query",
        'kind("^py_test rule$", //factory/cli/tests/...)',
        capture=True,
    )
    covered = {label.removeprefix("@@") for label in os.fsdecode(labels).splitlines()}
    contents = await asyncio.to_thread(targets.read_text, encoding="utf-8")
    selected = [
        label
        for label in contents.splitlines()
        if label.removeprefix("@@") not in covered
    ]
    if not selected:
        return None
    # Keep the original selection for the coverage stage's decision.
    filtered = scratch / "preflight-targets.txt"
    await asyncio.to_thread(
        filtered.write_text, "\n".join(selected) + "\n", encoding="utf-8"
    )
    return filtered


async def affected_tests(
    base: str, head: str, scratch: Path, *, coverage_paths: list[str] | None = None
) -> None:
    determinator = scratch / "target-determinator"
    output = scratch / SELECTION
    try:
        await run("bash", AFFECTED / "download.sh", determinator, seconds=90)
    except CheckError, TimeoutError:
        determinator = None
    checkout = scratch / "checkout"
    # A retry reuses the scratch directory: drop the earlier attempt's clone
    # (a --shared clone is not a registered worktree).
    await asyncio.to_thread(shutil.rmtree, checkout, ignore_errors=True)
    # select.sh appends to GITHUB_OUTPUT, so a retry would otherwise read the
    # first attempt's file= entry ahead of its own.
    await asyncio.to_thread(output.unlink, missing_ok=True)
    await run("git", "clone", "--quiet", "--shared", "--no-checkout", ".", checkout)
    await run("git", "checkout", "--quiet", "--detach", head, cwd=checkout)
    managed = bool(os.environ.get(RUN_ENV))
    try:
        await run(
            "bash",
            AFFECTED / "select.sh",
            seconds=1020,
            cwd=checkout,
            env={
                **os.environ,
                "EVENT": "pull_request",
                "BASE_SHA": base,
                "HEAD_SHA": head,
                "TD": str(determinator or ""),
                "RUNNER_TEMP": str(scratch),
                "GITHUB_OUTPUT": str(output),
                "BAZEL_OPTS": "--config=ci",
                **(
                    {"TIMEOUT_SECONDS": str(AGENT_SELECTION_SECONDS)} if managed else {}
                ),
            },
        )
    finally:
        await shutdown_bazel(checkout)
    selection = await asyncio.to_thread(output.read_text)
    lines = selection.splitlines()
    if "all=true" in lines:
        reason = next(
            (line[7:] for line in lines if line.startswith("reason=")),
            "no reason reported",
        )
        if managed and " timed out after " in reason:
            raise TimeoutError(reason)
        message = f"Affected test selection fell back to all targets: {reason}"
        raise SelectionTooLargeError(message)
    target_file = selected_file(selection)
    if not target_file:
        raise OSError(errno.EIO, "affected-targets did not report a target file")
    targets = Path(target_file)
    contents = await asyncio.to_thread(targets.read_text, encoding="utf-8")
    count = len(contents.splitlines())
    if count > LOCAL_TEST_LIMIT:
        message = (
            f"Affected test selection has {count} targets, "
            f"above the local limit of {LOCAL_TEST_LIMIT}"
        )
        raise SelectionTooLargeError(message)
    if not count:
        return
    if coverage_paths is not None and await cli_tests_affected(scratch, coverage_paths):
        filtered = await exclude_covered_cli_tests(targets, scratch)
        if filtered is None:
            return
        targets = filtered
    await run(
        *BAZEL_TEST,
        # Parallel actions are capped by the host's Bazel settings (~/.bazelrc);
        # this flag caps parallel local tests.
        "--local_test_jobs=4",
        "--test_tag_filters=-slow-external,-ci-only,-rules-smoke",
        "--build_tests_only",
        f"--target_pattern_file={targets}",
    )


async def prose() -> None:
    debt = (
        await asyncio.to_thread(PROSE_DEBT.read_text, encoding="utf-8")
    ).splitlines()
    skipped = [path for path in debt if path and not path.startswith("#")]
    for path in skipped:
        if not path.endswith(".md") or not await asyncio.to_thread(Path(path).is_file):
            message = (
                f"Prose skip list entry must name an existing Markdown file: {path}"
            )
            raise CheckError(message)
    if skipped:
        await run(
            "git", "--literal-pathspecs", "ls-files", "--error-unmatch", "--", *skipped
        )
    exclusions = [f":(exclude,literal){path}" for path in skipped]
    files = await run("git", "ls-files", "-z", "--", "*.md", *exclusions, capture=True)
    failures = []
    try:
        await run(*BAZEL_RUN, "//:vale_sync")
        await run(
            "xargs",
            "-0",
            "-r",
            *BAZEL_RUN,
            f"--run_under=cd {shlex.quote(str(Path.cwd()))} &&",
            "@tbhb_rules_vale//:vale",
            "--",
            "--no-wrap",
            stdin=files,
        )
    except CheckError as error:
        failures.append(str(error))
    for tool in (
        ("python3", "lib/rules/lint/cspell_advisory.py", "--no-progress"),
        ("rumdl", "check"),
    ):
        try:
            await run("mise", "exec", "--", "xargs", "-0", "-r", *tool, stdin=files)
        except CheckError as error:
            failures.append(str(error))
    if failures:
        raise CheckError("; ".join(failures))


async def pr_size(revisions: Revisions, checkout: Path) -> None:
    policy_base, _merge_base, head, ref = revisions
    base = policy_base
    if ref != DEFAULT_BASE:
        shared_base = await git("merge-base", base, head)
        shared_default = await git("merge-base", DEFAULT_BASE, head)
        try:
            tree = await git(
                "merge-tree",
                "--write-tree",
                "--no-messages",
                shared_base,
                shared_default,
            )
        except CheckError as error:
            if error.returncode != 1:
                raise
            base = shared_default
        else:
            commit = ("-c", "user.name=CI", "-c", "user.email=ci", "commit-tree")
            base = await git(
                *commit, tree, "-m", "Shared base and default branch changes"
            )
            head = await git(
                *commit, f"{head}^{{tree}}", "-p", base, "-m", "Pull request head tree"
            )
    branch = await git("branch", "--show-current")
    env = {
        **os.environ,
        "PR_SIZE_HEAD_BRANCH": branch,
        "PR_SIZE_POLICY_BASE": policy_base,
    }
    target = "@tbhb_rules//lint:pr_size"
    await run(*BAZEL_RUN, target, "--", base, head, cwd=checkout, env=env)


async def go_metrics(workspace: Path, report: Path) -> None:
    # The head's collector measures both sides, so one SDK and one collector
    # produce comparable numbers. A failure raises and fails the check.
    data = await run(*BAZEL_RUN, GO_METRICS, "--", workspace, capture=True)
    await asyncio.to_thread(report.write_bytes, data)


async def design_report(checkout: Path, scratch: Path) -> None:
    target, root = "@tbhb_rules//lint/private/design_report", Path.cwd()
    await run(*BAZEL_TEST, f"{target}:design_report_test")
    go = scratch / "go-base.json", scratch / "go-head.json"
    await go_metrics(checkout, go[0])
    await go_metrics(root, go[1])
    # The draft, when present, must justify each new Go dependency.
    draft = await asyncio.to_thread(
        lambda: DRAFT.resolve() if DRAFT.is_file() else None
    )
    body = ("--pr-body", draft) if draft else ()
    report = await run(
        *BAZEL_RUN,
        f"--run_under=cd {shlex.quote(str(scratch))} &&",
        target,
        "--",
        (checkout / "factory/cli").resolve(),
        (root / "factory/cli").resolve(),
        *body,
        "--go",
        *go,
        capture=True,
    )
    audit = await run(*BAZEL_RUN, "//tools/lint/servicecheck", "--", root, capture=True)
    output = scratch / "design-report.md"
    await asyncio.to_thread(output.write_bytes, report + audit)


async def check_with_base(name: str, revisions: Revisions, scratch: Path) -> None:
    checkout = scratch / "base"
    await run("git", "worktree", "add", "--quiet", "--detach", checkout, revisions.base)
    try:
        if name == "pr-size":
            try:
                await pr_size(revisions, checkout)
            finally:
                await shutdown_bazel(checkout)
        else:
            await design_report(checkout, scratch)
    finally:
        await run("git", "worktree", "remove", "--force", checkout)


async def run_type_checks(paths: list[str]) -> None:
    await run(*FIXED_COMMANDS["pyrefly-cli"])
    for type_check in type_checks_for(paths):
        await run(*BAZEL_TEST, TYPE_CHECKS[type_check][1])


async def check(
    name: str,
    revisions: Revisions,
    scratch: Path,
    *,
    coverage_paths: list[str] | None = None,
    type_check_paths: list[str] | None = None,
) -> None:
    merge_base, head = revisions.merge_base, revisions.head
    if name in FIXED_COMMANDS:
        await run(*FIXED_COMMANDS[name])
        return
    if name in TYPE_CHECKS:
        await run(*BAZEL_TEST, TYPE_CHECKS[name][1])
        return
    if name in RANGE_TARGETS:
        await run(*BAZEL_RUN, RANGE_TARGETS[name], "--", merge_base, head)
        return
    match name:
        case "affected-tests":
            await affected_tests(
                merge_base, head, scratch, coverage_paths=coverage_paths
            )
            if type_check_paths is not None:
                await run_type_checks(type_check_paths)
        case "cli-coverage":
            await run(*BAZEL_RUN, "//factory/cli:coverage")
        case "gitleaks-text":
            draft = await asyncio.to_thread(DRAFT.read_bytes)
            await run(*BAZEL_RUN, "@tbhb_rules//lint:gitleaks_text", stdin=draft)
        case "module-tidy":
            await run("bazelisk", "mod", "tidy")
            await run(
                "git", "diff", "--exit-code", "--", "MODULE.bazel", "MODULE.bazel.lock"
            )
        case "prose":
            await prose()
        case "agent-capacity-vulnerabilities":
            target = "//factory/agent-capacity:govulncheck"
            report = scratch / "agent-capacity.sarif"
            await run(*BAZEL_RUN, target, "--", f"--sarif={report}")
        case "pr-size" | "design-report":
            await check_with_base(name, revisions, scratch)
        case _:
            raise OSError(errno.EINVAL, "unknown check", name)


def record_stage_status(name: str, status: str) -> None:
    """Append the stage state to the run log, when one is set."""
    if path := os.environ.get("TBHBDEV_RUN_LOG"):
        with suppress(OSError), Path(path).open("a", encoding="utf-8") as log:
            log.write(f"preflight: {name} {status}\n")


def say(text: str) -> None:
    sys.stderr.write(f"{text}\n")
    sys.stderr.flush()


async def check_with_timeout(
    name: str, check_stage: Callable[[], Awaitable[None]], limit: int | None
) -> None:
    if limit is not None:
        async with asyncio.timeout(limit):
            await check_stage()
        return
    try:
        await check_stage()
    except TimeoutError as error:
        say(str(error) or f"{name} timed out")
        say(f"Retrying {name} once")
        await check_stage()


async def run_stage_check(
    name: str,
    revisions: Revisions,
    scratch: Path,
    explicit: str | None,
    paths: list[str],
) -> Outcome:
    limit = AGENT_STAGE_SECONDS.get(name) if os.environ.get(RUN_ENV) else None
    if limit is not None:
        record_stage_status(name, "started")
    check_stage = partial(
        check,
        name,
        revisions,
        scratch,
        coverage_paths=paths if explicit is None else None,
        type_check_paths=paths if explicit is not None else None,
    )
    outcome: Outcome = True
    try:
        await check_with_timeout(name, check_stage, limit)
    except TimeoutError as error:
        say(str(error) or f"{name} timed out")
        detail = "timed out" if limit is not None else f"timed out twice: {error}"
        record_stage_status(name, detail)
        return False
    except SelectionTooLargeError as error:
        say(str(error))
        outcome = PENDING
    except (OSError, CheckError) as error:
        say(str(error) or f"{name} failed")
        outcome = False
    if limit is not None:
        record_stage_status(name, "finished")
    return outcome


async def stage(
    name: str,
    revisions: Revisions,
    scratch: Path,
    explicit: str | None,
    paths: list[str],
) -> Outcome:
    if name == "cli-coverage" and not (
        cli_paths_changed(paths)
        if explicit
        else await cli_tests_affected(scratch, paths)
    ):
        say(f"Skipping {name}: no CLI test affected")
        return None
    say(f"Running {name}")
    began = clock()
    outcome = await run_stage_check(name, revisions, scratch, explicit, paths)
    say(f"Finished {name} in {clock() - began:.0f} s ({STATUS[outcome]})")
    return outcome


async def run_checks(
    checks: tuple[str, ...],
    revisions: Revisions,
    scratch: Path,
    explicit: str | None,
    paths: list[str],
) -> tuple[list[tuple[str, Outcome]], set[str] | None]:
    skipped = set() if explicit else await load_passed_stages(revisions)
    results: list[tuple[str, Outcome]] = []
    recorded: set[str] | None = None
    for name in checks:
        if name in skipped:
            say(f"Skipping {name}: passed earlier at this head")
            results.append((name, True))
            continue
        outcome = await stage(name, revisions, scratch, explicit, paths)
        results.append((name, outcome))
        if outcome is not None:
            recorded = await record_stage(revisions, name, passed=outcome is True)
    return results, recorded


async def finalize_records(
    revisions: Revisions,
    results: list[tuple[str, Outcome]],
    check: str | None,
    recorded: set[str] | None,
    paths: list[str],
) -> None:
    """Record or invalidate the passing preflight results after a run."""
    if any(outcome == PENDING for _, outcome in results):
        await invalidate_passing_records(revisions)
    elif not check:
        await record_result(revisions, results)
    elif False in (outcome for _, outcome in results):
        await invalidate_passing_records(revisions)
    elif recorded is not None and set(agent_checks_for(paths)).issubset(recorded):
        await record_result(
            revisions,
            [(name, True) for name in agent_checks_for(paths)],
            suffix=".agent",
        )


async def main() -> int:
    started = clock()
    parser = argparse.ArgumentParser(
        description="Run the CI checks at the current commit."
    )
    parser.add_argument("base", nargs="?", default=DEFAULT_BASE)
    parser.add_argument(
        "--check",
        choices=(*checks_for(["BUILD.bazel"], has_draft=True), *TYPE_CHECKS),
    )
    args = parser.parse_args()
    if os.environ.get(RUN_ENV) and not args.check:
        say(RUN_REFUSAL)
        return 1
    os.chdir(os.environ.get("BUILD_WORKSPACE_DIRECTORY", "."))
    # Keep the Bazel Python launcher's import policy scoped to this process.
    os.environ.pop("PYTHONSAFEPATH", None)
    if await git("status", "--porcelain", "--untracked-files=no"):
        parser.error("commit tracked changes before checking the branch head")
    head = await git("rev-parse", "HEAD")
    base = await git(
        "rev-parse", "--verify", "--end-of-options", f"{args.base}^{{commit}}"
    )
    merge_base = await git("merge-base", base, head)
    ref = await git(
        "rev-parse", "--verify", "--symbolic-full-name", "--end-of-options", args.base
    )
    ref = ref.removeprefix("refs/remotes/").removeprefix("refs/heads/")
    ref = DEFAULT_BASE if args.base == "HEAD" or ref in {"", "main"} else ref
    changed = await git("diff", "--name-only", "-z", "--no-renames", merge_base, head)
    paths = changed.split("\0")[:-1]
    has_draft = await asyncio.to_thread(DRAFT.is_file)
    selected = checks_for(paths, has_draft=has_draft)
    checks = (args.check,) if args.check else selected
    revisions = Revisions(base, merge_base, head, ref)
    scratch = Path(tempfile.mkdtemp(prefix="preflight-"))
    results, recorded = await run_checks(checks, revisions, scratch, args.check, paths)
    sys.stdout.write(summary(results, args.base) + "\n")
    outcomes = dict(results).values()
    word = "fail" if False in outcomes else "pending" if PENDING in outcomes else "pass"
    passed = word == "pass"
    await finalize_records(revisions, results, args.check, recorded, paths)
    say(f"Preflight finished in {clock() - started:.0f} s: {word}")
    reports = {"design-report.md", "agent-capacity.sarif"}
    if not passed or reports.intersection(await asyncio.to_thread(os.listdir, scratch)):
        sys.stdout.write(f"Preflight files: {scratch}\n")
    else:
        await asyncio.to_thread(shutil.rmtree, scratch)
    return 0 if passed else 1


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    sys.exit(asyncio.run(main()))
