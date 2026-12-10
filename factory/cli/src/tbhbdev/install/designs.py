"""Configure the local root used to resolve cited designs."""

import sys
from pathlib import Path

import tomlkit

from tbhbdev import userconfig
from tbhbdev.install.files import read_text, write_config
from tbhbdev.install.model import PROG, InstallError
from tbhbdev.support.git import git, in_tbhb_dev


def install_designs_root(*, dry_run: bool) -> int:
    """Fill a missing root when exactly one tbhb-dev checkout has designs."""
    workspace = Path.home() / "Code/github.com/tbhb-dev"
    candidates = set(workspace.glob("*/Designs"))
    code, top = git("rev-parse", "--show-toplevel")
    if code == 0:
        candidates.add(Path(top) / "Designs")
    roots = {
        root.resolve()
        for root in candidates
        if root.is_dir() and in_tbhb_dev(root.parent)
    }
    if len(roots) != 1:
        return 0

    path = userconfig.path()
    failure = f"{PROG}: cannot set [designs] root in {path}"
    try:
        old = read_text(path)
        document = tomlkit.parse(old or "")
        designs = document.setdefault("designs", tomlkit.table())
        if not isinstance(designs, dict):
            print(f"{failure}: [designs] must be a table", file=sys.stderr)
            return 1
        if "root" in designs:
            return 0
        designs["root"] = str(roots.pop())
        if dry_run:
            print(f"{PROG}: would set [designs] root in {path}")
        else:
            write_config(path, old, document.as_string(), new_file_mode=0o600)
            print(f"{PROG}: wrote [designs] root in {path}")
    except (InstallError, ValueError) as exc:
        print(f"{failure}: {exc}", file=sys.stderr)
        return 1
    return 0
