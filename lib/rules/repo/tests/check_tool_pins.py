# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# ruff: noqa: INP001 -- Standalone script, run by path.

"""Compare pins/tools.json with the pinned archives in pins/extensions.bzl.

Usage: check_tool_pins.py TOOLS_JSON EXTENSIONS_BZL [SOURCE_DIR MISE_TOML]
The extension's literal `http_archive` calls stay the source for Bazel and
Renovate. The JSON mirrors them for installers outside Bazel, so a bump that
moves one side without the other fails here. With a source directory and a
mise.toml, a call site that runs a tool pinned in neither mise.toml nor
ALLOWED fails too. Failures are one line each.
"""

import argparse
import ast
import json
import re
import sys
import tomllib
from pathlib import Path

# Hub platform suffix in extensions.bzl to the platform key in tools.json.
PLATFORMS = {
    "macos_arm64": "darwin_arm64",
    "linux_x86_64": "linux_amd64",
    "linux_arm64": "linux_arm64",
    "windows_x86_64": "windows_amd64",
}

# Tools that call sites may run without a mise pin: the host's own commands.
ALLOWED = frozenset({"gh", "getfacl", "git", "mise", "ps", "sh", "ssh-keygen", "tmux"})
# Mise keys whose executable has another name.
EXECUTABLES = {"cocogitto": "cog"}
PROCESS_CALLS = frozenset({"Popen", "call", "check_call", "check_output", "run"})

ARCHIVE = re.compile(
    r'name = "tbhb_rules_(?P<tool>[a-z_]+?)_'
    r'(?P<platform>macos_arm64|linux_x86_64|linux_arm64|windows_x86_64)",'
    r'.*?sha256 = "(?P<sha256>[0-9a-f]+)",'
    r'.*?url = "(?P<url>[^"]+)",',
    re.DOTALL,
)


def bzl_pins(text: str) -> dict[str, dict[str, dict[str, str]]]:
    pins: dict[str, dict[str, dict[str, str]]] = {}
    for match in ARCHIVE.finditer(text):
        platforms = pins.setdefault(match["tool"], {})
        platforms[PLATFORMS[match["platform"]]] = {
            "url": match["url"],
            "sha256": match["sha256"],
        }
    return pins


def check(tools_json: Path, extensions: Path) -> list[str]:
    data = json.loads(tools_json.read_text())
    pins = bzl_pins(extensions.read_text())
    errors = []
    for tool, entry in data.items():
        for platform, pin in entry["platforms"].items():
            bzl = pins.get(tool, {}).get(platform)
            if bzl != pin:
                errors.append(
                    f"{tools_json}: {tool} {platform} differs from {extensions}: "
                    f"{pin} vs {bzl}"
                )
            if f"v{entry['version']}" not in pin["url"]:
                errors.append(
                    f"{tools_json}: {tool} {platform} url does not carry "
                    f"version {entry['version']}"
                )
    return errors


def call_sites(source: str) -> list[tuple[int, str]]:
    """List the tool each literal `subprocess` or `shutil.which` call runs."""
    sites = []
    for node in ast.walk(ast.parse(source)):
        if not (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
            and node.args
        ):
            continue
        owner, name, first = node.func.value.id, node.func.attr, node.args[0]
        if owner == "subprocess" and name in PROCESS_CALLS:
            first = (
                next(iter(first.elts), None)
                if isinstance(first, ast.List | ast.Tuple)
                else None
            )
        elif (owner, name) != ("shutil", "which"):
            continue
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            sites.append((node.lineno, Path(first.value).name))
    return sites


def call_site_errors(source_dir: Path, mise_toml: Path) -> list[str]:
    keys = tomllib.loads(mise_toml.read_text()).get("tools", {})
    pinned = {EXECUTABLES.get(tail := re.split(r"[:/]", key)[-1], tail) for key in keys}
    return [
        f"{path}:{line}: {tool} is not pinned in {mise_toml} or allowed"
        for path in sorted(source_dir.rglob("*.py"))
        for line, tool in sorted(call_sites(path.read_text()))
        if tool not in pinned | ALLOWED
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("tools_json", type=Path)
    parser.add_argument("extensions", type=Path)
    parser.add_argument("source_dir", nargs="?", type=Path)
    parser.add_argument("mise_toml", nargs="?", type=Path)
    args = parser.parse_args(argv)
    errors = check(args.tools_json, args.extensions)
    if None not in (args.source_dir, args.mise_toml):
        errors.extend(call_site_errors(args.source_dir, args.mise_toml))
    sys.stdout.writelines(f"{error}\n" for error in errors)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
