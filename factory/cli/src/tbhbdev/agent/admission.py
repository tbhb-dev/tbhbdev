"""Check and reserve host-wide launch slots."""

import argparse
import os
import pwd
import signal
import stat
import sys
import time
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.agent.model import Invalid, Profile
from tbhbdev.support import arguments, locks

if TYPE_CHECKING:
    from collections.abc import Generator

    from tbhbdev.agent.model import Host

ROOT = Path("/var/tmp/tbhbdev-agent-admission")  # noqa: S108  # nosec B108  # Sticky directory with no-follow opens and slot owner and mode checks.
SLOT_FULL = "full"
_DIRECTORY_MODE = 0o1777
# A run's first checkout and Bazel start take minutes, and its memory peak
# (about 4.5 GiB) is reached by then. After this long a held slot's memory is
# assumed to be in the host's available memory, so the launch check stops
# charging it a reservation.
RECENT_SECONDS = 300
COUNT_SECONDS = 10


class SlotFullError(Invalid):
    """No slot is available to the requested profile."""


def _owner_ids(accounts: tuple[str, ...]) -> set[int]:
    user_ids = {0, os.getuid()}
    for account in accounts:
        with suppress(KeyError):
            user_ids.add(pwd.getpwnam(account).pw_uid)
    return user_ids


