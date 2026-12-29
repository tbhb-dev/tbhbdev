"""Check who made a headless review, and that the host posts it once."""

import json
from pathlib import Path
from typing import TYPE_CHECKING, cast, override

import httpx2
import pytest
lazy from pytest_mock import MockerFixture, MockType

from tbhbdev.agent import (
    afakt_answer,
    credentials,
    lifecycle,
    review_post,
    runfiles,
)
from tbhbdev.agent.model import Harness, Invalid, RunPaths
from tbhbdev.agent.run_host import harness as host_harness
from tbhbdev.agent.run_host import publication, state
from tbhbdev.content.review import check_review
from tbhbdev.identity.commit.grammar import check_message
from tbhbdev.identity.records import hx, sha256_64
from tbhbdev.merge import review_gate
from tbhbdev.merge.github import ATTRIBUTION
from tbhbdev.support.model import LAUNCH_VERSION_ENV
from tbhbdev.testing.builders.agent_host_example import (
    commit,
    git,
    make_run,
    preparation,
)
from tbhbdev.testing.cue import use_cue

if TYPE_CHECKING:
    from collections.abc import Callable

__all__ = ["pytestmark"]

pytestmark = pytest.mark.usefixtures("host_run")


@pytest.mark.parametrize(
    ("banner", "expected"),
    [
        ("2.1.333 (Claude Code)", {LAUNCH_VERSION_ENV: "2.1.333"}),
        ("1.5.25", {LAUNCH_VERSION_ENV: "1.5.25"}),
        ("codex-cli 0.171.0", {LAUNCH_VERSION_ENV: "0.171.0"}),
        ("no version here", {}),
    ],
)
def test_launch_version_is_read_from_the_harness_binary(
    tmp_path: Path, banner: str, expected: dict[str, str]
) -> None:
    binary = tmp_path / "harness"
    binary.write_text(f"#!/bin/sh\necho '{banner}'\n")
    binary.chmod(0o755)
    assert host_harness.launch_version(str(binary)) == expected


def test_launch_version_ignores_a_missing_binary(tmp_path: Path) -> None:
    assert host_harness.launch_version(str(tmp_path / "absent")) == {}


@pytest.mark.parametrize(
    "configuration",
    [
        (Harness.CODEX, "gpt-6.2-sol", "codex"),
        (Harness.CLAUDE, "claude-opus-5-5", "claude-code"),
        (Harness.AGY, "gemini-3.8-flash-low", "antigravity"),
    ],
)
@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        (None, "missing root session record"),
        ({"run": sha256_64("another run")}, "missing run hash in session records"),
        ({"root": sha256_64("parent")}, "missing root session hash"),
        ({"harness": "{slug}"}, "missing {slug} harness version"),
        ({"harness": "{slug}:"}, "missing {slug} harness version"),
        ({"harness": "other:1.2.3"}, "missing {slug} harness version"),
    ],
)
def test_review_without_session_or_version_refuses_to_post(
    tmp_path: Path,
    mocker: MockerFixture,
    configuration: tuple[Harness, str, str],
    changes: dict[str, str] | None,
    reason: str,
) -> None:
    harness, model, slug = configuration
    commit = "a" * 40
    claude = "primary" if harness is Harness.CLAUDE else None
    run = make_run(
        tmp_path,
        profile="review",
        reason="review",
        commit=commit,
        harness=harness.value,
        model=model,
        timeout=60,
        claude_profile=claude,
    )
    h, t = str(run.home), str(run.tmpdir)
    w = str(runfiles.private_dir(run.home / "worktree"))
    c = str(runfiles.private_dir(run.tmpdir.parent / "codex"))
    paths = RunPaths(h, w, t, c, str(run.tmpdir / "audit"))
    delivery = credentials.Delivery({}, None, claude_profile=None)
    prepared = state.Prepared(paths, delivery, None)
    records = Path(prepared.paths.worktree) / ".git" / "tbhbdev-state"
    sessions = records / "sessions"
    sessions.mkdir(parents=True)
    run_hash, root = sha256_64(run.files.name), sha256_64("session")
    if changes is not None:
        record = {"run": run_hash, "root": root, "harness": f"{slug}:1.2.3"}
        record.update({key: value.format(slug=slug) for key, value in changes.items()})
        (sessions / f"{hx(root)}.json").write_text(json.dumps(record))
    (records / "review-7.md").write_text(
        f"---\npr: 7\ncommit_id: '{commit}'\nevent: COMMENT\n---\n\n"
        "## Summary\n\nOk.\n\n## Verification\n\n- Read.\n"
    )
    run.files.write("out.final", f"Review complete.\nVERDICT: GO {commit}\n")

    def unexpected_call(*_args: object, **_kwargs: object) -> None:
        pytest.fail("review posting tried to request a token or call GitHub")

    for target, name in ((credentials, "review_post_token"), (httpx2, "request")):
        mocker.patch.object(target, name, side_effect=unexpected_call, autospec=True)
    expected = f"{reason.format(slug=slug)} for run {run.files.name} ({run_hash})"
    assert not review_post.posted(run, prepared)
    assert run.files.path("log").read_text() == f"review not posted: {expected}\n"


