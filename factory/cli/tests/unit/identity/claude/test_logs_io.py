# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for identity claude logs."""

import json
import os
import time
from datetime import UTC, datetime
from pathlib import Path
lazy from types import SimpleNamespace

import pytest

from tbhbdev.identity import attribution, records, sessions
from tbhbdev.identity.claude import logs as claude_logs
from tbhbdev.identity.claude import matching as claude_matching
from tbhbdev.testing.builders.identity import (
    EARLIER_TS,
    HAIKU,
    OPUS,
    SESSION_HASH,
    SONNET,
)
from tbhbdev.testing.fixtures.identity import (
    git_commit,
    needs_prek,
    record,
    run_git,
    stage,
    stdin_fixture,
    trailers,
    write_transcript,
)
lazy from tbhbdev.support.json import JSON


def test_transcript_model_reads_the_last_real_model(tmp_path: Path) -> None:
    path = write_transcript(
        tmp_path / "t.jsonl",
        {"type": "user", "message": {"content": "x"}},
        {"type": "assistant", "message": {"model": "claude-sonnet-5-5"}},
        {"type": "assistant", "message": {"model": "<synthetic>"}},
        {"type": "assistant", "message": {"model": ""}},
        {"type": "assistant", "message": "not an object"},
        {"type": "system"},
    )
    with path.open("a", encoding="utf-8") as handle:
        handle.write("not json\n")
    assert claude_logs.transcript_model(str(path)) == "claude-sonnet-5-5"
    assert claude_logs.transcript_model(str(tmp_path / "missing")) is None
    assert claude_logs.transcript_model(None) is None
    assert claude_logs.transcript_model(3) is None
    only = write_transcript(tmp_path / "o.jsonl", {"message": {"model": "<x>"}})
    assert claude_logs.transcript_model(str(only)) is None


def test_transcript_model_only_reads_the_tail(tmp_path: Path) -> None:
    path = write_transcript(tmp_path / "t.jsonl", {"message": {"model": "old"}})
    assert claude_logs.transcript_model(str(path)) == "old"
    path.write_text(
        json.dumps({"message": {"model": "old"}})
        + "\n"
        + "x" * claude_logs.CLAUDE_TAIL
        + "\n",
        encoding="utf-8",
    )
    assert claude_logs.transcript_model(str(path)) is None


def test_transcript_entry_reads_the_last_real_reply_and_its_time(
    tmp_path: Path,
    claude: SimpleNamespace,
) -> None:
    path = write_transcript(
        tmp_path / "t.jsonl",
        claude.reply(OPUS, "2026-11-06T09:00:00Z"),
        claude.reply(SONNET),
        claude.reply("<synthetic>", "2026-11-06T11:00:00Z"),
        {"type": "system", "timestamp": "2026-11-06T12:00:00Z"},
    )
    assert claude_logs.transcript_entry(str(path)) == (SONNET, EARLIER_TS)
    no_time = write_transcript(tmp_path / "u.jsonl", claude.reply(OPUS, None))
    assert claude_logs.transcript_entry(str(no_time)) == (OPUS, 0.0)
    assert claude_logs.transcript_entry(str(tmp_path / "missing")) is None
    assert claude_logs.transcript_entry(None) is None
    assert claude_logs.transcript_entry("a\0b") is None
    empty = write_transcript(tmp_path / "e.jsonl", {"type": "user"})
    assert claude_logs.transcript_entry(str(empty)) is None


