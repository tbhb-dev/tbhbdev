# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for pull request ready."""

import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev import command
from tbhbdev.identity.storage import user_store
from tbhbdev.merge import write
from tbhbdev.pr_ready import command as pr_ready
from tbhbdev.pull_request import github as pr_github
from tbhbdev.testing.fixtures import pr_test_support
from tbhbdev.testing.fixtures.fake_tool import PR_ORIGIN as ORIGIN
from tbhbdev.testing.fixtures.pr_test_support import (
    World,
    auto_merge_argvs,
    gh_argvs,
    ready_cases,
)

if TYPE_CHECKING:
    from pathlib import Path

host_names = pr_test_support.host_names
world = pr_test_support.world

READY_VIEW = "pr view 45 --repo github.com/tbhb-dev/example --json author --jq"
READY_ME = pr_test_support.READY_ME
READY_REPO = "github.com/tbhb-dev/example"


def run_main(*argv: str) -> int:
    """Run `tbhbdev pr ARGS` through the command table, which routes `ready`."""
    return command.COMMANDS["pr"](list(argv), "tbhbdev pr")


def test_ready_marks_the_pull_request_ready(world: World) -> None:
    world.fake("gh", cases=ready_cases())
    assert run_main("ready", "45") == 0
    assert gh_argvs(world) == [
        [
            *["pr", "view", "45", "--repo", READY_REPO],
            "--json",
            "author",
            "--jq",
            ".author.login",
        ],
        [*pr_github.ACCOUNT_LOGIN_ARGS],
        ["pr", "ready", "45", "--repo", READY_REPO],
    ]
    assert [c["stdin"] for c in world.calls("gh")] == ["", "", ""]


def test_ready_uses_origin_push_url_for_a_mirror(world: World, tmp_path: Path) -> None:
    pr_test_support.remote_default(world, tmp_path, "main")
    world.git("config", "remote.origin.pushurl", ORIGIN)
    world.fake("gh", cases=ready_cases())

    assert run_main("ready", "45") == 0
    assert gh_argvs(world) == [
        [*READY_VIEW.split(), ".author.login"],
        [*pr_github.ACCOUNT_LOGIN_ARGS],
        ["pr", "ready", "45", "--repo", READY_REPO],
    ]


def test_ready_accepts_a_pull_request_the_driver_opened(world: World) -> None:
    world.fake("gh", cases=ready_cases(author="app/tbhb-dev-agent-pull-requests"))
    assert run_main("ready", "45") == 0
    assert gh_argvs(world)[-1] == ["pr", "ready", "45", "--repo", READY_REPO]


def test_ready_reads_the_account_through_viewer_when_user_is_forbidden(
    world: World,
) -> None:
    """An App's installation token gets 403 on `/user` but can read `viewer`."""
    cases = ready_cases(author="agent[bot]", me="agent[bot]")
    cases["api --hostname github.com user"] = {
        "rc": 1,
        "stdout": "",
        "stderr": "Resource not accessible by integration (HTTP 403)",
    }
    world.fake("gh", cases=cases)
    assert run_main("ready", "45") == 0
    argvs = gh_argvs(world)
    assert [*pr_github.ACCOUNT_LOGIN_ARGS] in argvs
    assert not any("user" in a for a in argvs)
    assert argvs[-1] == ["pr", "ready", "45", "--repo", READY_REPO]


def test_ready_refuses_an_app_author_that_is_not_the_viewer_byte_for_byte(
    world: World,
) -> None:
    """`app/NAME` and `NAME[bot]` don't match, so only the driver App passes."""
    world.fake("gh", cases=ready_cases(author="app/other-bot", me="other-bot[bot]"))
    with pytest.raises(SystemExit, match=r"isn't this agent's account$"):
        run_main("ready", "45")
    assert not any(a[:2] == ["pr", "ready"] for a in gh_argvs(world))


