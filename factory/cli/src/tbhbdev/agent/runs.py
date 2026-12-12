"""Look up and stop an agent run by its run key, with typed answers."""

from dataclasses import dataclass

from tbhbdev.agent import lifecycle, metadata, runfiles, settings, transport
from tbhbdev.agent.model import Invalid
from tbhbdev.support import ssh


@dataclass(frozen=True)
class Started:
    """The launch began the run."""

    key: str


@dataclass(frozen=True)
class Adopted:
    """A run with this key already exists, so the launch left it alone."""

    key: str


@dataclass(frozen=True)
class Wait:
    """No host can take the run right now; try again later."""

    key: str
    reason: str


@dataclass(frozen=True)
class Refused:
    """The launch was refused by a rule; CODE is the exit status it reported."""

    key: str
    reason: str
    code: int | None = None


@dataclass(frozen=True)
class Failed:
    """The launch or stop broke; CODE is the exit status already reported."""

    key: str
    reason: str
    code: int | None = None


@dataclass(frozen=True)
class Stopped:
    """The run's process group was stopped, or had already ended."""

    key: str


@dataclass(frozen=True)
class Status:
    """A run's phase; EXIT_CODE is None while it runs or when HOST can't say."""

    key: str
    host: str
    phase: str
    exit_code: int | None


type LaunchAnswer = Started | Adopted | Wait | Refused | Failed
type StopAnswer = Stopped | Failed


def lookup(key: str) -> Status | None:
    """The run KEY's status, or None when no local record names it."""
    loaded = settings.load()
    try:
        run = metadata.load(loaded, key)
    except FileNotFoundError:
        return None
    try:
        reading, dead = lifecycle.observe(loaded, run)
    except ssh.TransportError:
        return Status(key, run.host.name, "unknown", None)
    return Status(
        key, run.host.name, "dead" if dead else reading.phase, reading.exit_code
    )


def stop(key: str) -> StopAnswer:
    """Stop the run KEY, whether or not this host holds its record."""
    loaded = settings.load()
    try:
        try:
            run = metadata.load(loaded, key)
        except FileNotFoundError:
            files = runfiles.RunFiles(metadata.directory(), key)
            code = lifecycle.kill_local(files, loaded.launch_wait_seconds)
        else:
            try:
                code = lifecycle.kill(loaded, run)
            except transport.CollisionError:
                metadata.not_owner(run)
    except Invalid as exc:
        return Failed(key, str(exc))
    return Stopped(key) if code == 0 else Failed(key, f"exit {code}", code)
