"""Walk the directories and links of an executable path."""

from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Generator


def executable_links(path: Path) -> tuple[str, ...]:
    """Record directory and file links while walking an executable path."""
    return tuple(str(p) for p in executable_components(path) if p.is_symlink())


def executable_components(path: Path) -> Generator[Path]:
    """Walk every directory and link, including targets containing parent steps."""
    path.resolve(strict=True)
    pending = deque(path.parts)
    current = Path(pending.popleft())
    yield current
    while pending:
        part = pending.popleft()
        if part == "..":
            current = current.parent
            continue
        current /= part
        yield current
        if current.is_symlink():
            target = current.readlink()
            if target.is_absolute():
                current = Path(target.anchor)
                yield current
                pending.extendleft(reversed(target.parts[1:]))
            else:
                current = current.parent
                pending.extendleft(reversed(target.parts))
