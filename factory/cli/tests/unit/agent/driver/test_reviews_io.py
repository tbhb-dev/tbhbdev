"""Exercise coordinator reviews through fake tools and run records."""

import dataclasses
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, NoReturn

import pytest

from tbhbdev.agent import metadata, runfiles, transport
from tbhbdev.agent.driver import reviews, startup
from tbhbdev.agent.launch import command, ship
from tbhbdev.agent.model import Invalid, Profile, RunRequest
from tbhbdev.support import ssh
from tbhbdev.testing.builders.agent import noop
from tbhbdev.testing.builders.driver_scenarios import (
    COMMIT,
    CONFIG,
    arguments,
    set_clock,
)
from tbhbdev.testing.fixtures.agent_cli_example import launch, run_agent

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tbhbdev.agent.launch.decisions.metadata import Run
    from tbhbdev.testing.builders.agent_driver import Remote


OTHER_COMMIT = "fedcba9876543210fedcba9876543210fedcba98"
RUNNING = transport.Reading("running", None, launched=True, session=True, text="")


def refuse_live_duplicate(run: Run) -> None:
    """Check RUN against the recorded runs, as a launch does."""
    with metadata.launch_lock():
        others = reviews.recorded_runs(CONFIG)
    reviews.refuse_live_duplicate(CONFIG, run, others)


def recorded_review(remote: Remote, *extra: str) -> Run:
    """Launch `sample`, then return a copy named `second` to check against it."""
    assert launch(remote, "--profile", "review", "--ref", COMMIT, *extra) == 0
    second = metadata.load(CONFIG, "sample")
    second.name = "second"
    return second


def test_a_second_live_review_of_the_same_commit_is_refused(remote: Remote) -> None:
    second = recorded_review(remote)
    with pytest.raises(Invalid) as info:
        refuse_live_duplicate(second)
    assert str(info.value) == (
        f"second: run sample already reviews example-org/example-repo@{COMMIT} "
        "with the review profile and hasn't ended. "
        "Check `tbhbdev agent status sample` and use "
        "`tbhbdev agent clean --force sample` once it ends. "
        "For concurrent reviewers, launch both with distinct --variant values"
    )


def test_a_review_may_start_when_the_first_has_ended(remote: Remote) -> None:
    second = recorded_review(remote)
    remote.file(".phase", "finished\n")
    remote.file(".exit_code", "0\n")
    refuse_live_duplicate(second)


def test_an_unreachable_host_still_counts_the_first_run_as_live(
    remote: Remote, mocker: MockerFixture
) -> None:
    second = recorded_review(remote)

    def unreachable(*_args: object, **_kwargs: object) -> transport.Reading:
        message = "example-linux: transport failed"
        raise ssh.TransportError(message)

    mocker.patch.object(transport, "read", autospec=True, side_effect=unreachable)
    with pytest.raises(Invalid, match="hasn't ended"):
        refuse_live_duplicate(second)


def age_first_run(**request: object) -> None:
    """Rewrite the recorded `sample` run as started in 2020, unless REQUEST says."""
    path = metadata.metadata_path("sample")
    record = json.loads(path.read_text())
    record["started"] = "2020-01-01T00:00:00+00:00"
    record.update(request)
    path.write_text(json.dumps(record))


def lose_process(remote: Remote, *, session: bool = False) -> None:
    """Leave `sample` started ten minutes ago, with stub files and no log."""
    started = datetime.now(UTC) - timedelta(minutes=10)
    age_first_run(started=started.isoformat())
    remote.configure(session=session)


def test_a_run_whose_host_lost_its_process_no_longer_blocks(remote: Remote) -> None:
    second = recorded_review(remote)
    lose_process(remote)
    refuse_live_duplicate(second)


def test_a_run_with_a_live_process_still_blocks_after_startup(remote: Remote) -> None:
    second = recorded_review(remote)
    lose_process(remote, session=True)
    with pytest.raises(Invalid, match="hasn't ended"):
        refuse_live_duplicate(second)


def test_an_unreachable_host_refuses_and_names_the_probe_failure(
    remote: Remote, mocker: MockerFixture
) -> None:
    second = recorded_review(remote)
    lose_process(remote)
    message = "example-linux: transport failed"
    mocker.patch.object(
        transport, "read", autospec=True, side_effect=ssh.TransportError(message)
    )
    with pytest.raises(Invalid, match=f"hasn't ended.*probe failed: {message}"):
        refuse_live_duplicate(second)


