"""Choose a run's provider, model, effort, and Claude account from its profile."""

import json
import os
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, NoReturn, cast

from tbhbdev.agent import metadata
from tbhbdev.agent.model import Harness, Invalid, Profile
from tbhbdev.config import agent as config
from tbhbdev.support import files as support_files
from tbhbdev.support import locks

if TYPE_CHECKING:
    import argparse
    from collections.abc import Callable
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


def _fail(msg: str) -> NoReturn:
    raise Invalid(msg)


def _find(ps: tuple[LaunchProfile, ...], name: str) -> LaunchProfile | None:
    return next((p for p in ps if p.name == name), None)


def exec_profile_for(settings: Settings, name: str) -> Profile:
    """Map a CLI `--profile` name to its underlying execution profile."""
    if name in _LEGACY:
        return _LEGACY[name]
    entry = _find(settings.launch_profiles, name)
    if entry is None:
        _fail(f"unknown profile {name!r}")
    return entry.exec_profile


def _infer(m: str) -> Harness:
    return Harness.CLAUDE if m.startswith("claude-") else Harness.CODEX


def _ov(a: argparse.Namespace) -> tuple[str, ...]:
    pairs = (
        ("harness", a.harness),
        ("model", a.model),
        ("effort", a.effort),
        ("claude_source", a.claude_profile),
    )
    return tuple(k for k, v in pairs if v is not None)


def _check_pin(p: LaunchProfile, args: argparse.Namespace) -> None:
    if not p.pinned:
        return
    _, ph, pm = p.models[0]
    pa = p.claude_accounts[0]
    for flag, given, ok in (
        ("--harness", args.harness, ph.value),
        ("--model", args.model, pm),
        ("--claude-source", args.claude_profile, pa),
    ):
        if given is not None and given.lower() != ok.lower():
            msg = f"profile {p.name!r} is pinned to {ph.value}/{pm} on {pa}: {flag}"
            _fail(f"{msg} cannot be {given!r}")


def _pick_model(
    p: LaunchProfile, st: dict[str, dict[str, float]], args: argparse.Namespace
) -> tuple[str | None, Harness, str]:
    by_h = {h: (pr, m) for pr, h, m in p.models}
    h_in = None if args.harness is None else Harness(args.harness)
    if args.model is not None:
        h = h_in if h_in is not None else _infer(args.model)
        return (by_h[h][0] if h in by_h else None), h, args.model
    if h_in is not None or args.claude_profile is not None:
        h = h_in if h_in is not None else Harness.CLAUDE
        if h not in by_h:
            _fail(f"profile {p.name!r} has no {h.value} model")
        return by_h[h][0], h, by_h[h][1]
    u = st.get(f"profile:{p.name}", {})
    return min(p.models, key=lambda e: (u.get(e[0], 0.0), p.models.index(e)))


def _pick_account(
    p: LaunchProfile,
    st: dict[str, dict[str, float]],
    claude_sources: tuple[ClaudeProfile, ...],
    now: float,
) -> str:
    ac = list(p.claude_accounts)
    if p.claude_delayed_account and now >= p.claude_delayed_account[1]:
        ac.append(p.claude_delayed_account[0])
    av = [f.name for n in ac if (f := config.find_profile(claude_sources, n))]
    if not av:
        _fail(f"no Claude capacity source configured for {p.name!r}")
    sp = st.get("claude_accounts", {})
    return min(av, key=lambda n: (sp.get(n.lower(), 0.0), av.index(n)))


def choose(
    p: LaunchProfile,
    st: dict[str, dict[str, float]],
    *,
    claude_sources: tuple[ClaudeProfile, ...],
    args: argparse.Namespace,
    now: float,
) -> Selection:
    """Select harness, model, effort, and Claude source from P and ST."""
    _check_pin(p, args)
    ov = _ov(args)
    prov, h, model = _pick_model(p, st, args)
    eff = args.effort if args.effort is not None else p.effort
    cl = args.claude_profile
    if h is Harness.CLAUDE and cl is None:
        cl = _pick_account(p, st, claude_sources, now)
    why = args.reason
    auto = "model" not in ov and "claude_source" not in ov
    if h is Harness.CLAUDE and why is None and auto:
        why = f"profile {p.name}"
    return Selection(h, model, eff, cl, prov, ov, why)


def _load_state(path: Path) -> dict[str, dict[str, float]]:
    raw = support_files.read_text(path)
    if not raw or not raw.strip():
        return {}
    try:
        loaded: object = json.loads(raw)
    except ValueError as exc:
        msg = f"corrupt rotation state in {path}: {exc}"
        raise Invalid(msg) from exc
    if not isinstance(loaded, dict):
        _fail(f"corrupt rotation state in {path}: expected JSON object")
    return cast("dict[str, dict[str, float]]", loaded)


def select(
    s: Settings,
    name: str,
    args: argparse.Namespace,
    *,
    check: Callable[[Selection], None] | None = None,
) -> Selection:
    """Resolve and persist rotation state for NAME under a shared lock."""
    entry = _find(s.launch_profiles, name)
    if entry is None:
        if args.model is None or args.effort is None:
            _fail(f"--model and --effort are required for {name!r}")
        h = Harness(args.harness) if args.harness else _infer(args.model)
        ov, cp, why = _ov(args), args.claude_profile, args.reason
        sel = Selection(h, args.model, args.effort, cp, None, ov, why)
        if check is not None:
            check(sel)
        return sel
    path = state_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lk = path.parent / "launch-rotation.lock"
    with locks.locked_path(lk, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600):
        st, now = _load_state(path), time.time()
        c = choose(entry, st, claude_sources=s.claude.profiles, args=args, now=now)
        if check is not None:
            check(c)
        if c.provider is not None:
            st.setdefault(f"profile:{entry.name}", {})[c.provider] = now
        if c.harness is Harness.CLAUDE and c.claude_profile is not None:
            st.setdefault("claude_accounts", {})[c.claude_profile.lower()] = now
        support_files.write_atomic(path, json.dumps(st, sort_keys=True) + "\n")
    return c


def apply(args: argparse.Namespace, ep: Profile, sel: Selection) -> None:
    """Copy resolved choices onto ARGS for downstream launch preparation."""
    args.profile, args.harness = ep.value, sel.harness.value
    args.model, args.effort = sel.model, sel.effort
    args.claude_profile, args.reason = sel.claude_profile, sel.reason
