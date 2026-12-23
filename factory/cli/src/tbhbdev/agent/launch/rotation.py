"""Choose a run's provider, model, effort, and Claude account from its profile."""

import json
import os
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from tbhbdev.agent import metadata
from tbhbdev.agent.model import Harness, Invalid, Profile
from tbhbdev.config import agent as config
from tbhbdev.support import files as support_files
from tbhbdev.support import locks

if TYPE_CHECKING:
    import argparse
    from pathlib import Path

    from tbhbdev.config.model import (
        ClaudeProfile,
        LaunchProfile,
        ProfileModel,
        Settings,
    )

_LEGACY_PROFILES = {"review": Profile.REVIEW, "scratch": Profile.SCRATCH}
_CLAUDE_PREFIX = "claude-"
_STATE_FILE = "launch-rotation.json"
_LOCK_FILE = "launch-rotation.lock"


@dataclass(frozen=True)
class Selection:
    """Resolved launch choices and the fields the caller supplied by hand."""

    harness: Harness
    model: str
    effort: str
    claude_profile: str | None
    provider: str | None
    overrides: tuple[str, ...]
    reason: str | None


def state_path() -> Path:
    """The shared local rotation record beside the agent-runs directory."""
    return metadata.directory().parent / _STATE_FILE


def exec_profile_for(settings: Settings, name: str) -> Profile:
    """Map a CLI `--profile` name to its underlying execution profile."""
    if name in _LEGACY_PROFILES:
        return _LEGACY_PROFILES[name]
    entry = config.find_launch_profile(settings.launch_profiles, name)
    if entry is None:
        message = f"unknown profile {name!r}"
        raise Invalid(message)
    return entry.exec_profile


def _manual_overrides(args: argparse.Namespace) -> tuple[str, ...]:
    pairs = (
        ("harness", args.harness),
        ("model", args.model),
        ("effort", args.effort),
        ("claude_source", args.claude_profile),
    )
    return tuple(name for name, value in pairs if value is not None)


def _model_for(
    profile: LaunchProfile,
    used: dict[str, float],
    harness_override: Harness | None,
    model_override: str | None,
    claude_override: str | None,
) -> tuple[Harness, str, str | None]:
    by_harness = {entry.harness: entry for entry in profile.models}
    if model_override is not None:
        harness = (
            harness_override
            if harness_override is not None
            else (
                Harness.CLAUDE
                if model_override.startswith(_CLAUDE_PREFIX)
                else Harness.CODEX
            )
        )
        matched = by_harness.get(harness)
        return harness, model_override, None if matched is None else matched.provider
    if harness_override is not None:
        matched = by_harness.get(harness_override)
        if matched is None:
            message = (
                f"profile {profile.name!r} has no model for harness "
                f"{harness_override.value!r}; pass --model"
            )
            raise Invalid(message)
        return matched.harness, matched.model, matched.provider
    if claude_override is not None:
        matched = by_harness.get(Harness.CLAUDE)
        if matched is None:
            message = f"profile {profile.name!r} has no Claude model"
            raise Invalid(message)
        return matched.harness, matched.model, matched.provider
    chosen: ProfileModel = min(
        profile.models,
        key=lambda item: (used.get(item.provider, 0.0), profile.models.index(item)),
    )
    return chosen.harness, chosen.model, chosen.provider


def _claude_account(
    profile: LaunchProfile,
    spent: dict[str, float],
    claude_sources: tuple[ClaudeProfile, ...],
    now: float,
) -> str:
    candidates = list(profile.claude_accounts)
    if profile.claude_delayed_account is not None:
        name, ready_at = profile.claude_delayed_account
        if now >= ready_at:
            candidates.append(name)
    available = [
        found.name
        for name in candidates
        if (found := config.find_profile(claude_sources, name)) is not None
    ]
    if not available:
        message = f"no Claude capacity source configured for profile {profile.name!r}"
        raise Invalid(message)
    return min(
        available,
        key=lambda name: (spent.get(name.lower(), 0.0), available.index(name)),
    )


def choose(
    profile: LaunchProfile,
    state: dict[str, dict[str, float]],
    *,
    claude_sources: tuple[ClaudeProfile, ...],
    args: argparse.Namespace,
    now: float,
) -> Selection:
    """Select harness, model, effort, and Claude source from PROFILE and STATE."""
    overrides = _manual_overrides(args)
    harness_override = None if args.harness is None else Harness(args.harness)
    used = state.get(f"profile:{profile.name}", {})
    harness, model, provider = _model_for(
        profile, used, harness_override, args.model, args.claude_profile
    )
    effort = args.effort if args.effort is not None else profile.effort
    claude_profile = args.claude_profile
    if harness is Harness.CLAUDE and claude_profile is None:
        claude_profile = _claude_account(
            profile, state.get("claude_accounts", {}), claude_sources, now
        )
    reason = args.reason
    if harness is Harness.CLAUDE and reason is None and "model" not in overrides:
        reason = f"profile {profile.name}"
    return Selection(
        harness=harness,
        model=model,
        effort=effort,
        claude_profile=claude_profile,
        provider=provider,
        overrides=overrides,
        reason=reason,
    )


def _load_state(path: Path) -> dict[str, dict[str, float]]:
    text = support_files.read_text(path)
    if text is None or not text.strip():
        return {}
    return cast("dict[str, dict[str, float]]", json.loads(text))


def select(
    settings: Settings, launch_profile: str, args: argparse.Namespace
) -> Selection:
    """Resolve and persist rotation state for LAUNCH_PROFILE under a shared lock."""
    entry = config.find_launch_profile(settings.launch_profiles, launch_profile)
    if entry is None:
        if args.model is None or args.effort is None:
            message = (
                f"--model and --effort are required for profile {launch_profile!r}"
            )
            raise Invalid(message)
        harness = (
            Harness(args.harness)
            if args.harness is not None
            else (
                Harness.CLAUDE
                if args.model.startswith(_CLAUDE_PREFIX)
                else Harness.CODEX
            )
        )
        return Selection(
            harness=harness,
            model=args.model,
            effort=args.effort,
            claude_profile=args.claude_profile,
            provider=None,
            overrides=_manual_overrides(args),
            reason=args.reason,
        )
    path = state_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = path.parent / _LOCK_FILE
    with locks.locked_path(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600):
        state = _load_state(path)
        now = time.time()
        chosen = choose(
            entry,
            state,
            claude_sources=settings.claude.profiles,
            args=args,
            now=now,
        )
        if chosen.provider is not None:
            state.setdefault(f"profile:{entry.name}", {})[chosen.provider] = now
        if chosen.harness is Harness.CLAUDE and chosen.claude_profile is not None:
            state.setdefault("claude_accounts", {})[chosen.claude_profile.lower()] = now
        support_files.write_atomic(
            path, json.dumps(state, indent=2, sort_keys=True) + "\n"
        )
    return chosen


def apply(
    args: argparse.Namespace, exec_profile: Profile, selection: Selection
) -> None:
    """Copy resolved choices onto ARGS for downstream launch preparation."""
    args.profile = exec_profile.value
    args.harness = selection.harness.value
    args.model = selection.model
    args.effort = selection.effort
    args.claude_profile = selection.claude_profile
    args.reason = selection.reason