def test_a_first_run_past_its_time_limit_no_longer_blocks(
    remote: Remote, mocker: MockerFixture
) -> None:
    second = recorded_review(remote)
    age_first_run(timeout=60)

    def no_read(*_args: object, **_kwargs: object) -> NoReturn:
        pytest.fail("past the limit, no read")

    mocker.patch.object(transport, "read", autospec=True, side_effect=no_read)
    refuse_live_duplicate(second)
    # It started in 2020, but its record is from this month.
    assert metadata.find("sample").parent.name == f"{datetime.now(UTC):%Y-%m}"


@pytest.mark.usefixtures("isolated_home")
def test_old_records_move_unread_in_batches_to_the_month_that_wrote_them(
    mocker: MockerFixture,
) -> None:
    folder = metadata.directory()
    folder.mkdir(parents=True)
    names = [f"old-{number}" for number in range(reviews.FILED_PER_LAUNCH + 1)]
    # The input files of a run on this host aren't records.
    for name in (*names, "old-0.request"):
        (folder / f"{name}.json").write_text("{")
        os.utime(folder / f"{name}.json", (0, 0))
    read = mocker.spy(reviews, "read_record")
    for left in (1, 0):
        assert reviews.recorded_runs(CONFIG) == []
        assert len(metadata.records()) == left
    read.assert_not_called()
    assert metadata.find("old-0") == folder / "ended.d/1970-01/old-0.json"
    assert (folder / "old-0.request.json").is_file()


@pytest.mark.parametrize("variant", [None, "b"])
def test_a_run_its_host_does_not_know_yet_counts_as_live(
    remote: Remote, mocker: MockerFixture, variant: str | None
) -> None:
    second = recorded_review(remote, "--variant", "a")
    second.request = dataclasses.replace(second.request, variant=variant)
    collision = transport.CollisionError("example-linux: run name collision")
    mocker.patch.object(transport, "read", autospec=True, side_effect=collision)
    if variant is None:
        with pytest.raises(Invalid, match="hasn't ended"):
            refuse_live_duplicate(second)
    else:
        refuse_live_duplicate(second)


def test_a_record_that_disappears_during_the_scan_is_skipped(
    remote: Remote, mocker: MockerFixture
) -> None:
    second = recorded_review(remote)
    mocker.patch.object(
        reviews, "read_record", autospec=True, side_effect=FileNotFoundError
    )
    refuse_live_duplicate(second)


@pytest.mark.parametrize("change", ["commit", "profile"])
def test_another_commit_or_profile_does_not_count_as_a_duplicate(
    remote: Remote, change: str
) -> None:
    second = recorded_review(remote)
    (metadata.directory() / "broken.json").write_text("{")
    changes: dict[str, RunRequest] = {
        "commit": dataclasses.replace(second.request, commit=OTHER_COMMIT),
        "profile": dataclasses.replace(second.request, profile=Profile.BUILD),
    }
    second.request = changes[change]
    refuse_live_duplicate(second)


def test_a_launch_reserves_its_name_under_the_lock_and_asks_the_host_without_it(
    remote: Remote, mocker: MockerFixture
) -> None:
    recorded_review(remote)
    real_save = metadata.save

    def save(run: Run) -> None:
        with runfiles.try_lock(metadata.directory() / "launch.lock") as free:
            assert not free
        real_save(run)

    def read(*_args: object, **_kwargs: object) -> transport.Reading:
        assert metadata.metadata_path("second").exists()
        with runfiles.try_lock(metadata.directory() / "launch.lock") as free:
            assert free
        return RUNNING

    mocker.patch.object(metadata, "save", autospec=True, side_effect=save)
    asked = mocker.patch.object(transport, "read", autospec=True, side_effect=read)
    argv = arguments(remote, "--profile", "review", "--ref", COMMIT)
    argv[-2] = "second"
    assert run_agent(argv) == 1
    asked.assert_called_once()
    # The refused launch gave its name back.
    assert not metadata.metadata_path("second").exists()


