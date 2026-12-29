"""Exercise coordinator reviews through fake tools and run records."""

import dataclasses
import json
import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, NoReturn

import pytest

from tbhbdev.agent import cleanup, metadata, runfiles, transport
from tbhbdev.agent.driver import pull_history, reviews, startup
from tbhbdev.agent.launch import ship
from tbhbdev.agent.model import Invalid, Profile, RunRequest
from tbhbdev.support import ssh, tools
from tbhbdev.testing.builders import driver_scenarios
from tbhbdev.testing.builders.driver_scenarios import COMMIT, CONFIG, arguments
from tbhbdev.testing.fixtures.agent_cli_example import command, launch, run_agent

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from pytest_mock import MockerFixture

    from tbhbdev.agent.launch.decisions.metadata import Run
    from tbhbdev.support.json import JSON
    from tbhbdev.testing.builders.agent_driver import Remote


OTHER_COMMIT = "fedcba9876543210fedcba9876543210fedcba98"
RUNNING = transport.Reading("running", None, launched=True, session=True, text="")
BOT = "tbhb-dev-agent-reviews[bot]"
PULL = "repos/o/r/pulls/7"
CHECKS = "repos/o/r/commits/abc/check-runs"


def launch_as(name: str, remote: Remote, *options: str) -> int:
    argv = arguments(remote, *options)
    argv[-2] = name
    return run_agent(argv)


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


def test_a_host_that_does_not_know_the_first_run_still_counts_it_as_live(
    remote: Remote, mocker: MockerFixture
) -> None:
    second = recorded_review(remote)

    collision = transport.CollisionError("example-linux: run name collision")
    mocker.patch.object(transport, "read", autospec=True, side_effect=collision)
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


def test_only_a_forced_clean_ends_a_pending_launch(
    remote: Remote, capsys: pytest.CaptureFixture[str], mocker: MockerFixture
) -> None:
    real_send: Callable[..., None] = ship.send

    def send(*args: object) -> None:
        assert (command("status"), command("status", "--json")) == (0, 0)
        text, as_json = capsys.readouterr().out.splitlines()
        assert text.startswith("sample: phase=starting exit_code=unknown ")
        assert json.loads(as_json)["phase"] == "starting"
        assert (command("kill"), command("clean")) == (1, 1)
        assert capsys.readouterr().err.count("still starting") == 2
        assert launch_as("second", remote) == 1
        assert "run sample already runs brief" in capsys.readouterr().err
        assert command("clean", "--force") == 0
        real_send(*args)

    mocker.patch.object(ship, "send", autospec=True, side_effect=send)
    assert launch(remote) == 1
    assert "sample: not started" in capsys.readouterr().err
    assert not (remote.state / "sample.owner").exists()


@pytest.mark.parametrize(("module", "step"), [(ship, "send"), (metadata, "confirm")])
def test_the_record_of_a_killed_launcher_blocks_only_until_it_expires(
    remote: Remote, mocker: MockerFixture, module: object, step: str
) -> None:
    killed = mocker.patch.object(module, step, autospec=True, side_effect=SystemExit)
    with pytest.raises(SystemExit):
        launch(remote)
    mocker.stop(killed)
    age_first_run()
    assert (launch(remote), launch_as("second", remote)) == (1, 1)
    age_first_run(pending_until="2020-01-01T00:00:00+00:00")
    if step == "confirm":
        # The host still has the files of the killed launch.
        assert launch(remote) == 1
        assert command("clean", "--force") == 0
    assert launch(remote) == 0


@pytest.mark.parametrize(
    ("module", "step"), [(metadata, "find"), (cleanup.remote_cleanup, "clean")]
)
def test_clean_finds_a_record_that_moves_after_the_lookup(
    remote: Remote, mocker: MockerFixture, module: object, step: str
) -> None:
    assert launch(remote) == 0
    remote.configure(session=False)
    path = metadata.metadata_path("sample")
    real_step: Callable[..., object] = getattr(module, step)

    def move_after(*args: object, **options: object) -> object:
        result = real_step(*args, **options)
        if path.exists():
            os.utime(path, (0, 0))
            assert reviews.recorded_runs(CONFIG) == []
        return result

    mocker.patch.object(module, step, autospec=True, side_effect=move_after)
    assert command("clean", "--force") == 0
    assert not metadata.find("sample").exists()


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


def test_a_launch_reserves_its_name_and_asks_the_host_without_the_lock(
    remote: Remote, mocker: MockerFixture
) -> None:
    recorded_review(remote)

    def read(*_args: object, **_kwargs: object) -> transport.Reading:
        assert metadata.metadata_path("second").exists()
        with runfiles.try_lock(metadata.directory() / "launch.lock") as free:
            assert free
        return RUNNING

    asked = mocker.patch.object(transport, "read", autospec=True, side_effect=read)
    assert launch_as("second", remote, "--profile", "review", "--ref", COMMIT) == 1
    asked.assert_called_once()
    # The refused launch gave its name back.
    assert not metadata.metadata_path("second").exists()


