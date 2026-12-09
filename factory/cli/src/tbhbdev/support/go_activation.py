"""The saved Go brief comparison, its fingerprint and the activation switch.

The review evaluator writes this state and the run host reads it, so both reach
it here rather than each other.
"""

import hashlib
import json
from dataclasses import asdict, dataclass
from importlib.resources import files
from typing import TYPE_CHECKING

from tbhbdev.support import files as support_files
from tbhbdev.support import go_brief_sections
from tbhbdev.support.base_dirs import load_base_dirs

if TYPE_CHECKING:
    from pathlib import Path

_PROMPTS = "review_prompt_data"
_STATE_NAME = "go-briefs.json"


@dataclass(frozen=True)
class Totals:
    """Scores summed over the matched tasks of one arm."""

    violations: int
    rounds: int
    tokens: int


@dataclass(frozen=True)
class Comparison:
    """Both arms and every ablation scored on one frozen commit."""

    frozen: str
    fingerprint: str
    generic: Totals
    go: Totals
    ablations: dict[str, Totals]
    cuttable: tuple[str, ...]
    passed: bool


def state_path() -> Path:
    """Return the saved comparison and switch state the launcher reads."""
    return load_base_dirs().state_home / "tbhbdev" / _STATE_NAME


def fingerprint(*standards: str) -> str:
    """Hash the brief templates, the Go build sections and the standard texts."""
    digest = hashlib.sha256()
    for kind, (title, text) in sorted(go_brief_sections.SECTIONS.items()):
        digest.update(f"{kind}\0{title}\0{text}\0".encode())
    templates = sorted(files("tbhbdev.review").joinpath(_PROMPTS).iterdir(), key=str)
    for template in templates:
        digest.update(template.name.encode() + b"\0" + template.read_bytes() + b"\0")
    for text in standards:
        digest.update(text.encode() + b"\0")
    return digest.hexdigest()


def live(root: Path, path: Path | None = None) -> bool:
    """Report whether the Go briefs are on for the standards in this checkout."""
    names = go_brief_sections.STANDARDS + go_brief_sections.CLI_STANDARDS
    texts = (
        support_files.read_text(root / "docs" / "standards" / name) or ""
        for name in names
    )
    return is_active(state_path() if path is None else path, fingerprint(*texts))


def is_active(path: Path, digest: str) -> bool:
    """Report whether the Go briefs are live for the current digest."""
    state = read(path)
    return state is not None and state[0].fingerprint == digest and state[1]


def write(path: Path, comparison: Comparison, *, active: bool) -> None:
    """Save the comparison and whether the Go briefs are on."""
    state = {"active": active, "comparison": asdict(comparison)}
    support_files.write_atomic(path, json.dumps(state, indent=2, sort_keys=True) + "\n")


def read(path: Path) -> tuple[Comparison, bool] | None:
    """Load the saved comparison and switch, or None when nothing was saved."""
    text = support_files.read_text(path)
    if text is None:
        return None
    state = json.loads(text)
    raw = state["comparison"]
    comparison = Comparison(
        frozen=raw["frozen"],
        fingerprint=raw["fingerprint"],
        generic=Totals(**raw["generic"]),
        go=Totals(**raw["go"]),
        ablations={k: Totals(**v) for k, v in raw["ablations"].items()},
        cuttable=tuple(raw["cuttable"]),
        passed=raw["passed"],
    )
    return comparison, state["active"]
