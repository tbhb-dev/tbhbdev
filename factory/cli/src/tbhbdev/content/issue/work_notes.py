"""Find an issue comment by its durable marker."""

from typing import TYPE_CHECKING, cast

lazy from tbhbdev.support.json import Json

if TYPE_CHECKING:
    from tbhbdev.content.issue_client import Client, IssueRef


def find_comment_by_marker(
    api: Client, ref: IssueRef, marked_body: object
) -> Json | None:
    """Return the first issue comment whose body matches marked_body, or None."""
    page_size = 100
    page = 1
    while True:
        path = f"{ref.path}/comments?per_page={page_size}&page={page}"
        response: object = api.rest("GET", path)
        if not isinstance(response, list):
            message = "work note recovery could not read issue comments"
            raise TypeError(message)
        for comment in cast("list[Json]", response):
            if comment.get("body") == marked_body:
                return comment
        if len(response) < page_size:
            return None
        page += 1