def message(model: str) -> str:
    return f"fix: x\n\nGenerated-by: LLM harness=codex;model={model}"


def test_makers_leaves_out_what_main_holds(tmp_path: Path) -> None:
    git(tmp_path, "init", "--initial-branch=main")
    commit(tmp_path, "initial")
    git(tmp_path, "switch", "-c", "work")
    commit(tmp_path, message("openai:gpt"))
    git(tmp_path, "switch", "main")
    commit(tmp_path, "by hand, on main")
    git(tmp_path, "switch", "work")
    name = ("-c", "user.name=Example", "-c", "user.email=example@example.com")
    git(tmp_path, *name, "merge", "--no-ff", "main", "-m", message("anthropic:opus"))
    assert review_post.makers(tmp_path, "main", "work") == {"anthropic", "openai"}

    with pytest.raises(Invalid, match=r"no commit in work\.\.work"):
        review_post.makers(tmp_path, "work", "work")
    bad = commit(tmp_path, "by hand")
    with pytest.raises(Invalid, match=f"commit {bad} has no Generated-by"):
        review_post.makers(tmp_path, "main", "work")


@pytest.mark.parametrize(
    ("harness", "model", "expected"),
    [
        (Harness.CLAUDE, "claude-opus-5-5", "anthropic"),
        (Harness.CODEX, "gpt-6.2-sol", "openai"),
        (Harness.AGY, "gemini-3.8-flash-high", "gcp.gemini"),
        (Harness.AGY, "claude-opus-5-5-high", "anthropic"),
        (Harness.AGY, "unknown", None),
        (Harness.CODEX, "unknown", None),
        (Harness.CLAUDE, None, None),
    ],
)
def test_provider_of(harness: Harness, model: str | None, expected: str | None) -> None:
    assert review_post.provider_of(harness, model) == expected


LAUNCH = f"agent_launch_{'0' * 26}"
OTHER = "b" * 40
ANSWER = """Done.
<review-draft>
---
pr: 7
commit_id: 'HEAD'
event: APPROVE
---

## Summary

The tests cover the changed path.

## Verification

- Read the diff.
</review-draft>

VERDICT: GO HEAD
"""


class Launch:
    """A run whose launch in afakt has answered, and a fake GitHub."""

    def __init__(self, tmp_path: Path, mocker: MockerFixture) -> None:
        self.clone = tmp_path / "home" / "worktree"
        self.clone.mkdir(parents=True)
        git(self.clone, "init", "--initial-branch=main")
        self.root = commit(self.clone, "root")
        self.base = commit(self.clone, "initial")
        self.live_base = "main"
        self.answer, self.record = ANSWER, json.dumps({"launch_id": LAUNCH})
        self.maker, self.live_head = "openai:gpt", ""
        self.request: dict[str, object] = {
            "harness": "claude",
            "model": "claude-opus-5-5",
            "claude_profile": "primary",
        }
        self.pr = "7"
        self.tmp_path = tmp_path
        self.calls: list[tuple[str, str]] = []
        self.body = self.log = ""
        self.token = mocker.patch.object(
            credentials, "review_post_token", autospec=True, return_value="fake"
        )
        mocker.patch.object(
            credentials, "fetch_token", autospec=True, return_value="reader"
        )
        mocker.patch.object(httpx2, "request", autospec=True, side_effect=self.github)

    def github(self, method: str, url: str, **options: object) -> httpx2.Response:
        self.calls.append((method, url.partition("/example-repo/")[2]))
        data: object = {
            "state": "open",
            "head": {"sha": self.live_head},
            "base": {"ref": "a#b"},
        }
        if "/compare/" in url:
            sha = git(self.clone, "merge-base", self.live_base, self.live_head)
            data = {"merge_base_commit": {"sha": sha}}
        elif method == "POST":
            self.body = cast("dict[str, str]", options["json"])["body"]
            data = {"id": 9}
        return httpx2.Response(200, json=data, request=httpx2.Request(method, url))

    def posted(self) -> bool:
        git(self.clone, "switch", "-c", "work")
        head = commit(self.clone, message(self.maker))
        git(self.clone, "switch", "main")
        commit(self.clone, "main moves on")
        git(self.clone, "switch", "work")
        self.live_head = self.live_head or head
        run = make_run(
            self.tmp_path,
            profile="review",
            commit=head,
            reason="review",
            attributes={"tbhb.brief.pr": self.pr, "tbhb.run.merge_base": self.base},
            **self.request,
        )
        run.files.write("out", self.answer.replace("HEAD", head))
        if self.record:
            run.files.write("afakt.json", self.record)
        result = afakt_answer.posted(run, preparation(run))
        log = run.files.path("log")
        self.log = log.read_text() if log.exists() else ""
        assert result == run.files.path("review").exists() == bool(self.body)
        return result


