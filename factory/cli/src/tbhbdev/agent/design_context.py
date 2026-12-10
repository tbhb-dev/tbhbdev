"""Carry designs cited in an issue to the run as private Markdown files."""

import json
import re
from pathlib import Path
from typing import cast

from tbhbdev import userconfig
from tbhbdev.agent import runfiles
from tbhbdev.agent.driver.decisions.credentials import check_secret
from tbhbdev.agent.driver.decisions.prompt import QUOTED_ISSUE
from tbhbdev.agent.model import Invalid, Profile

_COMPONENT = r"[\w-]+(?:\.[\w-]+)*"
_PATH = rf"{_COMPONENT}(?:/{_COMPONENT})*"
_CITATION = re.compile(
    rf"(?<![\w/])(?:\.\.?/)*Designs/({_PATH})(?=$|[\s#`)\]|>,;:]|\.(?:\s|$))"
)
_MAX_BYTES = 8 * 1024 * 1024


def _design_path(root: Path, name: str) -> Path:
    path = root / name
    if not re.fullmatch(_PATH, name) or path.resolve() != path:
        message = "A design path is invalid or contains a symlink."
        raise Invalid(message)
    return path


def collect(brief: str) -> str | None:
    """Resolve issue citations against the launcher's configured design root."""
    issue_text = "\n".join(QUOTED_ISSUE.findall(brief)) or brief
    citations = dict.fromkeys(_CITATION.findall(issue_text))
    if not citations:
        return None
    configured = userconfig.optional_string("designs", "root")
    if configured is None:
        message = "Set [designs] root to launch a brief with cited designs."
        raise Invalid(message)
    root = Path(configured).expanduser().resolve()
    sources: dict[Path, None] = {}
    for name in citations:
        cited = _design_path(root, name)
        files = (
            sorted(cited.rglob("*.md"))
            if cited.is_dir()
            else [root / (name.removesuffix(".md") + ".md")]
        )
        if not files:
            message = "A cited design has no Markdown files."
            raise Invalid(message)
        sources.update(dict.fromkeys(files))

    contents: dict[str, str] = {}
    remaining = _MAX_BYTES
    for source in sources:
        relative = source.relative_to(root).as_posix()
        path = _design_path(root, relative)
        if not path.is_file():
            message = "A cited design has missing or invalid Markdown files."
            raise Invalid(message)
        with path.open("rb") as stream:
            data = stream.read(remaining + 1)
        remaining -= len(data)
        if remaining < 0:
            message = "Cited design files exceed the launch size limit."
            raise Invalid(message)
        text = data.decode()
        check_secret(text, "Cited design file")
        contents[relative] = text
    packed = json.dumps(contents, ensure_ascii=False)
    if len(packed.encode()) > _MAX_BYTES:
        message = "Cited design files exceed the launch size limit."
        raise Invalid(message)
    return packed


def section(source: Path, tmpdir: Path, worktree: Path, profile: Profile) -> str:
    """Stage the received files and render the instructions that use them."""
    try:
        packed = runfiles.read_owned(source, _MAX_BYTES, "design context")
    except FileNotFoundError:
        return ""
    source.unlink()
    designs = cast("dict[str, str]", json.loads(packed))
    destination = tmpdir.resolve() / "designs"
    if destination.is_relative_to(worktree.resolve()):
        message = "Design context must be outside the worktree."
        raise Invalid(message)
    files = {_design_path(destination, name): text for name, text in designs.items()}
    destination.mkdir(mode=0o700)
    paths = []
    for path, text in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o400)
        paths.append(f"- `{path}`\n")
    rule = (
        "Judge the change against both the issue and the design."
        if profile is Profile.REVIEW
        else "Follow the issue and the cited design."
    )
    return (
        "\n\n## Private design context\n\n"
        f"Read the sections named in the issue. {rule}\n"
        "Never copy private design text or paths into commits or pull request bodies."
        "\n\n" + "".join(paths)
    )
