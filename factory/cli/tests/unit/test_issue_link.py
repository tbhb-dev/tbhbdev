# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

from unittest.mock import Mock, call

import pytest

from tbhbdev import issue_link


@pytest.mark.parametrize("remove", [False, True])
def test_dependency_flags_write_the_same_edge(
    monkeypatch: pytest.MonkeyPatch, remove: bool
) -> None:
    blocked = "/repos/example/demo/issues/7"
    blocker = "/repos/example/demo/issues/9"
    answers = {
        blocked: {"id": 107, "url": blocked},
        blocker: {"id": 109, "url": blocker},
        f"{blocker}/dependencies/blocked_by?per_page=100": [],
    }
    verb = "unblock" if remove else "block"
    path = f"{blocked}/dependencies/blocked_by"
    expected = (
        call("DELETE", f"{path}/109")
        if remove
        else call("POST", path, {"issue_id": 109})
    )
    client = Mock()
    client.rest.side_effect = lambda method, path, *_: (
        answers[path] if method == "GET" else {}
    )
    monkeypatch.setattr(
        "tbhbdev.content.issues.GitHubClient", Mock(return_value=client)
    )
    monkeypatch.setattr("tbhbdev.content.issue_relationships.audit", Mock())
    first, second = "example/demo#7", "example/demo#9"
    link = ["link", first, "--blocked-by", second]
    for argv in (
        [verb, first, "--by", second],
        [verb, first, "--blocked-by", second],
        [verb, second, "--blocking", first],
        [*link, "--remove"] if remove else link,
    ):
        assert issue_link.main(argv, "tbhbdev issue") == 0
        assert [
            write for write in client.rest.call_args_list if write.args[0] != "GET"
        ] == [expected]
        client.rest.reset_mock()
