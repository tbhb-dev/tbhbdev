"""Exercise the PR loop's refused-launch stop rules."""

import pytest

from tbhbdev.alpha import pr_loop_refusals as refusals

HEAD = "abcd1234abcd1234"
OLD_HEAD = "dcba4321dcba4321"


def test_first_refusal_waits_without_mutating_state() -> None:
    recorded: dict[str, object] = {"rounds": 1}
    updates, kind, reason = refusals.record_refusal(
        recorded, HEAD, "review", "first line\npermission denied\n", ()
    )
    assert recorded == {"rounds": 1}
    assert updates == {
        "refused_head": HEAD,
        "refused_n": 1,
        "refused_last": "permission denied",
        "no_host": 1,
    }
    assert kind == "wait"
    assert reason == "review: launch refused (1 of 2): permission denied"


def test_second_refusal_at_same_head_needs_model() -> None:
    recorded: dict[str, object] = {
        "refused_head": HEAD,
        "refused_n": 1,
        "refused_last": "permission denied",
        "no_host": 1,
    }
    snapshot = dict(recorded)
    updates, kind, reason = refusals.record_refusal(
        recorded, HEAD, "review", "launch rejected", ()
    )
    assert recorded == snapshot
    assert updates == {
        "refused_head": HEAD,
        "refused_n": 2,
        "refused_last": "launch rejected",
        "no_host": 2,
    }
    assert kind == "needs_model"
    assert reason == (
        f"review: launch refused 2 times at {HEAD[:8]}, launches stopped until"
        " the head changes or `set ... no_host=0`: launch rejected"
    )


def test_refusal_at_new_head_counts_from_one() -> None:
    recorded: dict[str, object] = {
        "refused_head": OLD_HEAD,
        "refused_n": 2,
        "refused_last": "older refusal",
        "no_host": 2,
    }
    updates, kind, reason = refusals.record_refusal(
        recorded, HEAD, "merge_main", "denied", ()
    )
    assert updates == {
        "refused_head": HEAD,
        "refused_n": 1,
        "refused_last": "denied",
        "no_host": 3,
    }
    assert kind == "wait"
    assert reason == "merge_main: launch refused (1 of 2): denied"


def test_host_names_replaced_and_last_line_cut() -> None:
    long_tail = "x" * 200
    output = f"ignored\n  alpha-2 and alpha refused: {long_tail}  \n\n   \n"
    updates, kind, reason = refusals.record_refusal(
        {}, HEAD, "review", output, ("alpha", "alpha-2")
    )
    expected_last = f"host and host refused: {long_tail}"[:160]
    assert len(expected_last) == 160
    assert updates["refused_last"] == expected_last
    assert kind == "wait"
    assert reason == f"review: launch refused (1 of 2): {expected_last}"


def test_blank_output_records_empty_last_line() -> None:
    updates, kind, reason = refusals.record_refusal({}, HEAD, "review", "\n  \n", ())
    assert updates["refused_last"] == ""
    assert kind == "wait"
    assert reason == "review: launch refused (1 of 2): "


@pytest.mark.parametrize("refused_n", [refusals.REFUSE_STOP, refusals.REFUSE_STOP + 1])
def test_launches_stopped_at_or_above_threshold(refused_n: int) -> None:
    recorded: dict[str, object] = {
        "refused_head": HEAD,
        "refused_n": refused_n,
        "refused_last": "ssh refused",
    }
    assert refusals.launches_stopped(recorded, HEAD) == (
        f"launches stopped after {refused_n} refusals at {HEAD[:8]}"
        " (last: ssh refused); a new head or `set ... no_host=0` resumes"
    )


@pytest.mark.parametrize(
    ("recorded", "head"),
    [
        ({}, HEAD),
        ({"refused_head": HEAD, "refused_n": 1, "refused_last": "once"}, HEAD),
        ({"refused_head": OLD_HEAD, "refused_n": 2, "refused_last": "old"}, HEAD),
    ],
)
def test_launches_stopped_false_below_threshold_or_new_head(
    recorded: dict[str, object], head: str
) -> None:
    assert refusals.launches_stopped(recorded, head) is None


def test_clear_refusals_drops_exactly_three_keys() -> None:
    recorded: dict[str, object] = {
        "rounds": 1,
        "no_host": 2,
        "review_head": HEAD,
        "refused_head": HEAD,
        "refused_n": 2,
        "refused_last": "ssh refused",
    }
    snapshot = dict(recorded)
    cleared = refusals.clear_refusals(recorded)
    assert recorded == snapshot
    assert cleared == {"rounds": 1, "no_host": 2, "review_head": HEAD}
    assert cleared is not recorded
