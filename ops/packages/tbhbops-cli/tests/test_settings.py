"""The settings command writes managed settings only as root, or reports them."""

import io
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tbhbops_cli import cli, settings
from tbhbops_cli.common import CliError, Http

DOCUMENT = '{"env": {"A": "1"}}'
RENDERED = '{\n  "env": {\n    "A": "1"\n  }\n}\n'
REFERENCE = "op:\x2f/vault/item/field"


@pytest.fixture
def token_file(tmp_path: Path) -> Path:
    directory = tmp_path / "etc"
    directory.mkdir(mode=0o755)
    path = directory / "token"
    path.write_text("fixture", encoding="utf-8")
    path.chmod(0o600)
    return path


def serving(value: str = DOCUMENT) -> Http:
    def http(
        _method: str, url: str, _headers: object, _body: bytes | None
    ) -> tuple[int, bytes]:
        if url.endswith("/v1/vaults"):
            return 200, b'[{"id": "v1", "name": "vault"}]'
        if url.endswith("/items"):
            return 200, b'[{"id": "i1", "title": "item"}]'
        return 200, json.dumps(
            {"fields": [{"label": "field", "value": value}]}
        ).encode()

    return http


def run(
    token_file: Path,
    target: Path,
    *,
    check: bool,
    euid: int = 0,
    value: str = DOCUMENT,
) -> str:
    out = io.StringIO()
    settings.sync(
        {"OP_CONNECT_HOST": "https://example.invalid"},
        serving(value),
        lambda _argv: "",
        euid,
        out,
        token_file=token_file,
        ref=REFERENCE,
        target=target,
        check=check,
    )
    return out.getvalue()


def test_it_writes_the_settings_and_reports_the_change(
    token_file: Path, tmp_path: Path
) -> None:
    target = tmp_path / "claude" / "managed-settings.json"
    assert run(token_file, target, check=False) == "changed\n"
    assert target.read_text(encoding="utf-8") == RENDERED
    assert target.stat().st_mode & 0o777 == 0o644
    assert run(token_file, target, check=False) == "current\n"


def test_it_replaces_changed_settings(token_file: Path, tmp_path: Path) -> None:
    target = tmp_path / "managed-settings.json"
    target.write_text("{}\n", encoding="utf-8")
    assert run(token_file, target, check=False) == "changed\n"
    assert target.read_text(encoding="utf-8") == RENDERED


def test_it_refuses_to_write_when_not_root(token_file: Path, tmp_path: Path) -> None:
    target = tmp_path / "managed-settings.json"
    with pytest.raises(CliError, match="requires root"):
        run(token_file, target, check=False, euid=1000)
    assert not target.exists()


def test_check_mode_reports_the_diff_without_writing(
    token_file: Path, tmp_path: Path
) -> None:
    target = tmp_path / "managed-settings.json"
    target.write_text("{}\n", encoding="utf-8")
    report = run(token_file, target, check=True, euid=1000)
    assert report.endswith("would change\n")
    assert '+  "env": {' in report
    assert target.read_text(encoding="utf-8") == "{}\n"
    assert run(token_file, tmp_path / "missing" / "file.json", check=True).endswith(
        "would change\n"
    )
    assert not (tmp_path / "missing").exists()


def test_check_mode_reports_current_settings(token_file: Path, tmp_path: Path) -> None:
    target = tmp_path / "managed-settings.json"
    target.write_text(RENDERED, encoding="utf-8")
    assert run(token_file, target, check=True) == "current\n"


def test_it_rejects_a_symlinked_credential_file(
    token_file: Path, tmp_path: Path
) -> None:
    link = token_file.parent / "link"
    link.symlink_to(token_file)
    with pytest.raises(CliError, match="token_file: Credential file is unavailable"):
        run(link, tmp_path / "managed-settings.json", check=True)


def test_it_rejects_unsafe_credential_files(token_file: Path, tmp_path: Path) -> None:
    target = tmp_path / "managed-settings.json"
    token_file.chmod(0o644)
    with pytest.raises(CliError, match="token_file"):
        run(token_file, target, check=True)
    token_file.chmod(0o600)
    token_file.parent.chmod(0o777)
    with pytest.raises(CliError, match="token_file"):
        run(token_file, target, check=True)
    token_file.parent.chmod(0o755)
    token_file.write_text("\n", encoding="utf-8")
    with pytest.raises(CliError, match="token_file"):
        run(token_file, target, check=True)
    with pytest.raises(CliError, match="token_file"):
        run(tmp_path / "absent", target, check=True)


def test_it_rejects_a_settings_item_that_is_not_a_json_object(
    token_file: Path, tmp_path: Path
) -> None:
    target = tmp_path / "managed-settings.json"
    for value in ("[1]", "not json"):
        with pytest.raises(CliError, match="not a JSON object"):
            run(token_file, target, check=False, value=value)
    assert not target.exists()


def test_the_command_reports_the_token_file_error_through_the_cli(
    token_file: Path, tmp_path: Path
) -> None:
    system = cli.System(
        {"OP_CONNECT_HOST": "https://example.invalid"},
        serving(),
        lambda _argv: "",
        tmp_path,
        tmp_path / "words",
        datetime(2026, 12, 6, tzinfo=UTC),
        "test-host",
    )
    link = token_file.parent / "link"
    link.symlink_to(token_file)
    err = io.StringIO()
    argv = ["settings", "sync", "--check", "--token-file", str(link)]
    assert cli.run(argv, system, io.StringIO(), err) == 1
    assert err.getvalue() == (
        "tbhbops settings sync: token_file: Credential file is unavailable or unsafe\n"
    )


def test_the_command_refuses_to_write_without_root_through_the_cli(
    token_file: Path, tmp_path: Path
) -> None:
    system = cli.System(
        {"OP_CONNECT_HOST": "https://example.invalid"},
        serving(),
        lambda _argv: "",
        tmp_path,
        tmp_path / "words",
        datetime(2026, 12, 6, tzinfo=UTC),
        "test-host",
        euid=1000,
    )
    err = io.StringIO()
    argv = ["settings", "sync", "--token-file", str(token_file)]
    assert cli.run(argv, system, io.StringIO(), err) == 1
    assert "requires root" in err.getvalue()


def test_the_defaults_match_the_provisioned_agent_token() -> None:
    assert settings.TOKEN_FILE == Path(
        "/home/agent/.config/tbhbdev/secrets/connect-token"
    )
    assert settings.REFERENCE.startswith("op:\x2f/host-0-shared/")
