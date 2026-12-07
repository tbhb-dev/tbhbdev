"""Tests for the GitHub REST client, its call kinds and its pagination."""

import httpx2
import pytest

from tbhbdev.support import github_rest

FAKE = "fake-rest-value"  # Stub credential.
NEXT = '<https://api.github.com/items?page={}>; rel="next"'


def serve(pages: list[object]) -> tuple[httpx2.Client, list[httpx2.Request]]:
    """A client whose Nth request answers pages[N], linked to the one after."""
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        index = len(seen)
        links = {"Link": NEXT.format(index + 1)} if index < len(pages) else {}
        return httpx2.Response(200, json=pages[index - 1], headers=links)

    client = github_rest.client(
        github_rest.APP, FAKE, transport=httpx2.MockTransport(handler)
    )
    return client, seen


def test_client_has_the_shared_root_and_one_accept_header() -> None:
    client = github_rest.client(github_rest.APP, FAKE)
    assert str(client.base_url) == "https://api.github.com"
    assert client.headers.get_list("Accept") == ["application/vnd.github+json"]
    assert client.headers["Authorization"] == f"Bearer {FAKE}"
    assert client.trust_env is False


@pytest.mark.parametrize("kind", [github_rest.APP, github_rest.READ])
def test_call_kinds_do_not_follow_redirects(kind: github_rest.CallKind) -> None:
    client = github_rest.client(kind, FAKE)
    assert client.follow_redirects is False
    assert client.timeout == httpx2.Timeout(kind.timeout)


def test_call_kinds_differ_in_timeout() -> None:
    assert github_rest.APP.timeout != github_rest.READ.timeout


def test_paginate_returns_every_page_with_one_accept_header() -> None:
    client, seen = serve([[1, 2], [3], [4, 5]])
    assert github_rest.paginate(client, "/items") == [1, 2, 3, 4, 5]
    assert len(seen) == 3
    assert seen[0].url.params["per_page"] == "100"
    assert all(
        request.headers.get_list("Accept") == ["application/vnd.github+json"]
        for request in seen
    )


def test_paginate_refuses_a_next_page_off_github() -> None:
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(
            200, json=[1], headers={"Link": '<https://example.test/x>; rel="next"'}
        )

    client = github_rest.client(
        github_rest.APP, FAKE, transport=httpx2.MockTransport(handler)
    )
    with pytest.raises(ValueError, match="not on GitHub"):
        github_rest.paginate(client, "/items")


def test_paginate_refuses_a_page_that_is_not_a_list() -> None:
    client, _ = serve([{"message": "no"}])
    with pytest.raises(ValueError, match="not a JSON list"):
        github_rest.paginate(client, "/items")