def test_main_model_order(tmp_path: Path, claude: SimpleNamespace) -> None:
    transcript = str(write_transcript(tmp_path / "t.jsonl", claude.reply(OPUS)))
    switch: JSON = {"switch_model": SONNET, "switch_at": EARLIER_TS + 1}
    # The newer of the switch and the transcript's last reply.
    assert claude_logs.main_model({"transcript": transcript, **switch}) == SONNET
    older = {"switch_model": SONNET, "switch_at": EARLIER_TS - 1}
    assert claude_logs.main_model({"transcript": transcript, **older}) == OPUS
    tie = {"switch_model": SONNET, "switch_at": EARLIER_TS}
    assert claude_logs.main_model({"transcript": transcript, **tie}) == OPUS
    # A switch without a usable time doesn't count.
    assert (
        claude_logs.main_model({"transcript": transcript, "switch_model": SONNET})
        == OPUS
    )
    int_time = {"switch_model": SONNET, "switch_at": 1}
    assert claude_logs.main_model({"transcript": transcript, **int_time}) == OPUS
    # A reply without a readable time is older than any switch.
    bare = str(write_transcript(tmp_path / "b.jsonl", claude.reply(OPUS, None)))
    assert claude_logs.main_model({"transcript": bare, **switch}) == SONNET
    # Only a switch, then the transcript, then what hooks recorded.
    assert claude_logs.main_model(switch) == SONNET
    assert claude_logs.main_model({"transcript": transcript, "model": HAIKU}) == OPUS
    gone = str(tmp_path / "gone.jsonl")
    hooks: JSON = {"transcript": gone, "model": HAIKU, "payload_model": SONNET}
    assert claude_logs.main_model(hooks) == HAIKU
    assert (
        claude_logs.main_model({"transcript": gone, "payload_model": SONNET}) == SONNET
    )
    assert claude_logs.main_model({"transcript": gone}) is None
    assert claude_logs.main_model({}) is None


def finished(stop: str | None = "end_turn") -> JSON:
    return {"type": "assistant", "message": {"model": HAIKU, "stop_reason": stop}}


@pytest.mark.usefixtures("repo")
def test_a_running_subagent_refuses_a_commit_without_hook_records(
    tmp_path: Path, claude: SimpleNamespace
) -> None:
    config = tmp_path / "config"
    project = config / "projects" / "example-project"
    write_transcript(project / "session-raw.jsonl", claude.reply(SONNET))
    env = {**claude.COMMIT_ENV, "CLAUDE_CONFIG_DIR": str(config)}
    folder = project / "session-raw" / "subagents"
    now = time.time()
    # No subagent, then only finished ones: the main model is right.
    assert not claude_logs.subagent_running("session-raw", env, now)
    done = write_transcript(folder / "agent-a.jsonl", {"type": "user"}, finished())
    write_transcript(folder / "agent-b.jsonl", {"type": "api-request"})
    assert not claude_logs.subagent_running("session-raw", env, now)
    assert attribution.committer_identity(env, []) is not None
    # An old unfinished transcript is abandoned work, not a running agent.
    stale = write_transcript(folder / "agent-c.jsonl", {"type": "user"})
    os.utime(stale, (now - claude_matching.CMD_WINDOW - 1,) * 2)
    assert not claude_logs.subagent_running("session-raw", env, now)
    # A recent transcript that doesn't end its turn means a subagent is working.
    unfinished: tuple[JSON, ...] = (finished("tool_use"), {"type": "user"})
    for last in unfinished:
        write_transcript(done, last)
        assert claude_logs.subagent_running("session-raw", env, now)
        with pytest.raises(records.AttributionError, match="subagent of this session"):
            attribution.committer_identity(env, [])
    # A subagent the user stopped isn't running, though its transcript ends mid-turn.
    write_transcript(done, finished("tool_use"))
    meta = folder / "agent-a.meta.json"
    meta.write_text(json.dumps({"stoppedByUser": True}))
    assert not claude_logs.subagent_running("session-raw", env, now)
    assert attribution.committer_identity(env, []) is not None
    for text in ('{"stoppedByUser": false}', "[]", "not json"):
        meta.write_text(text)
        assert claude_logs.subagent_running("session-raw", env, now)
    meta.unlink()
    write_transcript(done, finished())
    # A dangling link is skipped; a transcript that can't be read counts as unfinished.
    (folder / "agent-e.jsonl").symlink_to(folder / "gone")
    assert not claude_logs.subagent_running("session-raw", env, now)
    unreadable = folder / "agent-d.jsonl"
    unreadable.mkdir()
    assert claude_logs.subagent_running("session-raw", env, now)
    unreadable.rmdir()
    # An ID with glob characters or separators matches nothing.
    assert not claude_logs.subagent_running("*", env, now)
    assert claude_logs.session_model("../session-raw", env) is None


