"""Exercise the merge queue step of the PR loop."""

from datetime import UTC, datetime

from tbhbdev.alpha import pr_loop_queue as queue

HEAD = "abcd1234abcd1234"
NOW = datetime(2026, 11, 28, 12, 30, 45, 999, tzinfo=UTC)
NOW_ISO = "2026-11-28T12:30:45+00:00"
ENTRY = queue.QueueEntry(position=2, state="QUEUED")


def _view(
    *,
    state: str = "OPEN",
    merged: bool = False,
    entry: queue.QueueEntry | None = None,
) -> queue.QueueView:
    return {
        "state": state,
        "merged": merged,
        "headRefOid": HEAD,
        "mergeQueueEntry": entry,
    }


def test_failed_read_needs_the_model() -> None:
    step = queue.queue_step(None, {"head": "feed5678feed5678"}, NOW)

    assert step == queue.QueueStep(
        "needs_model", "merge queue read failed at feed5678", {}, ()
    )


def test_merged_flag_is_done() -> None:
    step = queue.queue_step(_view(merged=True), {}, NOW)

    assert step == queue.QueueStep(
        "done", "state=MERGED head=abcd1234", {"done": 1}, ()
    )


def test_merged_state_is_done() -> None:
    step = queue.queue_step(_view(state="MERGED"), {}, NOW)

    assert step == queue.QueueStep(
        "done", "state=MERGED head=abcd1234", {"done": 1}, ()
    )


def test_closed_is_done() -> None:
    step = queue.queue_step(_view(state="CLOSED"), {}, NOW)

    assert step == queue.QueueStep(
        "done", "state=CLOSED head=abcd1234", {"done": 1}, ()
    )


def test_entry_waits() -> None:
    step = queue.queue_step(_view(entry=ENTRY), {}, NOW)

    assert step == queue.QueueStep(
        "wait", "in the merge queue at abcd1234 (position 2, QUEUED)", {}, ()
    )


def test_entry_clears_ejected() -> None:
    step = queue.queue_step(_view(entry=ENTRY), {"ejected": 1}, NOW)

    assert step.kind == "wait"
    assert step.removes == ("ejected",)


def test_ejection_is_recorded_and_needs_the_model() -> None:
    step = queue.queue_step(_view(), {"ejections": 1}, NOW)

    assert step.kind == "needs_model"
    assert step.reason == (
        "ejected from the merge queue at abcd1234 (ejection 2): "
        "classify the failed merge group before re-queueing"
    )
    assert step.updates == {"ejected": 1, "ejected_at": NOW_ISO, "ejections": 2}


def test_first_ejection_counts_from_zero() -> None:
    step = queue.queue_step(_view(), {}, NOW)

    assert step.updates == {"ejected": 1, "ejected_at": NOW_ISO, "ejections": 1}


def test_second_ejected_pass_does_not_count_again() -> None:
    recorded: queue.Recorded = {"ejected": 1, "ejected_at": "earlier", "ejections": 1}

    step = queue.queue_step(_view(), recorded, NOW)

    assert step.kind == "needs_model"
    assert step.updates == {}
    assert "(ejection 1)" in step.reason


def test_ejection_with_a_reason_requeues() -> None:
    step = queue.queue_step(_view(), {"requeue": "flaky test"}, NOW)

    assert step.kind == "requeue"
    assert step.reason == "re-queue (reason: flaky test)"
    assert step.updates == {"ejected": 1, "ejected_at": NOW_ISO, "ejections": 1}


def test_queue_step_does_not_mutate_recorded() -> None:
    recorded: queue.Recorded = {"ejections": 1}

    queue.queue_step(_view(), recorded, NOW)

    assert recorded == {"ejections": 1}


def test_record_requeue_starts_a_history() -> None:
    recorded: queue.Recorded = {"ejected": 1, "requeue": "flaky test", "ejections": 1}

    updates, removes = queue.record_requeue(recorded, HEAD, "flaky test", NOW)

    assert removes == ("requeue", "ejected")
    assert updates == {
        "history": [
            {
                "at": NOW_ISO,
                "event": "requeue",
                "ejection": 1,
                "head": HEAD,
                "reason": "flaky test",
            }
        ],
        "last_requeue_reason": "flaky test",
    }


def test_record_requeue_appends_to_existing_history() -> None:
    earlier: dict[str, str | int] = {"at": "before", "event": "requeue", "ejection": 1}
    recorded: queue.Recorded = {"history": [earlier], "ejections": 2}

    updates, _ = queue.record_requeue(recorded, HEAD, "infra", NOW)

    assert updates == {
        "history": [
            earlier,
            {
                "at": NOW_ISO,
                "event": "requeue",
                "ejection": 2,
                "head": HEAD,
                "reason": "infra",
            },
        ],
        "last_requeue_reason": "infra",
    }
    assert recorded.get("history") == [earlier]
