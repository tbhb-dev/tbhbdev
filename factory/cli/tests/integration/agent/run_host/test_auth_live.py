"""Live sign-in uses production copying, refresh write-back and removal."""

import dataclasses
import json
import stat
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import credentials, runfiles
from tbhbdev.agent.model import Harness
from tbhbdev.agent.run_host.auth import finish_auth
from tbhbdev.agent.run_host.paths import planned_paths
from tbhbdev.agent.run_host.state import Prepared
from tbhbdev.testing.builders.agent_host_example import make_run

if TYPE_CHECKING:
    from collections.abc import Generator

    from tbhbdev.agent.model import RunPaths
    from tbhbdev.agent.run_host.state import Run


@contextmanager
def _codex_auth(
    run: Run, paths: RunPaths, account_home: Path, root: Path
) -> Generator[RunPaths]:
    assert run.request.harness is Harness.CODEX
    directory = Path(paths.codex_home)
    assert directory.resolve().is_relative_to(root.resolve())
    runfiles.private_dir(directory)
    before = None
    try:
        before = credentials.auth_copy(
            account_home / ".codex" / "auth.json", directory / "auth.json"
        )
        yield paths
    finally:
        prepared = Prepared(
            paths,
            credentials.Delivery({}, None, claude_profile=None),
            before,
        )
        reason = finish_auth(dataclasses.replace(run, home=account_home), prepared)
        assert reason is None, reason
        assert not list(root.rglob("auth.json"))


@pytest.mark.parametrize("failure", [False, True])
@pytest.mark.parametrize("account_id", [None, "fixture-account"])
def test_live_codex_auth_refresh_is_written_back_and_removed(
    tmp_path: Path,
    failure: bool,
    account_id: str | None,
) -> None:
    root = tmp_path / "probe"
    run = make_run(root)
    account = tmp_path / "account"
    source = account / ".codex/auth.json"
    source.parent.mkdir(parents=True)
    # Codex 0.164.0 TokenData serializes OAuth provenance as a nested object:
    # https://github.com/openai/codex/blob/rust-v0.164.0/codex-rs/login/src/token_data.rs
    tokens = {
        "id_token": "fixture-id",
        "access_token": "fixture-access",
        "refresh_token": "fixture-before",
        "oauth_provenance": {
            "issuer": "https://auth.openai.com",
            "client_id": "fixture-client",
        },
        "login_owner_id": "fixture-owner",
        "account_id": account_id,
    }
    before = json.dumps({"tokens": tokens})
    after = json.dumps({"tokens": tokens | {"refresh_token": "fixture-after"}})
    source.write_text(before)
    paths = dataclasses.replace(planned_paths(run), codex_home=str(root / "codex"))

    def probe() -> None:
        with _codex_auth(run, paths, account, root):
            directory = Path(paths.codex_home)
            assert stat.S_IMODE(directory.stat().st_mode) == 0o700
            assert (directory / "auth.json").read_text() == before
            (directory / "auth.json").write_text(after)
            if failure:
                message = "fixture probe failed"
                raise RuntimeError(message)

    if failure:
        with pytest.raises(RuntimeError, match="fixture probe failed"):
            probe()
    else:
        probe()
    assert source.read_text() == after
    assert not list(root.rglob("auth.json"))
    assert not Path(paths.codex_home).exists()
