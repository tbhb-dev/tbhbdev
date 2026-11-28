"""Exercise the rule for holding a dependency-bot pull request behind main."""

from tbhbdev.alpha import pr_loop_behind as behind

HEAD = "abcd1234abcd1234"
OLD_HEAD = "dcba4321dcba4321"


def test_recognizes_dependency_bot_logins() -> None:
    for login in ("renovate[bot]", "Renovate-Bot", "app/renovate"):
        assert behind.is_dependency_bot(login)
    for login in ("tony", "", None):
        assert not behind.is_dependency_bot(login)


def test_up_to_date_head_can_be_reviewed() -> None:
    recorded = behind.Recorded(OLD_HEAD, 5, OLD_HEAD)
    action, passes, updated = behind.behind_decision(recorded, HEAD, 0)
    assert action is None
    assert passes == 0
    assert updated is recorded


def test_unreadable_base_waits_without_changing_counters() -> None:
    recorded = behind.Recorded(OLD_HEAD, 5, OLD_HEAD)
    action, passes, updated = behind.behind_decision(recorded, HEAD, None)
    assert action == "wait"
    assert passes == 5
    assert updated is recorded


def test_fourth_behind_pass_requests_rebase() -> None:
    recorded = behind.Recorded(None, 0, None)
    for expected_passes, expected_action in enumerate(
        ("wait", "wait", "wait", "rebase"), start=1
    ):
        action, passes, recorded = behind.behind_decision(recorded, HEAD, 2)
        assert (action, passes) == (expected_action, expected_passes)
        assert recorded == behind.Recorded(HEAD, expected_passes, None)


def test_already_asked_head_keeps_waiting() -> None:
    recorded = behind.Recorded(HEAD, 4, HEAD)
    for expected_passes in range(5, 8):
        action, passes, recorded = behind.behind_decision(recorded, HEAD, 2)
        assert (action, passes) == ("wait", expected_passes)
        assert recorded == behind.Recorded(HEAD, expected_passes, HEAD)


def test_new_head_restarts_count_and_allows_another_request() -> None:
    recorded = behind.Recorded(OLD_HEAD, 7, OLD_HEAD)
    for expected_passes, expected_action in enumerate(
        ("wait", "wait", "wait", "rebase"), start=1
    ):
        action, passes, recorded = behind.behind_decision(recorded, HEAD, 2)
        assert (action, passes) == (expected_action, expected_passes)
        assert recorded == behind.Recorded(HEAD, expected_passes, OLD_HEAD)


def test_behind_pass_leaves_input_record_unchanged() -> None:
    recorded = behind.Recorded(HEAD, 3, None)
    action, passes, updated = behind.behind_decision(recorded, HEAD, 2)
    assert (action, passes, updated) == ("rebase", 4, behind.Recorded(HEAD, 4, None))
    assert recorded == behind.Recorded(HEAD, 3, None)