def test_one_of_twenty_duplicate_launches_starts_and_reads_no_old_record(
    remote: Remote, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    """The folder holds 25,000 old records and three live runs of other briefs."""
    assert launch(remote) == 0
    live = metadata.load(CONFIG, "sample")
    metadata.metadata_path("sample").unlink()
    for name in ("live-1", "live-2", "live-3"):
        live.name = name
        attributes = ((reviews.BRIEF_KEY, name),)
        live.request = dataclasses.replace(live.request, attributes=attributes)
        metadata.save(live)
    folder = metadata.directory()
    for number in range(25_000):
        old = folder / f"old-{number}.json"
        old.write_text("{}")
        os.utime(old, (0, 0))
    shipped: list[str] = []
    refused: list[str] = []

    def send(_config: object, _host: object, run: Run, *_rest: object) -> None:
        shipped.append(run.name)

    def slow_read(
        _config: object, _host: object, target: tuple[str, str], **_kwargs: object
    ) -> transport.Reading:
        time.sleep(0.1)
        if target[0] not in shipped:
            raise transport.CollisionError(target[0])
        return RUNNING

    def start(number: int) -> None:
        argv = arguments(remote)[1:]
        argv[-2] = f"new-{number}"
        try:
            assert command.main(argv, "launch") == 0
        except Invalid as exc:
            refused.append(str(exc))

    set_clock(monkeypatch, lambda: 0)
    quiet = "0.5 4 33554432 16777216 100 0 - -"
    mocker.patch.object(transport, "shell", autospec=True, return_value=quiet)
    mocker.patch.object(transport, "call", autospec=True, side_effect=noop)
    mocker.patch.object(transport, "read", autospec=True, side_effect=slow_read)
    mocker.patch.object(startup, "poll_launch", autospec=True, return_value=0)
    mocker.patch.object(ship, "send", autospec=True, side_effect=send)
    read = mocker.spy(reviews, "read_record")
    with ThreadPoolExecutor(20) as pool:
        list(pool.map(start, range(20)))
    assert len(shipped) == 1
    assert len(refused) == 19
    assert all("already runs brief brief" in reason for reason in refused)
    assert [path.stem for path in folder.glob("new-*.json")] == shipped
    assert not [c for c in read.call_args_list if c.args[1].name.startswith("old-")]


def test_two_declared_variants_may_review_one_commit(remote: Remote) -> None:
    second = recorded_review(remote, "--variant", "a")
    second.request = dataclasses.replace(second.request, variant="b")
    refuse_live_duplicate(second)


def test_a_fifth_live_review_of_the_same_commit_is_refused(
    remote: Remote, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    review = recorded_review(remote, "--variant", "one")
    mocker.patch.object(transport, "read", autospec=True, return_value=RUNNING)
    for variant in ("two", "three", "four"):
        review.name = f"review-{variant}"
        review.request = dataclasses.replace(review.request, variant=variant)
        refuse_live_duplicate(review)
        metadata.save(review)

    stream = mocker.patch.object(
        ship,
        "send",
        autospec=True,
        side_effect=AssertionError("started a fifth review"),
    )
    argv = arguments(
        remote, "--profile", "review", "--ref", COMMIT, "--variant", "five"
    )
    argv[-2] = "review-five"
    assert run_agent(argv) == 1
    assert "already has 4 live reviews" in capsys.readouterr().err
    assert not metadata.metadata_path("review-five").exists()
    stream.assert_not_called()


@pytest.mark.parametrize(
    ("first", "later"),
    [
        (None, "b"),
        ("a", None),
        ("a", "a"),
        (None, None),
    ],
)
def test_a_run_without_a_variant_or_with_the_same_one_is_a_duplicate(
    remote: Remote, first: str | None, later: str | None
) -> None:
    second = recorded_review(remote, *(("--variant", first) if first else ()))
    second.request = dataclasses.replace(second.request, variant=later)
    with pytest.raises(Invalid, match="hasn't ended"):
        refuse_live_duplicate(second)


@pytest.mark.parametrize("field", ["role", "class_"])
def test_a_different_role_or_class_alone_is_still_a_duplicate(
    remote: Remote, field: str
) -> None:
    second = recorded_review(remote)
    changes: dict[str, RunRequest] = {
        "role": dataclasses.replace(second.request, role="b"),
        "class_": dataclasses.replace(second.request, class_="b"),
    }
    second.request = changes[field]
    with pytest.raises(Invalid, match="hasn't ended"):
        refuse_live_duplicate(second)
