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
_FILE = re.compile(rf"{_PATH}\.md")
_MAX_BYTES = 8 * 1024 * 1024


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
        cited = root / name
        if cited.resolve() != cited:
            message = "A cited design path contains a symlink."
            raise Invalid(message)
        if cited.is_dir():
            files = sorted(cited.rglob("*.md"))
            if not files:
                message = "A cited design has no Markdown files."
                raise Invalid(message)
        else:
            files = [cited if cited.suffix == ".md" else root / f"{name}.md"]
        sources.update(dict.fromkeys(files))

    contents: dict[str, str] = {}
    remaining = _MAX_BYTES
    for source in sources:
        relative = source.relative_to(root).as_posix()
        if (
            source.resolve() != source
            or not _FILE.fullmatch(relative)
            or not source.is_file()
        ):
            message = "A cited design has missing or invalid Markdown files."
            raise Invalid(message)
        with source.open("rb") as stream:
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
    if destination.is_relative_to(worktree.resolve()) or any(
        not _FILE.fullmatch(name) for name in designs
    ):
        message = "Design context requires safe paths outside the worktree."
        raise Invalid(message)
    destination.mkdir(mode=0o700)
    paths = []
    for name, text in designs.items():
        path = destination / name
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
