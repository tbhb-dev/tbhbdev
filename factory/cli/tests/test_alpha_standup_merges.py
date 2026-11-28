"""Exercise the standup merge measurement over log lines and closed PR times."""

from datetime import UTC, datetime

from tbhbdev.alpha import standup_merges as merges

LOG = (
    "@0123456789abcdef\t2026-11-28T10:00:00Z\tfeat: add a thing (#123)\n"
    "\n"
    " 3 files changed, 10 insertions(+), 4 deletions(-)\n"
    "@fedcba9876543210\t2026-11-28T09:00:00Z\tchore: tidy\n"
    "\n"
    " 1 file changed, 2 insertions(+), 1 deletion(-)\n"
)


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, 28, hour, minute, tzinfo=UTC)


def row(
    repo: str = "tbhbdev", when: datetime | None = None, pr: int | None = 5
) -> merges.Merge:
    return merges.Merge(repo, "abcd1234", when or at(10), "s", 0, 0, pr)


def test_parse_log_reads_sha_size_and_pr() -> None:
    first, second = merges.parse_log("tbhbdev", LOG)

    assert first == merges.Merge(
        "tbhbdev", "01234567", at(10), "feat: add a thing (#123)", 10, 4, 123
    )
    assert second == merges.Merge(
        "tbhbdev", "fedcba98", at(9), "chore: tidy", 2, 1, None
    )


def test_parse_log_with_only_insertions_gives_zero_deletions() -> None:
    text = (
        "@abcdef0123\t2026-11-28T10:00:00Z\tfix: x (#7)\n"
        "\n 1 file changed, 5 insertions(+)\n"
    )

    (only,) = merges.parse_log("tbhbdev", text)

    assert (only.add, only.del_) == (5, 0)


def test_merged_time_inside_window_keeps_row_with_that_time() -> None:
    rows = [row(when=at(8))]
    closed = {5: {"merged_at": "2026-11-28T10:30:00Z"}}

    assert merges.merges_in_window(rows, at(10), at(11), closed) == [
        row(when=at(10, 30))
    ]


def test_merged_time_outside_window_drops_row_with_commit_inside() -> None:
    rows = [row(when=at(10, 30))]
    closed = {5: {"merged_at": "2026-11-28T12:00:00Z"}}

    assert merges.merges_in_window(rows, at(10), at(11), closed) == []


def test_other_repo_keeps_commit_time() -> None:
    rows = [row(repo="other", when=at(8))]
    closed = {5: {"merged_at": "2026-11-28T10:30:00Z"}}

    assert merges.merges_in_window(rows, at(10), at(11), closed) == []


def test_window_includes_start_and_excludes_end() -> None:
    rows = [row(when=at(10), pr=None), row(when=at(11), pr=None)]

    assert merges.merges_in_window(rows, at(10), at(11), {}) == [rows[0]]


REAL_LOG = (
    "@4d4e3818effd31a921c7fcdd04e044b44bfc5330\t2026-11-28T17:11:38Z\t"
    "feat(ops): install the third harness binary with a pinned role (#287)\n"
    "\n"
    " 13 files changed, 386 insertions(+)\n"
    "@c0fdbe0485d500dd2e7feff43456e1dcd5a94fd2\t2026-11-28T17:10:53Z\t"
    "test(rules): run review-policy tests with the imported tool (#277)\n"
    "\n"
    " 4 files changed, 53 insertions(+), 16 deletions(-)\n"
    "@771d39e522cfd7e08b66e1d1f96e7fa9115f5a09\t2026-11-28T17:05:26Z\t"
    "fix(rules): port the ci-conclusion action seed workflows call (#284)\n"
    "\n"
    " 2 files changed, 42 insertions(+)\n"
    "@dd393d533c6d70035bfe90b51715f2b1182fc0a6\t2026-11-28T17:05:14Z\t"
    "feat(cache): import the Bazel R2 cache into the factory (#281)\n"
    "\n"
    " 34 files changed, 3214 insertions(+), 3 deletions(-)\n"
    "@5e9655132f1e7fd6c3733d355b912b7339ff276e\t2026-11-28T17:05:04Z\t"
    "feat(event-gateway): reply to echo frames after hello (#280)\n"
    "\n"
    " 2 files changed, 22 insertions(+)\n"
    "@78b970047bd6c7f14278a233b4171aca0c240303\t2026-11-28T17:04:53Z\t"
    "feat(administrator): approve two companion ruleset changes (#268)\n"
    "\n"
    " 3 files changed, 67 insertions(+)\n"
    "@caa8a129b779f2cea9ff5bcbd2551c00802cc92a\t2026-11-28T17:02:58Z\t"
    "feat(rules): report the tier 0 decision on completed CI runs (#272)\n"
    "\n"
    " 5 files changed, 192 insertions(+)\n"
    "@ef4ab3738c8a602c5991fafb1a505f29be4ab651\t2026-11-28T17:01:58Z\t"
    "fix(rules): select shell scripts by shebang for shell checks (#278)\n"
    "\n"
    " 2 files changed, 19 insertions(+), 43 deletions(-)\n"
)

REAL_CLOSED = {
    287: {"merged_at": "2026-11-28T17:30:56Z"},
    277: {"merged_at": "2026-11-28T17:30:56Z"},
    284: {"merged_at": "2026-11-28T17:26:51Z"},
    281: {"merged_at": "2026-11-28T17:26:29Z"},
    280: {"merged_at": "2026-11-28T17:23:46Z"},
    268: {"merged_at": "2026-11-28T17:17:10Z"},
    272: {"merged_at": "2026-11-28T17:17:10Z"},
    278: {"merged_at": "2026-11-28T17:15:21Z"},
}


def test_real_window_matches_standup_numbers() -> None:
    rows = merges.parse_log("tbhbdev", REAL_LOG)

    kept = merges.merges_in_window(rows, at(17, 16), at(17, 27), REAL_CLOSED)

    assert [
        (r.sha, r.when.strftime("%H:%M:%S"), r.add, r.del_, r.pr) for r in kept
    ] == [
        ("771d39e5", "17:26:51", 42, 0, 284),
        ("dd393d53", "17:26:29", 3214, 3, 281),
        ("5e965513", "17:23:46", 22, 0, 280),
        ("78b97004", "17:17:10", 67, 0, 268),
        ("caa8a129", "17:17:10", 192, 0, 272),
    ]