@pytest.fixture
def launch(tmp_path: Path, mocker: MockerFixture, stub_gitleaks: MockType) -> Launch:
    del stub_gitleaks
    use_cue(mocker)
    return Launch(tmp_path, mocker)


@pytest.mark.parametrize(
    ("changes", "reason"),
    [
        ({"answer": ANSWER.replace("GO HEAD", f"GO {OTHER}")}, "one verdict line"),
        ({"answer": ANSWER.replace("GO HEAD", "GO")}, "one verdict line"),
        ({"answer": f"{ANSWER}Bye.\n"}, "one verdict line"),
        ({"answer": ANSWER.replace("'HEAD'", f"'{OTHER}'")}, "isn't the commit"),
        ({"answer": ANSWER.replace(": GO", ": BLOCK")}, "event is APPROVE"),
        ({"answer": ANSWER.replace("APPROVE", "COMMENT")}, "needs a decision"),
        ({"answer": f"<review-draft>\n</review-draft>\n{ANSWER}"}, "exactly one"),
        ({"answer": "\n"}, "answer of the launch is empty"),
        ({"answer": ANSWER.replace("Read", "x" * 65536)}, "exceeds 64 KiB"),
        ({"record": ""}, "No such file"),
        ({"record": "{"}, "Expecting property name"),
        ({"record": '{"launch_id": null}'}, "no valid ID"),
        ({"record": json.dumps({"launch_id": f"{LAUNCH}0"})}, "no valid ID"),
        ({"maker": "anthropic:opus"}, "anthropic wrote part of the change"),
        ({"maker": "unknown"}, "no known provider"),
        ({"request": {"harness": "codex", "model": "unknown"}}, "model is unknown"),
        ({"pr": "0"}, "names no pull request"),
    ],
)
def test_an_answer_that_does_not_fit_makes_no_posting_token(
    launch: Launch, changes: dict[str, object], reason: str
) -> None:
    vars(launch).update(changes)
    assert not launch.posted()
    assert reason in launch.log
    launch.token.assert_not_called()
    assert launch.calls == []


def test_an_answer_with_a_secret_makes_no_posting_token(
    launch: Launch, stub_gitleaks: MockType
) -> None:
    stub_gitleaks.side_effect = SystemExit("flagged")
    assert not launch.posted()
    assert "flagged" in launch.log
    launch.token.assert_not_called()


@pytest.mark.parametrize(
    ("changed", "reason"),
    [("live_head", "head moved"), ("live_base", "another merge base")],
)
def test_an_approval_of_a_changed_pull_request_is_refused(
    launch: Launch, changed: str, reason: str
) -> None:
    setattr(launch, changed, launch.root)
    assert not launch.posted()
    assert reason in launch.log


def test_a_blocking_verdict_posts_whatever_the_live_base_is(launch: Launch) -> None:
    finding = "- F1: P1 correctness A row is lost. Occurs when: a caller retries."
    sections = f"## Findings\n\n{finding}\n\n## Verification"
    blocking = ANSWER.replace("APPROVE", "REQUEST_CHANGES").replace(": GO", ": BLOCK")
    launch.answer = blocking.replace("## Verification", sections)
    launch.live_base = launch.root
    assert launch.posted(), launch.log
    assert launch.calls == [("POST", "pulls/7/reviews")]