def test_ready_refuses_when_viewer_fails_even_if_user_would_answer(
    world: World,
) -> None:
    cases = ready_cases()
    cases[READY_ME] = {"rc": 1, "stdout": "agent\n", "stderr": "viewer denied"}
    cases["api --hostname github.com user"] = {
        "rc": 0,
        "stdout": "agent\n",
        "stderr": "",
    }
    world.fake("gh", cases=cases)
    message = r"isn't this agent's account: viewer denied$"
    with pytest.raises(SystemExit, match=message):
        run_main("ready", "45")
    assert not any(a[:2] == ["pr", "ready"] for a in gh_argvs(world))


@pytest.mark.parametrize(
    ("author", "me"),
    [
        ("human", "agent"),
        ("app/some-bot", "agent"),
        ("app/", "agent"),
        ("null", "agent"),
        ("Agent", "agent"),
        (" agent", "agent"),
        ("agent ", "agent"),
        ("", ""),
        (" ", " "),
        ("agent\r", "agent"),
        ("agent", "agent\r"),
    ],
)
def test_ready_refuses_a_login_that_is_not_the_agents(
    world: World, author: str, me: str
) -> None:
    cases = ready_cases(author=author, me=me)
    world.fake("gh", cases=cases)
    with pytest.raises(SystemExit, match=r"isn't this agent's account$"):
        run_main("ready", "45")
    assert not any(a[:2] == ["pr", "ready"] for a in gh_argvs(world))


@pytest.mark.parametrize("failing", [READY_VIEW, READY_ME])
def test_ready_refuses_when_a_login_is_unreadable(world: World, failing: str) -> None:
    cases = ready_cases()
    cases[failing] = {"rc": 1, "stdout": "agent\n", "stderr": "bad\n token"}
    world.fake("gh", cases=cases)
    with pytest.raises(SystemExit, match=r"isn't this agent's account: bad token$"):
        run_main("ready", "45")
    assert not any(a[:2] == ["pr", "ready"] for a in gh_argvs(world))


@pytest.mark.parametrize(
    ("stderr", "shown"),
    [
        ("see https://example.test/x?token=abc now", "see <redacted> now"),
        (
            "bad " + "gh" + "p_" + "0123456789abcdefABCDEF" + " token",
            "bad <redacted> token",
        ),
        ("a" * 19, "a" * 19),
        ("z" * 20, "<redacted>"),
        ("w " * 150, "w " * 100),
    ],
)
def test_ready_refusal_redacts_and_bounds_gh_stderr(
    world: World, stderr: str, shown: str
) -> None:
    cases = ready_cases()
    cases[READY_VIEW] = {"rc": 1, "stdout": "agent\n", "stderr": stderr}
    world.fake("gh", cases=cases)
    with pytest.raises(SystemExit) as info:
        run_main("ready", "45")
    message = str(info.value)
    assert message.endswith(f"account: {shown}")


