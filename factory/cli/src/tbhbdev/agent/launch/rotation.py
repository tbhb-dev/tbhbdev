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

    from tbhbdev.config.model import ClaudeProfile, LaunchProfile, Settings

_LEGACY = {"review": Profile.REVIEW, "scratch": Profile.SCRATCH}


@dataclass(frozen=True)
class Selection:
    """Resolved launch choices and the fields supplied by hand."""

    harness: Harness
    model: str
    effort: str
    claude_profile: str | None
    provider: str | None
    overrides: tuple[str, ...]
    reason: str | None


def state_path() -> Path:
    """Shared local rotation file beside the agent-runs directory."""
    return metadata.directory().parent / "launch-rotation.json"


def _find_profile(
    profiles: tuple[LaunchProfile, ...], name: str
) -> LaunchProfile | None:
    return next((p for p in profiles if p.name == name), None)


def exec_profile_for(settings: Settings, name: str) -> Profile:
    """Map a CLI `--profile` name to its underlying execution profile."""
    if name in _LEGACY:
        return _LEGACY[name]
    entry = _find_profile(settings.launch_profiles, name)
    if entry is None:
        msg = f"unknown profile {name!r}"
        raise Invalid(msg)
    return entry.exec_profile


def _infer_harness(model: str) -> Harness:
    return Harness.CLAUDE if model.startswith("claude-") else Harness.CODEX


def _overrides(args: argparse.Namespace) -> tuple[str, ...]:
    vals = {"harness": args.harness, "model": args.model}
    vals |= {"effort": args.effort, "claude_source": args.claude_profile}
    return tuple(k for k, v in vals.items() if v is not None)


def _pick_claude(
    prof: LaunchProfile,
    spent: dict[str, float],
    srcs: tuple[ClaudeProfile, ...],
    now: float,
) -> str:
    names = list(prof.claude_accounts)
    if prof.claude_delayed_account and now >= prof.claude_delayed_account[1]:
        names.append(prof.claude_delayed_account[0])
    avail = [f.name for n in names if (f := config.find_profile(srcs, n))]
    if not avail:
        msg = f"no Claude capacity source configured for {prof.name!r}"
        raise Invalid(msg)
    return min(avail, key=lambda n: (spent.get(n.lower(), 0.0), avail.index(n)))


def choose(
    prof: LaunchProfile,
    state: dict[str, dict[str, float]],
    *,
    claude_sources: tuple[ClaudeProfile, ...],
    args: argparse.Namespace,
    now: float,
) -> Selection:
    """Select harness, model, effort, and Claude source from PROF and STATE."""
    overrides = _overrides(args)
    by_h = {h: (p, m) for p, h, m in prof.models}
    h_in = None if args.harness is None else Harness(args.harness)
    if args.model is not None:
        h = h_in if h_in is not None else _infer_harness(args.model)
        prov, model = by_h[h][0] if h in by_h else None, args.model
    elif h_in is not None or args.claude_profile is not None:
        h = h_in if h_in is not None else Harness.CLAUDE
        if h not in by_h:
            msg = f"profile {prof.name!r} has no {h.value} model"
            raise Invalid(msg)
        prov, model = by_h[h]
    else:
        used = state.get(f"profile:{prof.name}", {})
        prov, h, model = min(
            prof.models, key=lambda e: (used.get(e[0], 0.0), prof.models.index(e))
        )
    effort = args.effort if args.effort is not None else prof.effort
    cl = args.claude_profile
    if h is Harness.CLAUDE and cl is None:
        cl = _pick_claude(prof, state.get("claude_accounts", {}), claude_sources, now)
    why = (
        f"profile {prof.name}"
        if h is Harness.CLAUDE and args.reason is None and "model" not in overrides
        else args.reason
    )
    return Selection(h, model, effort, cl, prov, overrides, why)


def select(settings: Settings, name: str, args: argparse.Namespace) -> Selection:
    """Resolve and persist rotation state for NAME under a shared lock."""
    entry = _find_profile(settings.launch_profiles, name)
    if entry is None:
        if args.model is None or args.effort is None:
            msg = f"--model and --effort are required for {name!r}"
            raise Invalid(msg)
        h = Harness(args.harness) if args.harness else _infer_harness(args.model)
        return Selection(
            h,
            args.model,
            args.effort,
            args.claude_profile,
            None,
            _overrides(args),
            args.reason,
        )
    path = state_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = path.parent / "launch-rotation.lock"
    with locks.locked_path(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600):
        raw = support_files.read_text(path)
        state = cast(
            "dict[str, dict[str, float]]",
            json.loads(raw) if raw and raw.strip() else {},
        )
        now = time.time()
        c = choose(
            entry, state, claude_sources=settings.claude.profiles, args=args, now=now
        )
        if c.provider is not None:
            state.setdefault(f"profile:{entry.name}", {})[c.provider] = now
        if c.harness is Harness.CLAUDE and c.claude_profile is not None:
            state.setdefault("claude_accounts", {})[c.claude_profile.lower()] = now
        support_files.write_atomic(path, json.dumps(state, sort_keys=True) + "\n")
    return c


def apply(args: argparse.Namespace, exec_profile: Profile, sel: Selection) -> None:
    """Copy resolved choices onto ARGS for downstream launch preparation."""
    args.profile, args.harness = exec_profile.value, sel.harness.value
    args.model, args.effort = sel.model, sel.effort
    args.claude_profile, args.reason = sel.claude_profile, sel.reason
