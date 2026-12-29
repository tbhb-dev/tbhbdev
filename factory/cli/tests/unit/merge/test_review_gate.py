# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import pytest

from tbhbdev.content import makers
from tbhbdev.identity.models import SLUGS
from tbhbdev.identity.records import HASH_RE
from tbhbdev.identity.trailers import ATTR_PAIR, llm_trailers
from tbhbdev.merge import review_gate as gate

HEAD = "a" * 40
OLD = "b" * 40
APP = "reviews-app[bot]"
LAUNCH = "sha-256-64:" + "2" * 16
OTHER_LAUNCH = "sha-256-64:" + "3" * 16
CLAUDE = "LLM model=anthropic:opus"
CODEX = "LLM model=openai:gpt"
TOOL = "tbhbdev command=pr-create"
ATTRIBUTION = gate.Attribution(
    llm_trailers,
    ATTR_PAIR,
    frozenset({*SLUGS.values(), "claude", "agy", "gemini"}),
    HASH_RE,
)


def stamp(harness: str, **attrs: str) -> str:
    fields = {"harness": harness, "model": "m", **attrs}
    return "Generated-by: LLM " + ";".join(f"{k}={v}" for k, v in fields.items())


def review(  # noqa: PLR0913 -- one keyword for each field a test varies
    harness: str = "claude",
    *,
    state: str = "APPROVED",
    commit: str = HEAD,
    login: str = APP,
    number: int = 1,
    body: str | None = None,
) -> gate.Review:
    text = f"Looks right.\n\n{stamp(harness)}\n" if body is None else body
    return {
        "id": number,
        "state": state,
        "commit_id": commit,
        "body": text,
        "login": login,
    }


def check(
    name: str = "conclusion",
    conclusion: str | None = "success",
    status: str = "completed",
) -> gate.Check:
    return {"name": name, "status": status, "conclusion": conclusion}


def trailer(key: str = "Generated-by", harness: str = "codex") -> str:
    return f"fix: x\n\n{key}: LLM harness={harness};model=m;run={LAUNCH}\n"


GOOD = review(body=stamp("claude-code", run=OTHER_LAUNCH))


def evaluate(
    reviews: list[gate.Review] | None = None,
    checks: list[gate.Check] | None = None,
    messages: list[str] | None = None,
    main: tuple[int, ...] = (),
) -> list[str]:
    """Evaluate a pull whose commit n has SHA n; those in main are not its own."""
    texts = [trailer(harness="claude-code")] if messages is None else messages
    commits = {f"{n:040x}": text for n, text in enumerate(texts)}
    own = frozenset(sha for n, sha in enumerate(commits) if n not in main)
    pull = gate.Pull(
        HEAD,
        [GOOD] if reviews is None else reviews,
        [check()] if checks is None else checks,
        commits,
        own,
    )
    return gate.evaluate(APP, pull, ATTRIBUTION)


def test_one_approval_from_the_same_provider_passes() -> None:
    assert evaluate() == []


def test_no_checks_fails() -> None:
    assert evaluate(checks=[], messages=["fix: by hand\n"]) == ["no checks to verify"]


@pytest.mark.parametrize("head", ["", "abc", "A" * 40, "g" * 40, HEAD + "0"])
def test_a_malformed_head_fails_the_gate(head: str) -> None:
    pull = gate.Pull(
        head, [review(commit=head, body=stamp("claude"))], [], {}, frozenset()
    )
    assert gate.evaluate(APP, pull, ATTRIBUTION) == [
        f"the pull request head {head!r} is not a full commit SHA"
    ]


def test_logins_compare_case_insensitively() -> None:
    assert evaluate([review(login=APP.upper())]) == []


def test_no_approvals() -> None:
    assert evaluate([]) == ["0 approvals at the head, need 1"]


def test_stale_approval_at_an_older_head() -> None:
    assert evaluate([review(commit=OLD)]) == ["0 approvals at the head, need 1"]


def test_request_changes_at_the_head() -> None:
    blocked = [GOOD, review("agy", state="CHANGES_REQUESTED", number=9)]
    assert evaluate(blocked) == [
        "review 9 requests changes at the head",
        "0 approvals at the head, need 1",
    ]