def test_ready_acts_on_origin_even_when_gh_defaults_elsewhere(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The author read and the ready call name origin, not GH_REPO or GH_HOST."""
    monkeypatch.setenv("GH_REPO", "other.example/someone/else")
    monkeypatch.setenv("GH_HOST", "other.example")
    world.fake("gh", cases=ready_cases())
    assert run_main("ready", "45") == 0
    pinned = [a for a in gh_argvs(world) if a[:2] in (["pr", "view"], ["pr", "ready"])]
    assert len(pinned) == 2
    assert all(a[a.index("--repo") + 1] == READY_REPO for a in pinned)


def test_ready_marks_each_pull_request_in_order(world: World) -> None:
    cases = ready_cases()
    cases[READY_VIEW.replace("view 45", "view 46")] = cases[READY_VIEW]
    world.fake("gh", cases=cases)
    assert run_main("ready", "45", "46") == 0
    marked = [a[2] for a in gh_argvs(world) if a[:2] == ["pr", "ready"]]
    assert marked == ["45", "46"]


def test_ready_stops_at_the_first_failure(world: World) -> None:
    cases = ready_cases()
    cases["pr ready"] = {"rc": 3, "stdout": "", "stderr": ""}
    world.fake("gh", cases=cases)
    assert run_main("ready", "45", "46") == 3
    assert [a[2] for a in gh_argvs(world) if a[:2] == ["pr", "ready"]] == ["45"]
    assert not any(a[:3] == ["pr", "view", "46"] for a in gh_argvs(world))


def test_ready_passes_gh_output_and_exit_code_through(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    cases = ready_cases()
    cases["pr ready"] = {"rc": 3, "stdout": "out\n", "stderr": "err\n"}
    world.fake("gh", cases=cases)
    assert run_main("ready", "45") == 3
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("out\n", "err\n")


def test_ready_requires_a_pr_number() -> None:
    with pytest.raises(SystemExit) as info:
        run_main("ready")
    assert info.value.code == 2


def test_ready_rejects_a_pr_that_is_not_a_number() -> None:
    with pytest.raises(SystemExit) as info:
        run_main("ready", "abc")
    assert info.value.code == 2


def test_ready_turns_auto_merge_on_for_each_pull_request(world: World) -> None:
    cases = ready_cases()
    cases[READY_VIEW.replace("45", "46")] = cases[READY_VIEW]
    world.fake("gh", cases=cases)
    assert run_main("ready", "45", "46") == 0
    assert [c["argv"] for c in world.calls("gh.auto")] == [
        *auto_merge_argvs("45", "tbhb-dev/example"),
        *auto_merge_argvs("46", "tbhb-dev/example"),
    ]


HEAD = "a" * 40
MERGE_VIEW = (
    "pr view 45 --repo github.com/tbhb-dev/example"
    " --json headRefOid,baseRefName,mergeStateStatus,title"
)
QUEUE_STATE = "api graphql --hostname github.com -f query=query("
RULES = (
    "api --hostname github.com --paginate --slurp"
    " repos/tbhb-dev/example/rules/branches/main"
)
QUEUE_RULE = {"type": "merge_queue", "parameters": {"merge_method": "MERGE"}}
MERGE_CALL = [
    *("pr", "merge", "45", "--merge", "--subject", "fix: a thing"),
    *("--body-file", "-", "--match-head-commit", HEAD),
    *("--repo", READY_REPO),
]
REFUSAL = "Pull request is in clean status"


def answer(stdout: object = "", rc: int = 0, stderr: str = "") -> dict[str, object]:
    text = stdout if isinstance(stdout, str) else json.dumps(stdout)
    return {"rc": rc, "stdout": text, "stderr": stderr}


def queue_answer(*, queued: bool = False, armed: bool = False) -> dict[str, object]:
    request = {
        "state": "OPEN",
        "isInMergeQueue": queued,
        "autoMergeRequest": {"enabledAt": "now"} if armed else None,
        "mergeCommit": None,
        "timelineItems": {"nodes": list[object]()},
    }
    return answer({"data": {"repository": {"pullRequest": request}}})


def view_answer(status: str) -> dict[str, object]:
    return answer(
        {
            "headRefOid": HEAD,
            "baseRefName": "main",
            "mergeStateStatus": status,
            "title": "fix: a thing",
        }
    )


def refused_cases(
    status: str = "CLEAN", rules: tuple[object, ...] = (QUEUE_RULE,)
) -> dict[str, object]:
    """GitHub refuses auto-merge; the queue takes the pull request."""
    return {
        **ready_cases(),
        "auto-merge": answer(rc=1, stderr=REFUSAL),
        QUEUE_STATE: [queue_answer(), queue_answer(queued=True)],
        MERGE_VIEW: view_answer(status),
        RULES: answer([list(rules)]),
        "pr merge": answer(),
    }


def merge_calls(world: World) -> list[list[str]]:
    return [a for a in gh_argvs(world) if a[:2] == ["pr", "merge"]]


def test_ready_leaves_pending_checks_to_auto_merge(world: World) -> None:
    world.fake("gh", cases=ready_cases())
    assert run_main("ready", "45") == 0
    assert len(world.calls("gh.auto")) == 2
    assert merge_calls(world) == []


@pytest.mark.parametrize("status", ["CLEAN", "HAS_HOOKS"])
def test_ready_queues_an_approved_pull_request_at_the_head_it_read(
    world: World, capsys: pytest.CaptureFixture[str], status: str
) -> None:
    """tbhb-dev/tbhbdev#4440: GitHub refuses auto-merge once it could merge."""
    world.fake("gh", cases=refused_cases(status))
    assert run_main("ready", "45") == 0
    assert merge_calls(world) == [MERGE_CALL]
    assert capsys.readouterr() == ("PR #45 queued\n", "")
    after_ready = gh_argvs(world)[3:]
    assert all(
        READY_REPO in a or a[a.index("--hostname") + 1] == "github.com"
        for a in after_ready
    )
    row = json.loads((user_store() / write.LEDGER).read_text())
    assert (row["verb"], row["repo"], row["pr"]) == ("ready", "tbhb-dev/example", 45)


@pytest.mark.parametrize("status", ["CLEAN", "BLOCKED"])
def test_ready_only_warns_without_a_merge_queue(
    world: World, capsys: pytest.CaptureFixture[str], status: str
) -> None:
    world.fake("gh", cases=refused_cases(status, rules=()))
    assert run_main("ready", "45") == 0
    assert merge_calls(world) == []
    warning = f"warning: auto-merge is off for PR 45: {REFUSAL}\n"
    assert capsys.readouterr() == ("", warning)


@pytest.mark.parametrize(
    ("state", "line"),
    [
        (queue_answer(armed=True), "PR #45: auto-merge armed, waiting on checks\n"),
        (queue_answer(queued=True), "PR #45 queued\n"),
    ],
)
def test_ready_again_succeeds_when_armed_or_queued(
    world: World,
    capsys: pytest.CaptureFixture[str],
    state: dict[str, object],
    line: str,
) -> None:
    world.fake("gh", cases={**refused_cases(), QUEUE_STATE: state})
    assert run_main("ready", "45") == 0
    assert merge_calls(world) == []
    assert capsys.readouterr() == (line, "")


def test_ready_reports_a_refused_queue_write_and_goes_on(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    cases = refused_cases()
    cases["pr merge"] = answer(rc=1, stderr="queue\n is locked")
    cases[READY_VIEW.replace("view 45", "view 46")] = cases[READY_VIEW]
    cases[MERGE_VIEW.replace("view 45", "view 46")] = cases[MERGE_VIEW]
    world.fake("gh", cases=cases)
    assert run_main("ready", "45", "46") == 1
    assert [a[2] for a in merge_calls(world)] == ["45", "46"]
    assert (
        "error: PR 45 is not confirmed for auto-merge or the merge queue: "
        f"queue is locked; GitHub refused auto-merge: {REFUSAL}\n"
    ) in capsys.readouterr().err


@pytest.mark.parametrize(
    ("changes", "why"),
    [
        ({MERGE_VIEW: view_answer("BLOCKED")}, "mergeStateStatus=BLOCKED"),
        (
            {MERGE_VIEW: answer(rc=1, stderr="no view")},
            "cannot read the pull request: no view",
        ),
        (
            {RULES: answer(rc=1, stderr="no rules")},
            "gh branch rules lookup failed: no rules",
        ),
        ({"auto-merge": answer(rc=4)}, "refused auto-merge: gh exited 4"),
    ],
)
def test_ready_fails_when_it_can_neither_arm_nor_queue(
    world: World,
    capsys: pytest.CaptureFixture[str],
    changes: dict[str, object],
    why: str,
) -> None:
    cases = {**refused_cases("BLOCKED"), **changes}
    world.fake("gh", cases=cases)
    assert run_main("ready", "45") == 1
    assert merge_calls(world) == []
    assert why in capsys.readouterr().err


@pytest.mark.parametrize(
    ("statuses", "code", "waits"),
    [(["UNKNOWN", "CLEAN"], 0, [1]), (["UNKNOWN"], 1, [1, 1, 1])],
)
def test_ready_waits_a_bounded_time_for_the_merge_state(
    world: World, statuses: list[str], code: int, waits: list[float]
) -> None:
    slept: list[float] = []
    cases = refused_cases()
    cases[MERGE_VIEW] = [view_answer(status) for status in statuses]
    world.fake("gh", cases=cases)
    argv = ["ready", "45"]
    result = pr_ready.main(argv, sleep=slept.append, monotonic=lambda: sum(slept))
    assert result == code
    assert slept == waits
    assert len(merge_calls(world)) == 1 - code
