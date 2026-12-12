"""Recover refreshed Codex credentials and stop the signing agent."""

import os
import shutil
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING
lazy import subprocess  # nosec B404

from tenacity import Retrying, retry_if_exception_type

from tbhbdev.agent import credentials, process_group, runfiles
from tbhbdev.agent.model import Harness
from tbhbdev.agent.run_host.paths import planned_paths

if TYPE_CHECKING:
    from tbhbdev.agent.run_host.state import Prepared, Run


def claim_recovery_dir(parent: Path, name: str, instant: datetime) -> Path:
    """Create a private directory under PARENT stamped at INSTANT or later."""

    def claim() -> Path:
        nonlocal instant
        stamp = instant.strftime("%Y%m%dT%H%M%S.%fZ")
        directory = parent / f"{name}-{stamp}"
        try:
            directory.mkdir(mode=0o700)
        except FileExistsError:
            instant += timedelta(microseconds=1)
            raise
        return directory

    return Retrying(
        sleep=lambda _: None,
        retry=retry_if_exception_type(FileExistsError),
    )(claim)


def recover_auth(run: Run, destination: Path) -> Path:
    parent = runfiles.private_dir(run.home / ".codex-recovery")
    directory = claim_recovery_dir(parent, run.files.name, datetime.now(UTC))
    recovered = directory / "auth.json"
    destination.replace(recovered)
    return recovered


def _keep_rollouts(codex_home: Path, destination: Path) -> None:
    """Copy regular Codex rollout files under CODEX_HOME/sessions to DESTINATION."""
    sessions = codex_home / "sessions"
    if sessions.is_symlink():
        return
    suffixes = (".jsonl", ".jsonl.zst")
    write_flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
    for directory, _, names in os.walk(sessions):
        for name in sorted(names):
            source = Path(directory) / name
            if (
                not name.startswith("rollout-")
                or not name.endswith(suffixes)
                or source.is_symlink()
            ):
                continue
            runfiles.private_dir(destination.parent)
            runfiles.private_dir(destination)
            read_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
            write_fd = os.open(destination / name, write_flags, 0o600)
            with (
                os.fdopen(read_fd, "rb") as reader,
                os.fdopen(write_fd, "wb") as writer,
            ):
                os.fchmod(writer.fileno(), 0o600)
                shutil.copyfileobj(reader, writer)


def finish_auth(run: Run, prepared: Prepared | None) -> str | None:
    if run.request.harness is not Harness.CODEX:
        return None
    paths = planned_paths(run) if prepared is None else prepared.paths
    reason = None
    if prepared is not None and not run.files.uncertain:
        destination = Path(paths.codex_home) / "auth.json"
        reason = credentials.auth_write_back(
            run.home / ".codex" / "auth.json", destination, prepared.auth_before
        )
        if reason is not None:
            recovered = recover_auth(run, destination)
            reason = f"{reason.rstrip()}; recovery: {recovered}\n"
    kept = runfiles.state_home(run.home) / "tbhbdev" / "sessions" / "kept"
    try:
        _keep_rollouts(Path(paths.codex_home), kept / run.files.name / "codex")
    except OSError as error:
        run.files.write("log", f"codex rollout copy failed: {type(error).__name__}\n")
        return reason
    with suppress(FileNotFoundError):
        shutil.rmtree(paths.codex_home)
    return reason


def stop_agent(agent: subprocess.Popen[str]) -> bool:
    stopped = process_group.stop_started(agent.pid, 0, agent.poll) is not False
    if stopped:
        agent.wait()
    return stopped
