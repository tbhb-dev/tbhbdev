"""Exercise installation and change reporting without real settings."""

import sys
from pathlib import Path


def main() -> None:
    """Support the installer's health checks and write a marker on sync."""
    args = sys.argv[1:]
    if args in (["--help"], ["o11y", "--help"]):
        return
    if args != ["settings", "sync"]:
        sys.exit("expected settings sync")
    home = Path.home()
    if home != Path.cwd() or home.parent.name != "fixture":
        sys.exit("expected the isolated fixture home")
    marker = home / "settings-synced"
    if not marker.exists():
        marker.write_text("synced", encoding="utf-8")
        print("changed")