@pytest.mark.parametrize(
    ("harness", "slug", "model", "maker"),
    [
        ("claude", "claude-code", "claude-opus-5-5", "openai:gpt"),
        ("codex", "codex", "gpt-6.2-sol", "anthropic:opus"),
    ],
)
def test_a_review_in_afakt_names_its_launch(
    launch: Launch, harness: str, slug: str, model: str, maker: str
) -> None:
    profile = "primary" if harness == "claude" else None
    launch.request = {"harness": harness, "model": model, "claude_profile": profile}
    launch.maker = maker
    planted = launch.clone / ".git" / "tbhbdev-state" / "review-8.md"
    planted.parent.mkdir()
    planted.write_text("A planted draft.")
    assert launch.posted(), launch.log
    # The comparison names the branch, which has moved on since.
    compared = f"compare/a%23b...{launch.live_head}?per_page=1"
    assert launch.calls == [
        ("GET", "pulls/7"),
        ("GET", compared),
        ("POST", "pulls/7/reviews"),
    ]
    assert not check_review(launch.body, event="APPROVE", posted=True)
    trailer = launch.body.rstrip().rpartition("\n")[2]
    assert trailer.endswith(f";launch={LAUNCH}")
    assert "unknown attribute launch" in check_message(trailer)[0]
    attrs = review_gate.review_attribution(launch.body, ATTRIBUTION)
    assert (attrs["harness"], review_gate.provider(attrs)) == (
        slug,
        review_post.provider_of(Harness(harness), model),
    )
    assert ATTRIBUTION.launch(attrs) == sha256_64("example")
    assert "session" not in attrs


HEAD = "a" * 40
OPEN: dict[str, object] = {
    "state": "open",
    "head": {"sha": HEAD},
    "base": {"sha": "b" * 40},
}
MOVED = OPEN | {"head": {"sha": "c" * 40}}
LINE = "example: the review may already be posted, look at the pull request\n"
ADVICE = "; look at the pull request, the review may be there\n"
both_posts = pytest.mark.parametrize("variant", [None, "size-review"])


class GitHub:
    """Answer the requests of a review post, and record their methods."""

    def __init__(self, mocker: MockerFixture) -> None:
        self.methods: list[str] = []
        self.pulls = [OPEN]
        self.failure: Exception | None = None
        mocker.patch.object(httpx2, "request", autospec=True, side_effect=self.request)

    def request(self, method: str, url: str, **_options: object) -> httpx2.Response:
        self.methods.append(method)
        if method == "POST":
            if self.failure is not None:
                raise self.failure
            return httpx2.Response(201, json={"id": 99})
        data: dict[str, object] = {"files": []}
        if "/compare/" not in url:
            data = self.pulls.pop(0)
        return httpx2.Response(200, json=data)


@pytest.fixture
def github(mocker: MockerFixture, stub_gitleaks: object) -> GitHub:
    del stub_gitleaks
    use_cue(mocker)
    return GitHub(mocker)


def review_run(
    tmp_path: Path, variant: str | None = None, event: str = "COMMENT"
) -> tuple[state.Run, state.Prepared]:
    run = make_run(tmp_path, profile="review", commit=HEAD, variant=variant)
    prepared = preparation(run)
    records = Path(prepared.paths.worktree) / ".git" / "tbhbdev-state"
    (records / "sessions").mkdir(parents=True)
    root = sha256_64("session")
    record = {"run": sha256_64(run.files.name), "root": root, "harness": "codex:1.2.3"}
    (records / "sessions" / f"{hx(root)}.json").write_text(json.dumps(record))
    # The host reads the pull request while it renders a body that cites a line.
    priority = "P1" if event == "REQUEST_CHANGES" else "P2"
    finding = (
        f"## Findings\n\n- F1: {priority} correctness The record in `cache.py:1` is "
        "lost. Occurs when: a caller retries a write.\n\n"
    )
    (records / "review-7.md").write_text(
        f"---\npr: 7\ncommit_id: '{HEAD}'\nevent: {event}\n---\n\n## Summary\n\n"
        f"Ok.\n\n{finding}## Verification\n\n- Read the diff.\n"
    )
    verdict = "BLOCK" if event == "REQUEST_CHANGES" else "GO"
    run.files.write("out.final", f"VERDICT: {'SPLIT' if variant else verdict} {HEAD}\n")
    return run, prepared


