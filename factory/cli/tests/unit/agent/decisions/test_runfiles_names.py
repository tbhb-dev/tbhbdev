"""Shared run file names and source independence."""

import re
from pathlib import Path

from tbhbdev.agent.decisions import runfiles_names as files


def test_file_names() -> None:
    assert files.DIRECTORY == "tbhbdev/agent-runs"
    assert files.PROVIDER_USAGE == ".provider-usage.json"
    assert files.SUFFIXES == (
        ".request.json",
        ".prompt",
        ".schema.json",
        ".designs.json",
        ".pgid",
        ".launched",
        ".phase",
        ".out",
        ".out.final",
        ".plan.out",
        ".plans",
        ".report",
        ".log",
        ".build",
        ".cli.tar",
        ".scan.toml",
        ".cli",
        ".branch",
        ".pr",
        ".publication",
        ".exit_producer",
        ".terminal.json",
        ".provider-usage.json",
        ".review",
        ".review.sent",
        ".afakt.json",
        ".base",
        ".fetched_bases",
        ".head",
        ".keep",
        ".stop",
        ".exit_code.pending",
        ".rc.pending",
        ".exit_code.fallback",
        ".rc.fallback",
        ".exit_code",
        ".rc",
        ".audit.json",
        ".commands.jsonl",
        ".run.lock",
        ".owner",
    )


def test_source_and_fixtures_are_independent() -> None:
    root = Path(__file__).resolve().parents[4]
    paths = [
        *(root / "src/tbhbdev/agent").rglob("*.py"),
        root / "src/tbhbdev/testing/builders/agent.py",
        root / "src/tbhbdev/testing/builders/agent_driver.py",
    ]
    forbidden = re.compile(r"peer-(?:agent|run)\.sh|run.book|PEER_")
    for path in paths:
        assert forbidden.search(path.read_text()) is None, str(path)


def test_runfile_suffixes_cover_run_host_1a222fa() -> None:
    # 1a222fa: run_host.run_harness, _execute, finish and main,
    # RunFiles.receive and process_group.record/unknown write these run files.
    written = (
        ".request.json",
        ".prompt",
        ".schema.json",
        ".pgid",
        ".launched",
        ".phase",
        ".out",
        ".out.final",
        ".plan.out",
        ".plans",
        ".report",
        ".log",
        ".exit_code",
        ".run.lock",
        ".audit.json",
    )
    assert set(written) <= set(files.SUFFIXES)