def test_one_of_twenty_duplicate_launches_starts_and_reads_no_old_record(
    remote: Remote,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    """The folder holds 25,000 old records and three live runs of other briefs."""
    assert launch(remote) == 0
    folder = metadata.directory()
    record = (folder / "sample.json").read_text()
    (folder / "sample.json").unlink()
    for name in ("live-1", "live-2", "live-3"):
        (folder / f"{name}.json").write_text(record.replace('"brief"', f'"{name}"'))
    for number in range(25_000):
        old = folder / f"old-{number}.json"
        old.write_text("{}")
        os.utime(old, (0, 0))

    driver_scenarios.set_clock(monkeypatch, lambda: 0)
    quiet = "0.5 4 33554432 16777216 100 0 - -"
    mocker.patch.object(transport, "shell", autospec=True, return_value=quiet)
    mocker.patch.object(transport, "call", autospec=True, return_value="")
    mocker.patch.object(transport, "read", autospec=True, return_value=RUNNING)
    mocker.patch.object(startup, "poll_launch", autospec=True, return_value=0)
    send = mocker.patch.object(ship, "send", autospec=True, return_value=None)
    read = mocker.spy(reviews, "read_record")
    with ThreadPoolExecutor(20) as pool:
        names = [f"new-{number}" for number in range(20)]
        codes = list(pool.map(launch_as, names, [remote] * 20))
    assert sorted(codes) == [0] + [1] * 19
    assert capsys.readouterr().err.count("already runs brief brief") == 19
    send.assert_called_once()
    assert [path.stem for path in folder.glob("new-*.json")] == [names[codes.index(0)]]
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


def history_page(path: str, number: int = 1) -> str:
    return f"{path}?per_page=100&page={number}"


def github_review(number: int, login: str, body: str = "") -> JSON:
    return {
        "id": number,
        "user": {"login": login},
        "state": "COMMENTED",
        "commit_id": "abc",
        "submitted_at": f"day {number}",
        "body": body,
    }


def github_comment(number: int, review_id: int, login: str, **fields: object) -> JSON:
    base: JSON = {"id": number, "pull_request_review_id": review_id, "path": "a.py"}
    return base | {"user": {"login": login}, "body": f"text {number}"} | fields


def serve_github(mocker: MockerFixture, answers: dict[str, object]) -> list[str]:
    """Answer each read from ``answers``; a path it lacks fails."""
    reads: list[str] = []

    def gh(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        command, path = argv
        assert command == "api"
        reads.append(path)
        if path not in answers:
            return subprocess.CompletedProcess(argv, 1, "", "HTTP 404\n")
        answer = answers[path]
        text = answer if isinstance(answer, str) else json.dumps(answer)
        return subprocess.CompletedProcess(argv, 0, text, "")

    mocker.patch.object(tools, "gh", autospec=True, side_effect=gh)
    return reads


def no_history() -> dict[str, object]:
    return {
        history_page(f"{PULL}/reviews"): [],
        history_page(f"{PULL}/comments"): [],
        history_page(CHECKS): {"check_runs": []},
    }


def test_nothing_to_show(mocker: MockerFixture) -> None:
    serve_github(mocker, no_history())
    assert pull_history.material("o/r", 7, "", "abc") == (
        ("Issues", "The description names no issue."),
        ("Earlier reviews", "There is no earlier review."),
        ("Checks at the head", "There is no check at the head."),
    )


def test_material(mocker: MockerFixture) -> None:
    other = github_review(9, "other")
    first = [github_review(1, BOT, "first"), *[other] * 99]
    others = [github_comment(n, 9, "other") for n in range(100)]
    reads = serve_github(
        mocker,
        {
            "repos/o/r/issues/3": {"title": "A title", "body": "Its body."},
            history_page(f"{PULL}/reviews"): first,
            history_page(f"{PULL}/reviews", 2): [github_review(2, "tbhb")],
            history_page(f"{PULL}/comments"): others,
            history_page(f"{PULL}/comments", 2): [
                github_comment(201, 1, BOT, line=None, original_line=4),
                github_comment(202, 2, "tbhb", line=5, in_reply_to_id=201),
                github_comment(203, 1, BOT, line=None, original_line=None),
            ],
            history_page(CHECKS): {
                "check_runs": [
                    {"name": "lint", "conclusion": "success", "status": "completed"},
                    {"name": "test", "conclusion": None, "status": "queued"},
                ]
            },
        },
    )
    body = (
        "See [the issue](https://github.com/O/R/issues/3) and Issue: x/y#4, not "
        "https://github.com/o/r/pull/5.\nIssue: o/r#3"
    )
    issues, earlier, checks = pull_history.material("o/r", 7, body, "abc")
    assert issues[1] == (
        "O/R#3: A title\n\nIts body.\n\n"
        "x/y#4: in another repository, so its text is left out."
    )
    assert earlier[1] == (
        "Review 2 by tbhb (the operator)\nState: COMMENTED\nCommit: abc\n"
        "Date: day 2\n\n(no text)\n\n"
        "Comment 202 by tbhb (the operator) on a.py:5, a reply to 201\ntext 202\n\n"
        f"Review 1 by {BOT}\nState: COMMENTED\nCommit: abc\nDate: day 1\n\nfirst\n\n"
        f"Comment 201 by {BOT} on a.py:4 (outdated)\ntext 201\n\n"
        f"Comment 203 by {BOT} on a.py\ntext 203"
    )
    assert checks[1] == "lint: success\ntest: queued"
    assert [path for path in reads if "issues" in path] == ["repos/o/r/issues/3"]


@pytest.mark.parametrize(
    ("answers", "why"),
    [
        ({}, "HTTP 404"),
        ({history_page(f"{PULL}/reviews"): "<html>"}, "gh returned no JSON"),
        (
            {
                history_page(f"{PULL}/reviews", n): [github_review(n, "other")] * 100
                for n in range(1, 12)
            },
            "fills 10 pages",
        ),
    ],
)
def test_a_read_that_cannot_finish(
    mocker: MockerFixture, answers: dict[str, object], why: str
) -> None:
    reads = serve_github(mocker, answers)
    with pytest.raises(Invalid, match=why):
        pull_history.material("o/r", 7, "", "abc")
    assert len(reads) <= 10
