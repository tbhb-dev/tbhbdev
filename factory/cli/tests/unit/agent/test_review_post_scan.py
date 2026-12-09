"""A review the host would post is scanned for secrets before any request."""

from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import review_post
from tbhbdev.guard import secret_scan
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.review import review_doc

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture, MockType

HEAD = "a" * 40


def test_create_refuses_a_flagged_review_before_any_request(
    tmp_path: Path, mocker: MockerFixture, stub_gitleaks: MockType
) -> None:
    stub_gitleaks.side_effect = secret_scan.FindingRefusal(
        "the review", [(2, "canary")]
    )
    mocker.patch.object(
        review_post, "validate", autospec=True, return_value=({"event": "APPROVE"}, "")
    )
    mocker.patch.object(pr_tools, "root", return_value=tmp_path)
    request = mocker.patch.object(review_post.httpx2, "request", autospec=True)
    sub = review_post.Submission("github.com/o/r", 7, "", HEAD, "stamp", tmp_path)
    with pytest.raises(review_doc.ReviewError, match="rule canary on line"):
        review_post.create(sub, "minted", mocker.Mock())
    request.assert_not_called()
