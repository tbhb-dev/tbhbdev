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
    past_time_limit,
    probe_note,
    review_key,
)
from tbhbdev.agent.metadata import directory, load
from tbhbdev.agent.model import Invalid, Profile
from tbhbdev.support import ssh

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from tbhbdev.agent.launch.decisions.metadata import Run
    from tbhbdev.agent.model import Settings


def refuse_live_duplicate(settings: Settings, run: Run) -> None:
    """Refuse a duplicate review or a fifth live review of the same commit.

    Two runs on one repository, commit and profile coexist only when both
    declare distinct variants. A run with no variant conflicts with every
    live run on that key. The cap applies across variants.

    A recorded run counts as live until the host reports its exit status, so
    an unreachable host or a run with no status also refuses. A run older than
    its time limit no longer counts, because the host stops it by then. A
    record with no time limit stays live for six hours. The caller holds
    ``launch_lock`` so two launches cannot both pass this check.

    Raises:
        Invalid: A live review conflicts on variant or the cap is reached.
    """
    key = review_key(run)
    live = _live_runs(settings, lambda other: review_key(other) == key)
    for count, (other, failure) in enumerate(live, start=1):
        check_live_review(run, other, count, failure)


def with_brief_name(attrs: list[str], profile: str, prompt_file: str) -> list[str]:
    """ATTRS, plus the brief name (the prompt file's stem) for a build run."""
    if profile != "build":
        return attrs
    name = re.sub(r"[^A-Za-z0-9._-]", "-", Path(prompt_file).stem)[:128]
    return [*attrs, f"{BRIEF_KEY}={name}"]


def refuse_live_duplicate_build(settings: Settings, run: Run) -> None:
    """Refuse a build run whose brief name a live build run on the repository has.

    Any other profile passes.

    The ended and past-time-limit rules are those of ``refuse_live_duplicate``,
    and so is the lock the caller holds.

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

    for other, failure in _live_runs(settings, same_brief):
        message = (
            f"{run.name}: run {other.name} already runs brief {brief} and "
            f"hasn't ended{probe_note(failure)}. Check `tbhbdev agent status "
            f"{other.name}` and use `tbhbdev agent clean --force {other.name}` "
            "once it ends"
        )
        raise Invalid(message)


def _live_runs(
    settings: Settings, matches: Callable[[Run], bool]
) -> Iterator[tuple[Run, str | None]]:
    """Yield each live run with the probe failure that kept it counted, if any."""
    for path in sorted(directory().glob("*.json")):
        try:
            other = load(settings, path.stem)
        except Invalid, ValueError, FileNotFoundError:
            continue
        if not matches(other) or past_time_limit(settings, other, datetime.now(UTC)):
            continue
        try:
            reading = transport.read(settings, other.host, (other.name, other.owner))
            if reading.exit_code is not None or lifecycle.process_lost(
                settings, other, reading
            ):
                continue
        except ssh.TransportError as exc:
            yield other, str(exc)
        else:
            yield other, None