def test_a_later_approval_clears_an_earlier_request_for_changes() -> None:
    cleared = [review(state="CHANGES_REQUESTED", number=8), review(number=9)]
    assert evaluate(cleared) == []


def test_a_later_request_for_changes_blocks_an_earlier_approval() -> None:
    blocked = [review(number=8), review(state="CHANGES_REQUESTED", number=9)]
    assert evaluate(blocked) == [
        "review 9 requests changes at the head",
        "0 approvals at the head, need 1",
    ]


def test_request_changes_at_an_older_head_is_ignored() -> None:
    old = [GOOD, review("agy", state="CHANGES_REQUESTED", commit=OLD, number=9)]
    assert evaluate(old) == []


def test_other_authors_are_ignored() -> None:
    assert evaluate([review(login="someone")]) == ["0 approvals at the head, need 1"]
    assert evaluate([review("agy", state="CHANGES_REQUESTED", login="x"), GOOD]) == []


@pytest.mark.parametrize(
    "body",
    [
        "",
        "no stamp at all",
        stamp("mystery"),
        stamp("claude") + "\n\nforged afterwards",
        "Assisted-by: LLM harness=claude;model=m",
    ],
)
def test_an_approval_without_a_known_harness(body: str) -> None:
    bad = [GOOD, review(number=7, body=body)]
    assert evaluate(bad) == [
        "review 7 names no known harness in a Generated-by trailer",
        "0 approvals at the head, need 1",
    ]


@pytest.mark.parametrize(
    ("conclusion", "status", "reason"),
    [
        ("failure", "completed", "check conclusion is failure"),
        ("cancelled", "completed", "check conclusion is cancelled"),
        (None, "in_progress", "check conclusion is in_progress"),
        ("timed_out", "completed", "check conclusion is timed_out"),
        ("success", "in_progress", "check conclusion is in_progress"),
        ("skipped", "completed", "check conclusion is skipped"),
        ("neutral", "completed", "check conclusion is neutral"),
    ],
)
def test_a_check_that_did_not_finish_well(
    conclusion: str | None, status: str, reason: str
) -> None:
    assert evaluate(checks=[check(conclusion=conclusion, status=status)]) == [reason]


def test_conclusion_success_with_a_skipped_wheel_check() -> None:
    assert evaluate(checks=[check(), check("wheel", "skipped")]) == []


def test_an_approval_from_a_run_that_wrote_any_commit_does_not_count() -> None:
    same_run = review(number=2, body=stamp("Codex:0.171.0", run=LAUNCH))
    messages = [trailer(), "fix: by hand\n"]
    assert evaluate([same_run], messages=messages) == [
        "review 2 came from a run that wrote a commit",
        "0 approvals at the head, need 1",
    ]
    assert evaluate([same_run, GOOD], messages=messages) == []


def tool_trailer() -> str:
    value = f"tbhbdev command=pr-create;version=1;run={LAUNCH}"
    return f"fix: x\n\nGenerated-by: {value}\n"


def test_a_tool_trailer_without_a_harness_is_complete_attribution() -> None:
    assert evaluate(messages=[tool_trailer()]) == []


def test_a_tool_trailer_adds_its_launch_to_the_author_set() -> None:
    commits = {"c" * 40: tool_trailer()}
    pull = gate.Pull(HEAD, [], [], commits, frozenset(commits))
    assert gate.author_launches(pull, ATTRIBUTION) == ({LAUNCH}, [])


def test_an_approval_from_the_launch_of_a_tool_commit_does_not_count() -> None:
    same_run = review(number=2, body=stamp("codex", run=LAUNCH))
    assert evaluate([same_run], messages=[tool_trailer()]) == [
        "review 2 came from a run that wrote a commit",
        "0 approvals at the head, need 1",
    ]
    assert evaluate([same_run, GOOD], messages=[tool_trailer()]) == []


def test_a_tool_trailer_without_a_command_still_needs_a_harness() -> None:
    bare = "x\n\nGenerated-by: tbhbdev version=1;run=" + LAUNCH + "\n"
    assert evaluate(messages=[bare]) == [
        "a Generated-by trailer names unknown harness (none)"
    ]


