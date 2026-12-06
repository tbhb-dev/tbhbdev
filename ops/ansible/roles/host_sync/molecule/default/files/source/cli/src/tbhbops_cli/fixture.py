"""Exercise installation, check mode, and change reporting without real settings."""

import sys
from pathlib import Path

SETTINGS = '{\n  "env": {\n    "HOST_SYNC": "1"\n  }\n}\n'


def main() -> None:
    """Support the installer's health checks and synthetic settings sync."""
    args = sys.argv[1:]
    if args in (["--help"], ["o11y", "--help"]):
        return
    if args not in (["settings", "sync"], ["settings", "sync", "--check"]):
        sys.exit("expected settings sync [--check]")
    home = Path.home()
    if home != Path.cwd() or home.parent.name != "fixture":
        sys.exit("expected the isolated fixture home")
    target = home / "managed-settings.json"
    current = target.read_text(encoding="utf-8") if target.exists() else ""
    if current == SETTINGS:
        print("current")
    elif "--check" in args:
        print("would change")
    else:
        target.write_text(SETTINGS, encoding="utf-8")
        print("changed")
