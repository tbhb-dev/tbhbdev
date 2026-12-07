# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""The GitHub token check and request headers."""

import pytest

from tbhbdev.support import github_auth

TOKEN = "ghs" + "_FakeInstallationToken0123456789"


@pytest.mark.parametrize("value", [TOKEN, "a.b~c+d/e=f-g_h"])
def test_is_token_accepts_token_characters(value: str) -> None:
    assert github_auth.is_token(value)


@pytest.mark.parametrize("value", ["", "a b", "bad\nx", "a:b", 5, None])
def test_is_token_refuses_anything_else(value: object) -> None:
    assert not github_auth.is_token(value)


def test_bearer_headers_send_the_token_unchanged() -> None:
    assert github_auth.bearer_headers(TOKEN) == {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "Authorization": f"Bearer {TOKEN}",
    }