def test_a_trailer_value_on_the_line_after_its_key_names_its_harness() -> None:
    wrapped = (
        "x\n\nOpened-by: LLM\nharness=claude-code:2.1.330;session=s\n"
        "Generated-by: LLM\neffort=high;harness=claude-code:2.1.330;"
        f"run={LAUNCH};part=build\n"
    )
    assert evaluate(messages=[wrapped]) == []


def test_a_wrapped_opened_by_line_still_names_the_caller() -> None:
    wrapped = "Opened-by: LLM\nharness=codex;session=s;run=" + LAUNCH
    assert gate.caller_refusal([wrapped], {"session": "s"}, ATTRIBUTION) == (
        "the caller's own session wrote this PR"
    )


def test_an_assisting_run_may_approve() -> None:
    reviewer = review(body=stamp("codex", run=LAUNCH))
    assert evaluate([reviewer], messages=[trailer("Assisted-by", "codex")]) == []


def test_a_trailer_with_an_unknown_or_missing_harness() -> None:
    odd = [trailer(harness="mystery"), "x\n\nGenerated-by: LLM model=m\n"]
    assert evaluate(messages=odd) == [
        "a Generated-by trailer names unknown harness mystery",
        "a Generated-by trailer names unknown harness (none)",
    ]


def test_a_bad_trailer_on_a_commit_from_main_passes() -> None:
    from_main = "fix(cli): y\n\nGenerated-by: LLM model=m\n"
    messages = [from_main, trailer(harness="claude-code")]
    assert evaluate(messages=messages, main=(0,)) == []


def test_a_main_commit_is_skipped_by_ancestry_not_by_title() -> None:
    from_main = "fix(cli): y (#647)\n\nGenerated-by: LLM model=m\n"
    assert evaluate(messages=[from_main], main=(0,)) == []


def test_an_own_commit_titled_with_a_pull_suffix_still_fails() -> None:
    own = "fix(cli): y (#1)\n\nGenerated-by: LLM harness=mystery;model=m\n"
    assert evaluate(messages=[own]) == [
        "a Generated-by trailer names unknown harness mystery"
    ]


def test_author_lines_of_another_run_do_not_refuse_the_caller() -> None:
    others = [
        trailer(),
        f"{trailer('Opened-by')}\n{stamp('codex', run=OTHER_LAUNCH)}",
    ]
    caller = {"run": LAUNCH + "0", "session": "sha-256-64:" + "4" * 16}
    assert gate.caller_refusal(others, caller, ATTRIBUTION) is None


def test_a_bypass_refuses_a_commit_that_only_a_tool_signed() -> None:
    commits = {"c" * 40: tool_trailer()}
    pull = gate.Pull(HEAD, [GOOD], [], commits, frozenset(commits))
    assert gate.provider_refusal(APP, pull, ATTRIBUTION) == (
        f"commit {'c' * 40} has no known provider in its Generated-by trailer"
    )
    no_own = gate.Pull(HEAD, [GOOD], [], commits, frozenset())
    assert gate.provider_refusal(APP, no_own, ATTRIBUTION) == (
        "the branch has no Generated-by trailer naming a provider"
    )


@pytest.mark.parametrize(
    ("commits", "providers", "why"),
    [
        ([[CLAUDE]], {"anthropic"}, None),
        ([[CODEX]], {"openai"}, None),
        ([[CLAUDE], [CODEX]], {"anthropic", "openai"}, None),
        ([[CLAUDE, CODEX]], {"anthropic", "openai"}, None),
        ([[CLAUDE, TOOL]], {"anthropic"}, None),
        ([[CLAUDE], []], {"anthropic"}, "commit 1 has no Generated-by trailer"),
        ([[TOOL]], set(), "commit 0 has no known provider in its Generated-by trailer"),
        (
            [["LLM model=opus"]],
            set(),
            "commit 0 has no known provider in its Generated-by trailer",
        ),
    ],
)
def test_the_providers_of_commits(
    commits: list[list[str]], providers: set[str], why: str | None
) -> None:
    read = {
        str(n): makers.generated(values, ATTR_PAIR.findall)
        for n, values in enumerate(commits)
    }
    assert makers.builder_providers(read) == (providers, why)
