"""Stub executables for tests of `id` launchers and macOS keychain reads.

stub_fixtures.py installs one small launcher per tool on PATH, each calling
`main` here with the tool's name. Every call appends {"tool", "argv"} to
$STUB_DIR/calls.jsonl. Keychains live under $HOME, which the fixture points
into tmp_path, so nothing touches a real keychain.
"""

import json
import os
import sys
from pathlib import Path
from typing import NoReturn, cast


def stub_dir() -> Path:
    return Path(os.environ["STUB_DIR"])


def obj(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    return cast("dict[str, object]", value)


def log(tool: str, argv: list[str]) -> None:
    entry: dict[str, object] = {"tool": tool, "argv": argv}
    with (stub_dir() / "calls.jsonl").open("a") as out:
        out.write(json.dumps(entry) + "\n")


def fail(message: str, code: int = 1) -> NoReturn:
    sys.stderr.write(message + "\n")
    sys.exit(code)


def flag(args: list[str], name: str) -> str:
    return args[args.index(name) + 1] if name in args else ""


def id_(args: list[str]) -> None:
    if args != ["-un"]:
        fail(f"id stub: unexpected arguments {args}")
    sys.stdout.write("operator\n")


# The macOS keychains: one JSON file per keychain under $HOME.


def keychain_file(name: str) -> Path:
    return Path(os.environ["HOME"]) / "Library" / "Keychains" / f"{name}-db"


def read_keychain(name: str) -> dict[str, object]:
    path = keychain_file(name)
    if not path.exists():
        fail(f"security: {name}: The specified keychain could not be found.", 50)
    return obj(json.loads(path.read_text()))


def item_key(args: list[str]) -> str:
    return f"{flag(args, '-s')}/{flag(args, '-a')}"


def security(args: list[str]) -> None:
    verb, rest = args[0], args[1:]
    name = rest[-1]
    data = read_keychain(name)
    if verb == "unlock-keychain":
        data["locked"] = flag(rest, "-p") != data["password"]
        keychain_file(name).write_text(json.dumps(data))
        return
    if verb != "find-generic-password":
        fail(f"security stub: unexpected verb {verb!r}")
    if data["locked"]:
        fail("security: User interaction is not allowed.", 36)
    items = obj(data["items"])
    key = item_key(rest)
    if key not in items:
        fail("security: The specified item could not be found in the keychain.", 44)
    if "-w" in rest:
        sys.stdout.write(f"{items[key]}\n")


TOOLS = {
    "id": id_,
    "security": security,
}


def main(tool: str, argv: list[str]) -> None:
    log(tool, argv)
    handler = TOOLS.get(tool)
    if handler is None:
        fail(f"{tool} stub: unexpected call {argv}")
    handler(argv)
