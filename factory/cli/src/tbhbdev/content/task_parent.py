"""Refuse a Task parent that cannot hold a Task, before the Task exists."""

from tbhbdev.content import issues
from tbhbdev.content.issues import (
    Client,
    IssueRef,
    _issue_type,
    _task_parent_refusal,
)
from tbhbdev.content_model import Refused


def check_task_parent(parent: IssueRef, *, client: Client | None = None) -> None:
    """Refuse a parent that cannot hold a new Task, before the Task exists.

    Raises:
        Refused: The parent is an Initiative, Epic, or Task.
    """
    api = client if client is not None else issues.GhClient()
    parent_type = _issue_type(api.rest("GET", parent.path))
    if message := _task_parent_refusal(parent_type):
        msg = f"Cannot create a Task under {parent.issue_id}: {message}"
        raise Refused(msg)
