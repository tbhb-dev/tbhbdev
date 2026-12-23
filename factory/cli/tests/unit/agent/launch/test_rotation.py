"""Unit tests for profile-driven model, harness, effort, and account rotation."""

import argparse
import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent.launch import rotation
from tbhbdev.agent.model import Harness, Invalid, Profile
from tbhbdev.config import model as cm
from tbhbdev.testing.builders.agent import settings

if TYPE_CHECKING:
    from pathlib import Path

AFTER = 1798077660.0
SRCS = tuple(cm.ClaudeProfile(n, f"e/{n}/t") for n in ("primary", "admin", "secondary"))


def _a(**kw: str | None) -> argparse.Namespace:
    d: dict[str, str | None] = {
        "profile": "build",
        "harness": None,
        "model": None,
        "effort": None,
        "claude_profile": None,
        "reason": None,
    }
    return argparse.Namespace(**(d | kw))


def _p(name: str) -> cm.LaunchProfile:
    return next(p for p in cm.DEFAULT_LAUNCH_PROFILES if p.name == name)


def test_exec_profiles_and_lru_rotation() -> None:
    cfg = settings()
    for n in cm.LAUNCH_PROFILE_NAMES:
        exp = Profile.REVIEW if n.endswith("-review") else Profile.BUILD
        assert rotation.exec_profile_for(cfg, n) is exp
    assert rotation.exec_profile_for(cfg, "review") is Profile.REVIEW
    assert rotation.exec_profile_for(cfg, "scratch") is Profile.SCRATCH
    with pytest.raises(Invalid, match="unknown profile"):
        rotation.exec_profile_for(cfg, "missing")
    build, st, got = _p("build"), {}, []
    for i in range(6):
        now = AFTER - 10 + i
        c = rotation.choose(build, st, claude_sources=SRCS, args=_a(), now=now)
        got.append((c.harness, c.claude_profile))
        assert c.provider is not None
        assert (c.effort, c.overrides) == ("high", ())
        st.setdefault("profile:build", {})[c.provider] = now
        if c.claude_profile:
            st.setdefault("claude_accounts", {})[c.claude_profile] = now
    assert got == [
        (Harness.CLAUDE, "primary"),
        (Harness.CODEX, None),
        (Harness.AGY, None),
        (Harness.CLAUDE, "admin"),
        (Harness.CODEX, None),
        (Harness.AGY, None),
    ]
    later = rotation.choose(build, st, claude_sources=SRCS, args=_a(), now=AFTER)
    assert (later.claude_profile, later.reason) == ("secondary", "profile build")
    ss = {"claude_accounts": {"primary": 99.0, "admin": 1.0, "secondary": 1.0}}
    for n in ("security", "security-review", "security-build"):
        c = rotation.choose(_p(n), ss, claude_sources=SRCS, args=_a(), now=AFTER)
        assert (c.harness, c.claude_profile) == (Harness.CLAUDE, "primary")


def test_overrides_errors_and_persistence(isolated_home: Path) -> None:
    assert isolated_home.is_dir()
    b, s = _p("build"), _p("security")
    m = rotation.choose(
        b,
        {},
        claude_sources=SRCS,
        args=_a(model="claude-x", effort="low", claude_profile="admin"),
        now=AFTER - 1,
    )
    assert (m.harness, m.effort, m.overrides) == (
        Harness.CLAUDE,
        "low",
        ("model", "effort", "claude_source"),
    )
    ha = rotation.choose(b, {}, claude_sources=SRCS, args=_a(harness="agy"), now=AFTER)
    assert (ha.harness, ha.model, ha.overrides) == (
        Harness.AGY,
        "gemini-helium-high",
        ("harness",),
    )
    ca = rotation.choose(
        b,
        {},
        claude_sources=SRCS,
        args=_a(claude_profile="admin"),
        now=AFTER,
    )
    assert (ca.harness, ca.claude_profile) == (Harness.CLAUDE, "admin")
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
    leg = rotation.select(cfg, "review", _a(model="claude-x", effort="low"))
    rotation.apply(tgt, Profile.REVIEW, leg)
    assert (tgt.profile, tgt.harness, tgt.model) == ("review", "claude", "claude-x")
