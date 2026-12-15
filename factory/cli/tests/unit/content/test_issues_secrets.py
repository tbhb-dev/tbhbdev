"""A body that carries a secret is refused before any write."""

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.content import issue_client
from tbhbdev.content import issues as cw
lazy from tbhbdev.support.json import Json


class Client:
    def __init__(self) -> None:
        self.writes: list[str] = []

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if (method, path) == ("GET", "/repos/example/demo"):
            return {"visibility": "private", "full_name": "example/demo"}
        self.writes.append(f"{method} {path} {payload}")
        return {}

    def graphql(self, query: str, variables: Json) -> Json:
        self.writes.append(f"{query} {variables}")
        return {}


@pytest.mark.usefixtures("private_issue_scans")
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
    client = Client()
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
    assert client.writes == []


def test_status_move_note_labels_do_not_reach_vale(mocker: MockerFixture) -> None:
    vale = mocker.patch.object(
        issue_client, "vale_errors", autospec=True, return_value=[]
    )
    note = "Work status: Todo\nReason: Verify it.\n\nactor"
    issue_client.check_private_and_prose(note, "issue comment", "PRIVATE")
    vale.assert_called_once_with("\nReason  Verify it.\n\nactor")


def test_unavailable_vale_refuses_prose_without_echoing_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing(_text: str) -> list[tuple[int, str]]:
        raise FileNotFoundError

    monkeypatch.setattr(issue_client, "vale_errors", missing)
    with pytest.raises(cw.Refused, match=r"^cannot check issue body for prose$"):
        issue_client.check_private_and_prose("Secret text", "issue body", "PUBLIC")
