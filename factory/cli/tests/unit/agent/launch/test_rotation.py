"""Unit tests for profile-driven model, harness, effort, and account rotation."""

import argparse
import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent.launch import command, rotation
from tbhbdev.agent.launch.decisions.metadata import Run
from tbhbdev.agent.model import Harness, Invalid, Profile
from tbhbdev.config import model as cm
from tbhbdev.testing.builders.agent import LINUX, settings
from tbhbdev.testing.builders.driver_run import BUILD

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

AFTER = 1798077660.0
SRCS = tuple(cm.ClaudeProfile(n, f"e/{n}/t") for n in ("primary", "admin", "secondary"))


def _a(**kw: str | None) -> argparse.Namespace:
    d: dict[str, str | None] = {"profile": "build", "harness": None, "model": None}
    return argparse.Namespace(
        **(d | {"effort": None, "claude_profile": None, "reason": None} | kw)
    )


def _p(name: str) -> cm.LaunchProfile:
    return next(p for p in cm.DEFAULT_LAUNCH_PROFILES if p.name == name)


def test_exec_profiles_and_lru_rotation() -> None:
    cfg = settings()
    for n in cm.LAUNCH_PROFILE_NAMES:
        assert rotation.exec_profile_for(cfg, n) is (
            Profile.REVIEW if n.endswith("-review") else Profile.BUILD
        )
    assert rotation.exec_profile_for(cfg, "review") is Profile.REVIEW
    assert rotation.exec_profile_for(cfg, "scratch") is Profile.SCRATCH
    with pytest.raises(Invalid, match="unknown profile"):
        rotation.exec_profile_for(cfg, "missing")
    build = _p("build")
    st: dict[str, dict[str, float]] = {}
    got: list[tuple[Harness, str | None]] = []
    for i in range(6):
        now = AFTER - 10 + i
        c = rotation.choose(build, st, claude_sources=SRCS, args=_a(), now=now)
        got.append((c.harness, c.claude_profile))
        assert c.provider is not None
        assert (c.effort, c.overrides) == ("high", ())
        st.setdefault("profile:build", {})[c.provider] = now
        if c.claude_profile:
            st.setdefault("claude_accounts", {})[c.claude_profile] = now
    cl, cx, ag = Harness.CLAUDE, Harness.CODEX, Harness.AGY
    assert got == [
        (cl, "primary"),
        (cx, None),
        (ag, None),
        (cl, "admin"),
        (cx, None),
        (ag, None),
    ]
    later = rotation.choose(build, st, claude_sources=SRCS, args=_a(), now=AFTER)
    assert (later.claude_profile, later.reason) == ("secondary", "profile build")
    ss = {"claude_accounts": {"primary": 99.0, "admin": 1.0, "secondary": 1.0}}
    for n in ("security", "security-review", "security-build"):
        c = rotation.choose(_p(n), ss, claude_sources=SRCS, args=_a(), now=AFTER)
        assert (c.harness, c.claude_profile) == (cl, "primary")


def test_overrides_errors_and_persistence(isolated_home: Path) -> None:
    assert isolated_home.is_dir()
    b, s = _p("build"), _p("security")
    m = rotation.choose(
        b,
        {},
        claude_sources=SRCS,
        args=_a(model="claude-x", effort="low", claude_profile="admin"),
        now=AFTER,
    )
    assert (m.harness, m.effort, m.overrides) == (
        Harness.CLAUDE,
        "low",
        ("model", "effort", "claude_source"),
    )
    assert (
        rotation.choose(
            b, {}, claude_sources=SRCS, args=_a(harness="agy"), now=AFTER
        ).model
        == "gemini-helium-high"
    )
    assert (
        rotation.choose(
            b, {}, claude_sources=SRCS, args=_a(claude_profile="admin"), now=AFTER
        ).claude_profile
        == "admin"
    )
    with pytest.raises(Invalid, match="no codex model"):
        rotation.choose(s, {}, claude_sources=SRCS, args=_a(harness="codex"), now=AFTER)
    with pytest.raises(Invalid, match="no Claude capacity source"):
        rotation.choose(s, {}, claude_sources=SRCS[1:], args=_a(), now=AFTER)
    cfg = settings()
    assert rotation.select(cfg, "build", _a()).harness is Harness.CLAUDE
    assert rotation.select(cfg, "build", _a()).harness is Harness.CODEX
    assert "profile:build" in json.loads(rotation.state_path().read_text())
    with pytest.raises(Invalid, match="--model and --effort are required"):
        rotation.select(cfg, "review", _a())
    tgt = _a()
    rotation.apply(
        tgt,
        Profile.REVIEW,
        rotation.select(cfg, "review", _a(model="claude-x", effort="low")),
    )
    assert (tgt.profile, tgt.harness, tgt.model) == ("review", "claude", "claude-x")


def testprepare_run_rotates_and_records_profile(
    isolated_home: Path, mocker: MockerFixture
) -> None:
    assert isolated_home.is_dir()
    base = [
        "--host",
        LINUX.name,
        "--repo",
        "o/r",
        "--profile",
        "build",
        "r1",
        "brief.md",
    ]
    args = command.build_parser("p").parse_args(base)
    fake = Run("r1", LINUX, BUILD, "today", "owner")
    mocker.patch.object(command.driver_launch, "prepare", return_value=fake)
    run = command.prepare_run(settings(), args)
    assert (run.launch_profile, run.overrides) == ("build", ())
    assert (args.harness, args.model) == ("claude", "claude-sonnet-5-6")
    args2 = command.build_parser("p").parse_args(base)
    command.prepare_run(settings(), args2)
    assert (args2.harness, args2.model) == ("codex", "gpt-6.2-sol")