DATA = Path(__file__).resolve().parents[1] / "testdata"


def main_hook(repo: Path, event: str, transcript: Path, **kw: object) -> JSON:
    """A main-agent hook payload without a model, as Claude Code sends."""
    return stdin_fixture(
        DATA,
        "claude-pretooluse-bash-main.json",
        cwd=str(repo),
        transcript_path=str(transcript),
        hook_event_name=event,
        **kw,
    )


@needs_prek
def test_e2e_a_headless_first_turn_commit_gets_the_transcript_model(
    wired: Path,
    claude: SimpleNamespace,
) -> None:
    transcript = wired.parent / "session.jsonl"
    write_transcript(transcript, {"type": "user", "message": {"content": "go"}})
    for event in ("SessionStart", "UserPromptSubmit", "PreToolUse"):
        record(wired, "claude", main_hook(wired, event, transcript), claude.E2E)
    assert "model" not in sessions.load_record(SESSION_HASH, wired)
    # The reply that runs the Bash call lands before its git hooks run.
    with transcript.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(claude.reply(OPUS)) + "\n")
    stage(wired, "a.txt")
    done = git_commit(wired, "feat: a", claude.E2E)
    assert done.returncode == 0, done.stderr
    (line,) = trailers(wired)
    assert f";model=anthropic:{OPUS};" in line


def switch_then_turn(wired: Path, transcript: Path, claude: SimpleNamespace) -> None:
    """The measured /model sequence: a switch, then a turn the transcript trails."""
    write_transcript(transcript, claude.reply(OPUS))
    record(wired, "claude", main_hook(wired, "SessionStart", transcript), claude.E2E)
    for event in ("PreModelSwitch", "PostModelSwitch"):
        data = main_hook(wired, event, transcript, from_model=OPUS, to_model=SONNET)
        record(wired, "claude", data, claude.E2E)
    for event in ("SessionStart", "UserPromptSubmit", "PreToolUse", "PostToolUse"):
        record(wired, "claude", main_hook(wired, event, transcript), claude.E2E)


@needs_prek
def test_e2e_a_commit_after_a_model_switch_gets_the_new_model(
    wired: Path, claude: SimpleNamespace
) -> None:
    transcript = wired.parent / "session.jsonl"
    switch_then_turn(wired, transcript, claude)
    assert claude_logs.transcript_model(str(transcript)) == OPUS
    stage(wired, "a.txt")
    done = git_commit(wired, "feat: a", claude.E2E)
    assert done.returncode == 0, done.stderr
    (line,) = trailers(wired)
    assert f";model=anthropic:{SONNET};" in line


@needs_prek
def test_e2e_a_reply_newer_than_the_switch_wins(
    wired: Path, claude: SimpleNamespace
) -> None:
    transcript = wired.parent / "session.jsonl"
    switch_then_turn(wired, transcript, claude)
    later = datetime.fromtimestamp(time.time() + 60, UTC).isoformat()
    with transcript.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(claude.reply(HAIKU, later)) + "\n")
    stage(wired, "a.txt")
    done = git_commit(wired, "feat: a", claude.E2E)
    assert done.returncode == 0, done.stderr
    (line,) = trailers(wired)
    assert f";model=anthropic:{HAIKU};" in line


@needs_prek
def test_e2e_a_commit_without_any_model_fails(
    wired: Path, claude: SimpleNamespace
) -> None:
    transcript = wired.parent / "session.jsonl"
    write_transcript(transcript, {"type": "user", "message": {"content": "go"}})
    record(wired, "claude", main_hook(wired, "SessionStart", transcript), claude.E2E)
    stage(wired, "a.txt")
    done = git_commit(wired, "feat: a", claude.E2E)
    assert done.returncode != 0
    assert ": model required" in done.stderr
    assert run_git(wired, "log", "-1", "--format=%s") == "init\n"
