"""The push guard checks names when a push creates a branch."""

from typing import TYPE_CHECKING

import pytest

from tbhbdev import userconfig
from tbhbdev.guard import pre_push_guard as pg

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture


ZERO = "0" * 40
BASE = "1" * 40
HEAD = "2" * 40
BRANCH = "refs/heads/agent/prepare-EXAMPLEHOST01"


@pytest.mark.parametrize(
    ("rows", "message"),
    [
        (
            [
                f"HEAD {HEAD} refs/heads/agent/topic {ZERO}",
                f"HEAD {HEAD} {BRANCH} {ZERO}",
            ],
            "push refused because the branch name contains a host name",
        ),
        ([f"HEAD {HEAD} {BRANCH} {BASE}"], ""),
        ([f"HEAD {ZERO} {BRANCH} {BASE}"], ""),
        ([f"HEAD {HEAD} refs/tags/prepare-examplehost01 {ZERO}"], ""),
    ],
)
def test_push_checks_host_names_when_creating_a_branch(
    tmp_path: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    rows: list[str],
    message: str,
) -> None:
    mocker.patch.dict("os.environ", {"XDG_CONFIG_HOME": str(tmp_path)})
    config = userconfig.path()
    config.parent.mkdir()
    config.write_text(
        '[[agent.host]]\nname = "examplehost01"\nos = "linux"\nshell = "bash"\n'
        'account = "agent"\naccounts = ["agent"]\n'
    )
    mocker.patch("sys.stdin.read", autospec=True, return_value="\n".join(rows) + "\n")
    mocker.patch.object(pg, "remote_tips", autospec=True, return_value=[])
    verify_ref = mocker.patch.object(pg, "ref_problems", autospec=True, return_value=[])

    assert pg.main(["origin", "../remote.git"], "pre-push-guard") == bool(message)
    assert capsys.readouterr().err == (f"{message}\n" if message else "")
    assert verify_ref.call_count == (0 if message else len(rows))
