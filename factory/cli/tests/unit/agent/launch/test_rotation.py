"""Unit tests for profile-driven model, harness, effort, and account rotation."""

import argparse
import json
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent.launch import rotation
from tbhbdev.agent.model import Harness, Invalid, Profile
from tbhbdev.config import agent as config
from tbhbdev.config import model as config_model
from tbhbdev.testing.builders.agent import settings

if TYPE_CHECKING:
    from pathlib import Path

AFTER_SECONDARY = 1798077660.0
BEFORE_SECONDARY = AFTER_SECONDARY - 1.0


def _args(
    *,
    harness: str | None = None,
    model: str | None = None,
    effort: str | None = None,
    claude_profile: str | None = None,
    reason: str | None = None,
) -> argparse.Namespace:
    return argparse.Namespace(
        profile="build",
        harness=harness,
        model=model,
        effort=effort,
        claude_profile=claude_profile,
        reason=reason,
    )


def _three_claude_sources() -> tuple[config_model.ClaudeProfile, ...]:
    return (
        config_model.ClaudeProfile("primary", "e/p/t"),
        config_model.ClaudeProfile("admin", "e/a/t"),
        config_model.ClaudeProfile("secondary", "e/s/t"),
    )


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("build", Profile.BUILD),
        ("build-review", Profile.REVIEW),
        ("design", Profile.BUILD),
        ("design-review", Profile.REVIEW),
        ("plan", Profile.BUILD),
        ("plan-review", Profile.REVIEW),
        ("triage", Profile.BUILD),
        ("merge", Profile.BUILD),
        ("security", Profile.BUILD),
        ("security-review", Profile.REVIEW),
        ("security-build", Profile.BUILD),
        ("review", Profile.REVIEW),
        ("scratch", Profile.SCRATCH),
    ],
)
def test_exec_profile_for_maps_every_profile(name: str, expected: Profile) -> None:
    assert rotation.exec_profile_for(settings(), name) is expected


def test_exec_profile_for_rejects_unknown_name() -> None:
    with pytest.raises(Invalid, match="unknown profile 'missing'"):
        rotation.exec_profile_for(settings(), "missing")


def test_choose_rotates_providers_and_claude_accounts_lru() -> None:
    profile = config.find_launch_profile(config_model.DEFAULT_LAUNCH_PROFILES, "build")
    assert profile is not None
    sources = _three_claude_sources()
    state: dict[str, dict[str, float]] = {}

    picks = []
    for tick in range(6):
        now = BEFORE_SECONDARY - 100 + tick
        chosen = rotation.choose(
            profile, state, claude_sources=sources, args=_args(), now=now
        )
        picks.append(
            (chosen.harness, chosen.model, chosen.effort, chosen.claude_profile)
        )
        assert chosen.provider is not None
        assert chosen.overrides == ()
        state.setdefault("profile:build", {})[chosen.provider] = now
        if chosen.harness is Harness.CLAUDE and chosen.claude_profile is not None:
            state.setdefault("claude_accounts", {})[chosen.claude_profile.lower()] = now

    assert picks == [
        (Harness.CLAUDE, "claude-sonnet-5-6", "high", "primary"),
        (Harness.CODEX, "gpt-6.2-sol", "high", None),
        (Harness.AGY, "gemini-helium-high", "high", None),
        (Harness.CLAUDE, "claude-sonnet-5-6", "high", "admin"),
        (Harness.CODEX, "gpt-6.2-sol", "high", None),
        (Harness.AGY, "gemini-helium-high", "high", None),
    ]

    # Once secondary's start time arrives, it joins the Claude rotation.
    later = rotation.choose(
        profile,
        state,
        claude_sources=sources,
        args=_args(),
        now=AFTER_SECONDARY,
    )
    assert (later.harness, later.claude_profile, later.reason) == (
        Harness.CLAUDE,
        "secondary",
        "profile build",
    )


