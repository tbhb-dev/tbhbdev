"""Exercise the plan room count on live runs and open pull requests."""

import httpx2

from tbhbdev.build_launch import room as br

REPO = "owner/repo"
NOW = 10_000.0


def _client(open_heads: dict[str, list[str]], calls: list[str]) -> httpx2.Client:
    def handle(request: httpx2.Request) -> httpx2.Response:
        calls.append(f"{request.url.path}?{request.url.query.decode()}")
        repo = request.url.path.removeprefix("/repos/").removesuffix("/pulls")
        return httpx2.Response(
            200, json=[{"head": {"ref": ref}} for ref in open_heads[repo]]
        )

    return httpx2.Client(transport=httpx2.MockTransport(handle))


def test_open_pr_run_and_live_run_both_hold_a_slot() -> None:
    runs = [br.Run(REPO, "live", live=True), br.Run(REPO, "waiting", live=False)]
    assert br.room(2, runs, {REPO: {"waiting"}}, NOW) == 0


def test_merged_pr_frees_its_slot() -> None:
    runs = [br.Run(REPO, "live", live=True), br.Run(REPO, "waiting", live=False)]
    assert br.room(2, runs, {REPO: set()}, NOW) == 1


def test_live_run_with_open_pr_counts_once() -> None:
    runs = [br.Run(REPO, "live", live=True)]
    assert br.room(3, runs, {REPO: {"live"}}, NOW) == 2


def test_room_never_goes_below_zero() -> None:
    runs = [br.Run(REPO, f"b{n}", live=True) for n in range(3)]
    assert br.room(2, runs, {REPO: set()}, NOW) == 0


def test_branch_open_in_another_repository_does_not_count() -> None:
    runs = [br.Run(REPO, "waiting", live=False)]
    assert br.room(1, runs, {REPO: set(), "owner/other": {"waiting"}}, NOW) == 1


def test_ended_run_with_pushed_branch_holds_its_slot_until_the_grace_passes() -> None:
    runs = [br.Run(REPO, "ended", live=False, pushed_at=NOW - 60)]
    assert br.room(1, runs, {REPO: set()}, NOW) == 0
    assert br.room(1, runs, {REPO: set()}, NOW + br.PR_GRACE_SECONDS) == 1


def test_ended_run_that_never_pushed_frees_its_slot() -> None:
    runs = [br.Run(REPO, "ended", live=False)]
    assert br.room(1, runs, {REPO: set()}, NOW) == 1


def test_one_list_call_per_repository_per_pass() -> None:
    calls: list[str] = []
    client = _client({REPO: ["a", "b"], "owner/other": ["c"]}, calls)
    runs = [
        br.Run(REPO, "a", live=False),
        br.Run(REPO, "b", live=True),
        br.Run("owner/other", "c", live=False),
        br.Run(REPO, "d", live=False),
    ]
    found = br.open_branches(client, runs)
    assert found == {REPO: {"a", "b"}, "owner/other": {"c"}}
    assert sorted(calls) == [
        "/repos/owner/other/pulls?state=open&per_page=100",
        "/repos/owner/repo/pulls?state=open&per_page=100",
    ]
