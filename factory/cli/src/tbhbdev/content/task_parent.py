"""Refuse a Task parent that cannot hold a Task, before the Task exists."""

from typing import TYPE_CHECKING

from tbhbdev.content import issues
from tbhbdev.content.issue_relationships import _issue_type, _task_parent_refusal
from tbhbdev.content_model import Refused

if TYPE_CHECKING:
    from tbhbdev.content.issue_client import Client, IssueRef


def check_task_parent(parent: IssueRef, *, client: Client | None = None) -> None:
    """Refuse a parent that cannot hold a new Task, before the Task exists.

    Raises:
        Refused: The parent is an Initiative, Epic, or Task.
    """
    api = client if client is not None else issues.GitHubClient()
    parent_type = _issue_type(api.rest("GET", parent.path))
    if message := _task_parent_refusal(parent_type):
        msg = f"Cannot create a Task under {parent.issue_id}: {message}"
        raise Refused(msg)