@pytest.mark.parametrize(
    ("name", "expected_model"),
    [
        ("security", "claude-opus-5-6"),
        ("security-review", "claude-opus-5-6"),
        ("security-build", "claude-sonnet-5-6"),
    ],
)
def test_security_profiles_stay_on_claude_primary(
    name: str, expected_model: str
) -> None:
    profile = config.find_launch_profile(config_model.DEFAULT_LAUNCH_PROFILES, name)
    assert profile is not None
    state = {"claude_accounts": {"primary": 999.0, "admin": 1.0, "secondary": 1.0}}
    chosen = rotation.choose(
        profile,
        state,
        claude_sources=_three_claude_sources(),
        args=_args(),
        now=AFTER_SECONDARY + 1000,
    )
    assert (chosen.harness, chosen.model, chosen.effort, chosen.claude_profile) == (
        Harness.CLAUDE,
        expected_model,
        "high",
        "primary",
    )


def test_manual_overrides_win_and_are_recorded() -> None:
    build = config.find_launch_profile(config_model.DEFAULT_LAUNCH_PROFILES, "build")
    assert build is not None
    sources = _three_claude_sources()

    by_model = rotation.choose(
        build,
        {},
        claude_sources=sources,
        args=_args(model="claude-custom", effort="medium", claude_profile="admin"),
        now=BEFORE_SECONDARY,
    )
    assert (by_model.harness, by_model.model, by_model.effort) == (
        Harness.CLAUDE,
        "claude-custom",
        "medium",
    )
    assert by_model.claude_profile == "admin"
    assert by_model.reason is None
    assert by_model.overrides == ("model", "effort", "claude_source")

    by_harness = rotation.choose(
        build,
        {},
        claude_sources=sources,
        args=_args(harness="agy"),
        now=BEFORE_SECONDARY,
    )
    assert (by_harness.harness, by_harness.model, by_harness.effort) == (
        Harness.AGY,
        "gemini-helium-high",
        "high",
    )
    assert by_harness.overrides == ("harness",)

    by_claude = rotation.choose(
        build,
        {},
        claude_sources=sources,
        args=_args(claude_profile="admin"),
        now=BEFORE_SECONDARY,
    )
    assert (by_claude.harness, by_claude.model, by_claude.claude_profile) == (
        Harness.CLAUDE,
        "claude-sonnet-5-6",
        "admin",
    )
    assert by_claude.overrides == ("claude_source",)


def test_choose_refuses_unavailable_harness_or_claude_source() -> None:
    security = config.find_launch_profile(
        config_model.DEFAULT_LAUNCH_PROFILES, "security"
    )
    assert security is not None
    with pytest.raises(Invalid, match="no model for harness 'codex'"):
        rotation.choose(
            security,
            {},
            claude_sources=_three_claude_sources(),
            args=_args(harness="codex"),
            now=BEFORE_SECONDARY,
        )
    no_primary = (config_model.ClaudeProfile("admin", "e/a/t"),)
    with pytest.raises(Invalid, match="no Claude capacity source configured"):
        rotation.choose(
            security,
            {},
            claude_sources=no_primary,
            args=_args(),
            now=BEFORE_SECONDARY,
        )
    codex_only = replace(
        security,
        models=(config_model.ProfileModel("openai", Harness.CODEX, "gpt-6.2-sol"),),
    )
    with pytest.raises(Invalid, match="has no Claude model"):
        rotation.choose(
            codex_only,
            {},
            claude_sources=_three_claude_sources(),
            args=_args(claude_profile="primary"),
            now=BEFORE_SECONDARY,
        )


def test_select_persists_state_and_handles_legacy_profiles(
    isolated_home: Path,
) -> None:
    assert isolated_home.is_dir()
    base = settings()
    first = rotation.select(base, "build", _args())
    second = rotation.select(base, "build", _args())
    assert first.harness is Harness.CLAUDE
    assert second.harness is Harness.CODEX
    saved = json.loads(rotation.state_path().read_text())
    assert set(saved["profile:build"]) == {"claude", "openai"}
    assert "primary" in saved["claude_accounts"]

    with pytest.raises(Invalid, match="--model and --effort are required"):
        rotation.select(base, "review", _args())
    legacy = rotation.select(base, "review", _args(model="claude-x", effort="low"))
    assert (legacy.harness, legacy.model, legacy.effort) == (
        Harness.CLAUDE,
        "claude-x",
        "low",
    )
    assert legacy.overrides == ("model", "effort")
    target = _args()
    rotation.apply(target, Profile.REVIEW, legacy)
    assert (target.profile, target.harness, target.model, target.effort) == (
        "review",
        "claude",
        "claude-x",
        "low",
    )
