"""Exercise the build starvation alert on passes that launch nothing."""

from datetime import UTC, datetime, timedelta

from tbhbdev.build_launch import starved as bs

START = datetime(2026, 1, 10, 4, tzinfo=UTC)


def empty(minute: int, refused: tuple[int, ...] = (427,)) -> bs.Pass:
    return bs.Pass(START + timedelta(minutes=minute), 0, 13, 2, refused)


def test_sixty_minutes_of_empty_passes_alert_once() -> None:
    watch = bs.Watch()
    alerts = [watch.record(empty(minute)) for minute in range(0, 130, 5)]
    assert [a for a in alerts if a] == [alerts[12]]
    assert alerts[11] is None
    assert alerts[12] is not None
    assert alerts[12].startswith("BUILD-STARVED")


def test_alert_line_lists_top_refusing_prs() -> None:
    watch = bs.Watch()
    alert = None
    for minute in range(0, 65, 5):
        refused = (427, 427, 9) if minute % 10 == 0 else (427, 12)
        alert = watch.record(empty(minute, refused)) or alert
    assert alert is not None
    assert "#427 (20)" in alert
    assert alert.index("#427") < alert.index("#9 (7)") < alert.index("#12 (6)")


def test_a_launch_resets_the_streak() -> None:
    watch = bs.Watch()
    for minute in range(0, 55, 5):
        assert watch.record(empty(minute)) is None
    assert watch.record(bs.Pass(START + timedelta(minutes=55), 1, 12, 2, ())) is None
    assert watch.record(empty(60)) is None
    assert watch.record(empty(115)) is None
    assert watch.record(empty(120)) is not None


def test_no_free_slots_or_no_ready_issues_is_not_starvation() -> None:
    watch = bs.Watch()
    for minute in range(0, 130, 5):
        full = bs.Pass(START + timedelta(minutes=minute), 0, 0, 2, ())
        idle = bs.Pass(START + timedelta(minutes=minute), 0, 5, 0, ())
        assert watch.record(full) is None
        assert watch.record(idle) is None