class Held(runfiles.RunFiles):
    """Run files that let the other side act right before one file is used."""

    def __init__(
        self, files: runfiles.RunFiles, suffix: str, meanwhile: Callable[[], None]
    ) -> None:
        super().__init__(files.root, files.name)
        self.waiting = {suffix: meanwhile}

    @override
    def path(self, suffix: str) -> Path:
        if (meanwhile := self.waiting.pop(suffix, None)) is not None:
            meanwhile()
        return super().path(suffix)


@both_posts
@pytest.mark.parametrize(
    "case",
    [
        ("post", "review.sent", 0, ""),
        ("post", "stop", 0, LINE),
        ("stop", "stop", 1, LINE),
        ("stop", "review.sent", 0, LINE),
    ],
)
def test_a_stop_prevents_the_post_or_reports_it(
    tmp_path: Path,
    github: GitHub,
    capsys: pytest.CaptureFixture[str],
    variant: str | None,
    case: tuple[str, str, int, str],
) -> None:
    held, before, posts, output = case
    run, prepared = review_run(tmp_path, variant)
    files = run.files

    def post() -> None:
        publication.post_review(run, prepared)

    def stop() -> None:
        # The supervisor holds the lock, so this stop waits for it in vain.
        with pytest.raises(Invalid, match="timed out"):
            lifecycle.kill_local(files, 0)

    with runfiles.locked(files.path("run.lock")):
        if held == "post":
            run.files = Held(files, before, stop)
            post()
        else:
            files = Held(files, before, post)
            stop()
    assert github.methods.count("POST") == posts
    assert capsys.readouterr().out == output
    assert files.path("review.sent").exists()
    assert files.path("review").exists() == bool(posts)


def test_a_stop_of_a_finished_run_reports_the_post(
    tmp_path: Path, github: GitHub, capsys: pytest.CaptureFixture[str]
) -> None:
    run, prepared = review_run(tmp_path)
    assert publication.post_review(run, prepared) == 0
    run.files.write("exit_code", "0\n")
    assert lifecycle.kill_local(run.files, 0) == 0
    assert capsys.readouterr().out == f"already finished\n{LINE}"
    assert github.methods.count("POST") == 1


@both_posts
def test_a_lost_answer_is_not_sent_again(
    tmp_path: Path, github: GitHub, variant: str | None
) -> None:
    run, prepared = review_run(tmp_path, variant)
    github.pulls *= 2
    github.failure = httpx2.ReadTimeout("lost")
    for _ in range(2):
        assert publication.post_review(run, prepared) == publication.NO_REVIEW
    assert github.methods.count("POST") == 1
    assert run.files.path("log").read_text() == (
        f"review not posted: the POST request failed: ReadTimeout{ADVICE}"
        f"review not posted: the run already sent one{ADVICE}"
    )


def test_a_signal_during_the_post_does_not_send_it_again(
    tmp_path: Path, github: GitHub
) -> None:
    run, prepared = review_run(tmp_path)
    github.pulls *= 2
    github.failure = state.RunInterruptedError()
    with pytest.raises(state.RunInterruptedError):
        publication.post_review(run, prepared)
    assert publication.post_review(run, prepared) == publication.NO_REVIEW
    assert github.methods.count("POST") == 1


@pytest.mark.parametrize(
    ("event", "later", "refusal"),
    [
        ("APPROVE", MOVED, "the pull request head moved since the run judged it"),
        ("APPROVE", OPEN | {"state": "closed"}, "the pull request isn't open"),
        ("REQUEST_CHANGES", MOVED, None),
    ],
)
def test_only_an_approval_needs_the_pull_request_as_judged(
    tmp_path: Path,
    github: GitHub,
    event: str,
    later: dict[str, object],
    refusal: str | None,
) -> None:
    run, prepared = review_run(tmp_path, event=event)
    github.pulls.append(later)
    result = publication.post_review(run, prepared)
    if refusal is None:
        assert (result, github.methods) == (0, ["GET", "GET", "POST"])
        assert github.pulls == [later]
    else:
        assert (result, github.methods) == (publication.NO_REVIEW, ["GET"] * 3)
        assert not run.files.path("review.sent").exists()
        assert run.files.path("log").read_text() == f"review not posted: {refusal}\n"
