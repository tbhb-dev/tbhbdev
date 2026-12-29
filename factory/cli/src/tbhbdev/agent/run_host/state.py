"""Data shared between run-host stages."""

import dataclasses
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

    from tbhbdev.agent import credentials, runfiles
    from tbhbdev.agent.model import Host, RunPaths, RunRequest, Settings


type BazelShutdown = dict[Path, tuple[str, tuple[int, int] | None]]
SETUP_STEPS = ("cli_bundle", "worktree", "hooks", "caches", "harness_start")
GIT_TRACE_FILE = "git.trace"
TIMEOUT_EXIT = 124


@dataclass
class Run:
    files: runfiles.RunFiles
    request: RunRequest
    settings: Settings
    host: Host
    home: Path
    tmpdir: Path
    started: float
    deadline: float
    timeout_deadline: float | None = None
    bazel_shutdown: BazelShutdown | None = None
    steer: bool = False
    # The launch span and the run's own `invoke_agent` span, as `traceparent` values.
    launch_trace: str | None = None
    traceparent: str | None = None
    # Monotonic seconds. `begun` and `waited` are marks; the rest are phase lengths,
    # None until the run reaches the end of that phase.
    begun: float = dataclasses.field(default_factory=time.monotonic)
    waited: float | None = None
    setup_seconds: float | None = None
    setup_steps: dict[str, float] = dataclasses.field(default_factory=dict)
    model_seconds: float | None = None
    publication_seconds: float | None = None
    end_reason: tuple[int, str] | None = None
    # Which step set the exit status: "harness", "wrapper" or "gate".
    exit_producer: str = "wrapper"
    sub_runs: list[dict[str, object]] = dataclasses.field(default_factory=list)

    @contextmanager
    def measure_setup(self, step: str) -> Generator[None]:
        started = time.monotonic()
        try:
            yield
        finally:
            elapsed = time.monotonic() - started
            self.setup_steps[step] = self.setup_steps.get(step, 0.0) + elapsed


@dataclass(frozen=True)
class Prepared:
    paths: RunPaths
    delivery: credentials.Delivery
    auth_before: str | None = dataclasses.field(repr=False)
    bases: tuple[Path, ...] = ()
    start: str | None = None
    setup_steps: dict[str, float] = dataclasses.field(default_factory=dict)
    # What starts in place of a harness for a run in afakt.
    client: tuple[str, ...] | None = None


class RunInterruptedError(Exception):
    """Escape I/O without Python retrying a built-in InterruptedError."""
