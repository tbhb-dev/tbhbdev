# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for identity codex attribution."""

lazy from pathlib import Path
lazy from types import SimpleNamespace

from tbhbdev.identity import attribution, models, records


def test_codex_committer(tmp_path: Path, codex: SimpleNamespace) -> None:
    home = tmp_path / "codex"
    env = {
        "CODEX_HOME": str(home),
        "CODEX_SESSION_ID": codex.ROOT_THREAD,
        "CODEX_THREAD_ID": codex.CHILD_THREAD,
        "CODEX_VERSION": "0.99.0",
    }
    codex.write_rollout(
        home,
        codex.ROOT_THREAD,
        [
            codex.meta(id=codex.ROOT_THREAD, source="exec"),
            codex.turn("gpt-5.6-sol", "high"),
        ],
    )
    codex.write_rollout(
        home,
        codex.CHILD_THREAD,
        [
            codex.meta(id=codex.CHILD_THREAD, session_id=codex.ROOT_THREAD),
            codex.turn("gpt-5.6-luna", "low"),
        ],
    )
    got = attribution.committer_identity(env)
    assert got is not None
    assert got.key == models.CODEX
    assert got.ident == models.Ident(
        records.sha256_64(codex.ROOT_THREAD),
        "codex:0.99.0",
        records.sha256_64(codex.CHILD_THREAD),
        "openai:gpt-5.6-luna",
        "low",
        None,
    )
    assert got.root_ident == models.Ident(
        records.sha256_64(codex.ROOT_THREAD),
        "codex:0.99.0",
        None,
        "openai:gpt-5.6-sol",
        "high",
        "exec",
    )
    solo = attribution.committer_identity(
        {k: v for k, v in env.items() if k != "CODEX_THREAD_ID"}
    )
    assert solo is not None
    assert solo.ident == solo.root_ident == got.root_ident


def test_codex_committer_without_rollouts(
    tmp_path: Path, codex: SimpleNamespace
) -> None:
    env = {
        "CODEX_HOME": str(tmp_path),
        "CODEX_SESSION_ID": codex.ROOT_THREAD,
        "CODEX_THREAD_ID": "",
    }
    got = attribution.committer_identity(env)
    assert got is not None
    assert got.ident == models.Ident(records.sha256_64(codex.ROOT_THREAD), "codex")


def test_codex_committer_pins_the_thread_ids(
    tmp_path: Path, codex: SimpleNamespace
) -> None:
    home = tmp_path / "codex"
    env = {
        "CODEX_HOME": str(home),
        "CODEX_SESSION_ID": codex.ROOT_THREAD,
        "CODEX_THREAD_ID": codex.CHILD_THREAD,
    }
    got = attribution.committer_identity(env)
    assert got is not None
    assert got.ident.subagent == records.sha256_64(codex.CHILD_THREAD)
    assert got.root_ident.subagent is None
    # Rollout metadata naming some other thread never overrides the env.
    stray = "01a19ebf-0000-7000-8000-000000000000"
    codex.write_rollout(home, codex.ROOT_THREAD, [codex.meta(id=stray)])
    codex.write_rollout(home, codex.CHILD_THREAD, [codex.meta(id=stray)])
    again = attribution.committer_identity(env)
    assert again is not None
    assert again.ident.subagent == records.sha256_64(codex.CHILD_THREAD)
    assert again.root_ident.subagent is None
