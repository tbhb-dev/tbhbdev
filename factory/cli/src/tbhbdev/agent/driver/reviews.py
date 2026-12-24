"""Find existing reviews and check whether they are still live."""

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.agent import lifecycle, transport
from tbhbdev.agent.driver.decisions.reviews import (
    BRIEF_KEY,
    canonical_repo,
    check_live_review,
    longest_run,
    past_time_limit,
    probe_note,
    review_key,
)
from tbhbdev.agent.metadata import file_ended, pending, read_record, records
from tbhbdev.agent.model import Invalid, Profile
from tbhbdev.support import ssh

if TYPE_CHECKING:
    import os
    from collections.abc import Callable, Iterable, Iterator

    from tbhbdev.agent.launch.decisions.metadata import Run
    from tbhbdev.agent.model import Settings


# The records one launch files away unread. More would hold the lock too long
# when a folder from before the month folders is full of them.
FILED_PER_LAUNCH = 500


def recorded_runs(settings: Settings) -> list[Run]:
    """The recorded runs that can still be live, the oldest record first.

    A record past its run's time limit moves to its month folder, so the next
    launch doesn't see it. Most are too old for any limit, and move unread. A
    pending record stays until it expires, and then its launcher was killed. The
    caller holds ``launch_lock``.
    """
    now = datetime.now(UTC)
    oldest = now.timestamp() - longest_run(settings)
    runs: list[tuple[float, Run]] = []
    ended: list[os.DirEntry[str]] = []
    unread: list[os.DirEntry[str]] = []
    for entry in records():
        try:
            written = entry.stat().st_mtime
            if written < oldest:
                unread.append(entry)
                continue
            run = read_record(settings, Path(entry))
        except Invalid, ValueError, FileNotFoundError:
            continue
        over = run.pending_until or past_time_limit(settings, run, now)
        if over and not pending(run):
            ended.append(entry)
        else:
            runs.append((written, run))
    file_ended([*ended, *unread[:FILED_PER_LAUNCH]])
    return [run for _, run in sorted(runs, key=lambda item: item[0])]


def refuse_live_duplicate(settings: Settings, run: Run, others: Iterable[Run]) -> None:
    """Refuse a duplicate review or a fifth live review among OTHERS.

    Two runs on one repository, commit and profile coexist only when both
    declare distinct variants. A run with no variant conflicts with every
    live run on that key. The cap applies across variants.

    A recorded run counts as live until the host reports its exit status, so
    an unreachable host or a run with no status also refuses. OTHERS come from
    ``recorded_runs``, which leaves out a run older than its time limit, because
    the host stops it by then. A record with no time limit stays live for six
    hours. The caller lists them and saves RUN under one ``launch_lock``, so two
    launches cannot both pass this check.

    Raises:
        Invalid: A live review conflicts on variant or the cap is reached.
    """
    key = review_key(run)
    live = _live_runs(settings, others, lambda other: review_key(other) == key)
    for count, (other, failure) in enumerate(live, start=1):
        check_live_review(run, other, count, failure)


def with_brief_name(attrs: list[str], profile: str, prompt_file: str) -> list[str]:
    """ATTRS, plus the brief name (the prompt file's stem) for a build run."""
    if profile != "build":
        return attrs
    name = re.sub(r"[^A-Za-z0-9._-]", "-", Path(prompt_file).stem)[:128]
    return [*attrs, f"{BRIEF_KEY}={name}"]


def refuse_live_duplicate_build(
    settings: Settings, run: Run, others: Iterable[Run]
) -> None:
    """Refuse a build run whose brief name a live build run on the repository has.

    Any other profile passes.

    The ended rule is that of ``refuse_live_duplicate``, and so are OTHERS.

    Raises:
        Invalid: A live build run launched from the same brief name.
    """
    if run.request.profile is not Profile.BUILD:
        return
    brief = dict(run.request.attributes).get(BRIEF_KEY)
    repo = canonical_repo(run.request.repo)

    def same_brief(other: Run) -> bool:
        return (
            other.request.profile is Profile.BUILD
            and canonical_repo(other.request.repo) == repo
            and dict(other.request.attributes).get(BRIEF_KEY) == brief
        )

    for other, failure in _live_runs(settings, others, same_brief):
        message = (
            f"{run.name}: run {other.name} already runs brief {brief} and "
            f"hasn't ended{probe_note(failure)}. Check `tbhbdev agent status "
            f"{other.name}` and use `tbhbdev agent clean --force {other.name}` "
            "once it ends"
        )
        raise Invalid(message)


def _live_runs(
    settings: Settings, others: Iterable[Run], matches: Callable[[Run], bool]
) -> Iterator[tuple[Run, str | None]]:
    """Yield each live run with the probe failure that kept it counted, if any.

    A pending run counts as live, and its host isn't asked. So does a run whose
    host answers with a collision, because it doesn't know the run.
    """
    for other in filter(matches, others):
        failure = None
        if other.pending_until is None:
            try:
                reading = transport.read(
                    settings, other.host, (other.name, other.owner)
                )
                if reading.exit_code is not None or lifecycle.process_lost(
                    settings, other, reading
                ):
                    continue
            except (ssh.TransportError, transport.CollisionError) as exc:
                failure = str(exc)
        yield other, failure
