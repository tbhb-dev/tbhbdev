"""The one place that builds a GitHub REST client, its URLs and its pagination."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

import httpx2

from tbhbdev import github_tls
from tbhbdev.support import github_auth

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

ROOT = "https://api.github.com"
PAGE_SIZE = 100


@dataclass(frozen=True)
class CallKind:
    """The redirect and timeout settings that one kind of call shares."""

    timeout: httpx2.Timeout | float
    follow_redirects: bool


# Token exchange and installation lookups.
APP = CallKind(httpx2.Timeout(10.0, connect=5.0), follow_redirects=False)
# Reads on the session's `gh` credential.
READ = CallKind(20, follow_redirects=False)


def client(
    kind: CallKind,
    token: str,
    *,
    transport: httpx2.BaseTransport | None = None,
    event_hooks: Mapping[str, list[Callable[[httpx2.Request], None]]] | None = None,
) -> httpx2.Client:
    """A GitHub API client of KIND that sends TOKEN and ignores the proxy."""
    return httpx2.Client(
        base_url=ROOT,
        headers=github_auth.bearer_headers(token),
        timeout=kind.timeout,
        follow_redirects=kind.follow_redirects,
        transport=transport,
        trust_env=False,
        verify=github_tls.public_roots(),
        event_hooks=event_hooks,
    )


def paginate(http: httpx2.Client, path: str) -> list[object]:
    """Every item of the list that GET PATH answers, across all its pages.

    Each request goes through HTTP, so each sends HTTP's one set of headers.

    Raises:
        httpx2.HTTPStatusError: A page answered with an unsuccessful status.
        ValueError: A page is not a JSON list, or its next link leaves GitHub.
    """
    items: list[object] = []
    url: str | None = path
    params: dict[str, int] | None = {"per_page": PAGE_SIZE}
    while url is not None:
        response = http.get(url, params=params).raise_for_status()
        page = response.json()
        if not isinstance(page, list):
            message = "a page of the list is not a JSON list"
            raise ValueError(message)  # noqa: TRY004  # Malformed reply.
        items.extend(page)
        url = response.links.get("next", {}).get("url")
        params = None
        if url is not None and httpx2.URL(url).host != http.base_url.host:
            message = "the next page is not on GitHub"
            raise ValueError(message)
    return items