@contextmanager
def _directory(root: Path) -> Generator[int]:
    with suppress(FileExistsError):
        root.mkdir(mode=_DIRECTORY_MODE)
    fd = os.open(root, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        info = os.fstat(fd)
        # mkdir applies the umask, so another launch can see the new directory
        # before its creator widens it, or after the creator died. Widen a
        # directory this account owns instead of refusing.
        if stat.S_IMODE(info.st_mode) != _DIRECTORY_MODE and info.st_uid == os.getuid():
            os.fchmod(fd, _DIRECTORY_MODE)
        if stat.S_IMODE(os.fstat(fd).st_mode) != _DIRECTORY_MODE:
            message = f"agent admission directory must have mode {_DIRECTORY_MODE:o}"
            raise Invalid(message)
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _slot(
    directory: int, name: str, owner_ids: set[int], *, create: bool = False
) -> Generator[int]:
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    # Open existing files without O_CREAT so Linux's sticky-directory
    # protection lets us inspect their ownership.
    if create:
        with suppress(FileExistsError):
            fd = os.open(name, flags | os.O_CREAT | os.O_EXCL, 0o644, dir_fd=directory)
            try:
                os.fchmod(fd, 0o644)
            finally:
                os.close(fd)
    fd = os.open(name, flags, dir_fd=directory)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            message = "agent admission slot must be a regular file"
            raise Invalid(message)
        if info.st_uid not in owner_ids:
            message = (
                "agent admission slot must be owned by the current uid, root, "
                "or a configured agent account"
            )
            raise Invalid(message)
        if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            message = "agent admission slot must not be group- or other-writable"
            raise Invalid(message)
        yield fd
    finally:
        os.close(fd)


def _claim_time(directory: int, name: str, owner_ids: set[int]) -> float | None:
    for uid in owner_ids:
        stamp = f"claim-{name}-{uid}"
        with suppress(FileNotFoundError), _slot(directory, stamp, owner_ids) as fd:
            try:
                locks.acquire(fd, blocking=False)
            except BlockingIOError:
                return os.fstat(fd).st_mtime
    return None


def _stamp_claim(
    slot: ExitStack, directory: int, name: str, owner_ids: set[int]
) -> None:
    # Slot files outlive runs and are opened read-only across accounts, so
    # another account can't utime a slot file it didn't create. Hold a
    # per-account locked stamp file instead; if stamping fails, no stamp is
    # held and active_count counts the slot as recent.
    stamp_name = f"claim-{name}-{os.getuid()}"
    with ExitStack() as stamp, suppress(PermissionError):
        fd = stamp.enter_context(_slot(directory, stamp_name, owner_ids, create=True))
        locks.acquire(fd, blocking=False)
        os.utime(fd)
        slot.push(stamp.pop_all())


def _active(
    directory: int, profile: Profile, owner_ids: set[int]
) -> dict[str, float | None]:
    """The held slots of PROFILE, mapped to the claim time or None if unknown."""
    active: dict[str, float | None] = {}
    for name in os.listdir(directory):
        if name.startswith(f"{profile}-"):
            with _slot(directory, name, owner_ids) as fd:
                try:
                    locks.acquire(fd, blocking=False)
                except BlockingIOError:
                    active[name] = _claim_time(directory, name, owner_ids)
    return active


def _held(
    directory: int, owner_ids: set[int]
) -> dict[Profile, dict[str, float | None]]:
    """The held slots of every profile, so a read run never counts as a review."""
    return {profile: _active(directory, profile, owner_ids) for profile in Profile}


@contextmanager
def _available(
    root: Path,
    host_name: str,
    profile: Profile,
    limit: int | None,
    owner_ids: set[int],
) -> Generator[tuple[int, dict[str, float | None]]]:
    if limit is None:
        message = f"{host_name}: the request carries no max_concurrent_runs"
        raise Invalid(message)
    with (
        _directory(root) as directory,
        _slot(directory, "admission.lock", owner_ids, create=True) as guard,
    ):
        locks.acquire(guard)
        held = _held(directory, owner_ids)
        if sum(map(len, held.values())) >= limit:
            message = (
                f"{host_name}: no agent slot available (max_concurrent_runs={limit})"
            )
            raise SlotFullError(message)
        yield directory, held[profile]


@contextmanager
def reserve(
    root: Path, host: Host, profile: Profile, limit: int | None
) -> Generator[None]:
    """Check both slot counts and claim capacity under one shared lock.

    LIMIT is the launcher's ``max_concurrent_runs`` for the host. The run
    host's own account config can lack the host, so its default must never
    decide the cap.

    Raises:
        Invalid: LIMIT is None, or no slot is free.
    """
    owner_ids = _owner_ids(host.accounts)
    with ExitStack() as slot:
        with _available(root, host.name, profile, limit, owner_ids) as (
            directory,
            active,
        ):
            names = (f"{profile}-{i}" for i in range(len(active) + 1))
            name = next(candidate for candidate in names if candidate not in active)
            fd = slot.enter_context(_slot(directory, name, owner_ids, create=True))
            locks.acquire(fd, blocking=False)
            _stamp_claim(slot, directory, name, owner_ids)
        yield


def active_count(root: Path, accounts: tuple[str, ...]) -> tuple[int, int]:
    """Count held build, review and read slots under ROOT, in total and recently.

    A slot is recent when it was claimed less than RECENT_SECONDS ago or when
    its claim time was not recorded.
    """
    owner_ids = _owner_ids(accounts)
    with (
        _directory(root) as directory,
        _slot(directory, "admission.lock", owner_ids, create=True) as guard,
    ):
        locks.acquire(guard)
        now = time.time()
        claimed = [
            at
            for slots in _held(directory, owner_ids).values()
            for at in slots.values()
        ]
        return len(claimed), sum(
            at is None or now - at < RECENT_SECONDS for at in claimed
        )


def count_main(argv: list[str], prog: str) -> int:
    """Print `TOTAL RECENT`, the active build, review and read slots on this host.

    RECENT counts the slots claimed within RECENT_SECONDS.
    """
    parser = argparse.ArgumentParser(prog=prog)
    parser.add_argument("accounts", nargs="*")
    args = arguments.parse(parser, argv)
    if isinstance(args, int):
        return args
    # Keep a shorter alarm inherited across exec from the launcher's probe.
    # The default SIGALRM action also stops a stall inside a system call.
    remaining, _ = signal.getitimer(signal.ITIMER_REAL)
    signal.setitimer(signal.ITIMER_REAL, min(remaining or COUNT_SECONDS, COUNT_SECONDS))
    try:
        total, recent = active_count(ROOT, tuple(args.accounts))
        print(total, recent)
    except (Invalid, OSError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 1
    else:
        return 0
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def main(argv: list[str], prog: str) -> int:
    """Report whether the launching profile can claim a slot on this host."""
    parser = argparse.ArgumentParser(prog=prog)
    parser.add_argument("host")
    parser.add_argument("profile", type=Profile, choices=list(Profile))
    parser.add_argument("limit", type=int)
    parser.add_argument("accounts", nargs="*")
    args = arguments.parse(parser, argv)
    if isinstance(args, int):
        return args
    try:
        owner_ids = _owner_ids(tuple(args.accounts))
        with _available(ROOT, args.host, args.profile, args.limit, owner_ids):
            return 0
    except SlotFullError:
        print(SLOT_FULL)
        return 0
    except (Invalid, OSError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 1
