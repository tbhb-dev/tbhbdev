"""Usage is parsed from run text, and an absent figure is never a zero."""

# gazelle:include_pytest_conftest false

import json

import pytest

from tbhbdev.agent.model import Harness
from tbhbdev.agent.run_host import run_usage

NOT_REPORTED = "not reported"
NOTHING = dict.fromkeys(
    ("input_tokens", "output_tokens", "total_tokens", "cost_usd", "source"),
    NOT_REPORTED,
)
# The end of a real codex run log: the harness's last lines, then the launcher's.
CODEX_TAIL = (
    "The SHA-256 pin matches. `bazelisk run //:bazel_env` passed.\n"
    "tokens used\n"
    "54,534\n"
    "bazel shutdown: '/cache/_bazel_agent/19ccccc72632a8222a62005c6113d693' (rc=0)\n"
)
CLAUDE_RESULT = {
    "type": "result",
    "subtype": "success",
    "total_cost_usd": 0.0421,
    "usage": {
        "input_tokens": 120,
        "cache_read_input_tokens": 9000,
        "output_tokens": 45,
    },
}


def test_codex_total_is_read_and_the_rest_is_not_reported() -> None:
    assert run_usage.parse(Harness.CODEX, CODEX_TAIL, "") == NOTHING | {
        "total_tokens": 54534,
        "source": "codex log",
    }


@pytest.mark.parametrize(
    "tail", ["", "no count here\n", 'quoted "3 tokens used",\n', "tokens used\nmany\n"]
)
def test_codex_without_a_count_reports_nothing(tail: str) -> None:
    assert run_usage.parse(Harness.CODEX, tail, "") == NOTHING


def test_claude_result_gives_input_output_and_cost() -> None:
    assert run_usage.parse(Harness.CLAUDE, "", json.dumps(CLAUDE_RESULT)) == {
        "input_tokens": 120,
        "output_tokens": 45,
        "total_tokens": 9165,
        "cost_usd": 0.0421,
        "source": "claude result",
    }


def test_claude_total_counts_the_cache_tokens() -> None:
    usage = {
        "input_tokens": 120,
        "cache_read_input_tokens": 9000,
        "cache_creation_input_tokens": 300,
        "output_tokens": 45,
    }
    text = json.dumps({"type": "result", "usage": usage})
    parsed = run_usage.parse(Harness.CLAUDE, "", text)
    assert (parsed["input_tokens"], parsed["total_tokens"]) == (120, 9465)


def test_claude_total_skips_a_cache_count_that_is_not_a_number() -> None:
    usage = CLAUDE_RESULT["usage"] | {"cache_creation_input_tokens": -5}
    text = json.dumps({"usage": usage})
    assert run_usage.parse(Harness.CLAUDE, "", text)["total_tokens"] == 9165


def test_claude_result_without_cache_tokens_keeps_input_plus_output() -> None:
    usage = {"input_tokens": 120, "output_tokens": 45}
    text = json.dumps({"usage": usage})
    assert run_usage.parse(Harness.CLAUDE, "", text)["total_tokens"] == 165


def test_agy_reports_nothing_even_for_a_result_object() -> None:
    text = json.dumps(CLAUDE_RESULT)
    assert run_usage.parse(Harness.AGY, "", text) == NOTHING


@pytest.mark.parametrize("harness", list(Harness))
@pytest.mark.parametrize(
    "text",
    [
        "",
        "plain answer\n\nVERDICT: GO\n",
        "{not json",
        "[]",
        json.dumps([CLAUDE_RESULT]),
        json.dumps({"event": "step_update"}) + "\n" + json.dumps(CLAUDE_RESULT),
        '{"usage": "x"}',
        '{"type": "result", "usage": {"input_tokens": true, "output_tokens": -1}}',
    ],
)
def test_garbage_reports_nothing_and_never_raises(harness: Harness, text: str) -> None:
    assert run_usage.parse(harness, text, text) == NOTHING


LIMIT_LINE = "You've hit your weekly limit \xb7 resets 3am (UTC)"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (LIMIT_LINE, {"limit": "weekly", "resets": "3am (UTC)"}),
        (f"{LIMIT_LINE}\n", {"limit": "weekly", "resets": "3am (UTC)"}),
        ("You've hit your weekly limit\n", {"limit": "weekly", "resets": None}),
        (
            "You've hit your daily limit \xb7 resets 5pm (UTC)",
            {"limit": "daily", "resets": "5pm (UTC)"},
        ),
    ],
)
def test_limit_notice_reads_kind_and_reset_text(
    text: str, expected: dict[str, str | None]
) -> None:
    assert run_usage.limit_notice(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "",
        "plain answer\n\nVERDICT: GO\n",
        json.dumps({"type": "result", "result": LIMIT_LINE}),
        f"Note:\n{LIMIT_LINE}\n",
        "You've hit your weekly limit \xb7 resets ",
    ],
)
def test_non_notice_output_gives_no_limit_notice(text: str) -> None:
    assert run_usage.limit_notice(text) is None


AGY_QUOTA_LOG = (
    "error: Individual quota reached, Resets in 15m\n"
    'AGY_ERROR RESOURCE_EXHAUSTED (code 429) {"retryable":true}\n'
    "harness exited 3\n"
    "fault publication: nothing to publish\n"
)


def test_limit_notice_reads_reset_from_agy_quota_log() -> None:
    assert run_usage.limit_notice(AGY_QUOTA_LOG) == {
        "limit": "individual",
        "resets": "in 15m",
    }
    assert run_usage.limit_notice("error: Individual quota reached\n") == {
        "limit": "individual",
        "resets": None,
    }


def test_combine_sums_reported_usage_and_preserves_missing_fields() -> None:
    assert run_usage.combine([]) == NOTHING
    plan = {
        "input_tokens": 120,
        "output_tokens": 45,
        "total_tokens": 165,
        "cost_usd": 0.5,
        "source": "claude result",
    }
    build = {
        "input_tokens": 80,
        "output_tokens": 25,
        "total_tokens": 105,
        "cost_usd": 0.25,
        "source": "claude result",
    }
    assert run_usage.combine([plan]) == plan
    assert run_usage.combine([plan, build]) == {
        "input_tokens": 200,
        "output_tokens": 70,
        "total_tokens": 270,
        "cost_usd": 0.75,
        "source": "claude result",
    }
    no_cost = {**build, "cost_usd": NOT_REPORTED}
    assert run_usage.combine([plan, no_cost]) == {
        "input_tokens": 200,
        "output_tokens": 70,
        "total_tokens": 270,
        "cost_usd": NOT_REPORTED,
        "source": "claude result",
    }
    assert run_usage.combine([plan, NOTHING]) == NOTHING
    codex = {**NOTHING, "total_tokens": 50, "source": "codex log"}
    assert run_usage.combine([plan, codex]) == {
        **NOTHING,
        "total_tokens": 215,
    }
