"""A body that carries a secret is refused before any write."""

import pytest
from unit.content.test_issues import RecordingClient, scans
lazy from pytest_mock import MockerFixture

from tbhbdev.content import issues as cw

__all__ = ["scans"]


@pytest.mark.usefixtures("scans")
@pytest.mark.parametrize("dry_run", [False, True])
def test_a_change_body_carrying_a_secret_is_refused(
    mocker: MockerFixture, dry_run: bool
) -> None:
    token = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"
    body = (
        "# Rotate the edge certificate on the proxy\n\n"
        "## Change\n\nInstall the new certificate and reload the proxy service.\n\n"
        "## Rollback\n\nRestore the previous certificate and reload the proxy.\n\n"
        f"## Approver\n\nThe operations lead approved it. Token: {token}\n"
    )

    def scan(text: str, what: str, **_kwargs: object) -> None:
        if token in text:
            raise cw.secret_scan.FindingRefusal(what, [(9, "github-pat")])

    mocker.patch.object(cw.secret_scan, "scan", autospec=True, side_effect=scan)
    client = RecordingClient()
    with pytest.raises(cw.Refused, match="github-pat on line 9") as refusal:
        cw.create_issue(
            "example/demo",
            "Rotate the edge certificate on the proxy",
            body,
            issue_type="Change",
            client=client,
            dry_run=dry_run,
        )
    assert token not in str(refusal.value)
    assert client.calls == []
