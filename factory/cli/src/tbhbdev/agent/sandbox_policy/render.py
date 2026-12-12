"""Fill the common sandbox policy for one run.

The template holds every fixed entry and ``{name}`` marks where a run's own
path goes. The renderer adds the lists that depend on the host and harness,
refuses inputs that would open a hole, and returns the same text for equal
inputs.
"""

import json
from dataclasses import dataclass
from importlib.resources import files
from pathlib import PurePosixPath

from tbhbdev.agent.model import OS, Harness, Invalid

_TEMP_ROOTS = {
    OS.LINUX: ("/tmp", "/var/tmp", "/dev/shm"),  # noqa: S108 -- the policy's own temp roots
    OS.MACOS: ("/private/tmp", "/private/var/folders"),
}


@dataclass(frozen=True)
class Inputs:
    """What one run adds to the template; paths are absolute strings."""

    os: OS
    harness: Harness
    state_root: str
    run_id: str
    workspace: str
    workspaces_root: str
    run_log: str
    steering_dir: str
    caches: tuple[str, ...]
    installed_tools: tuple[str, ...]
    connect_keychain: str = ""
    other_user_homes: tuple[str, ...] = ()


def _overlaps(first: str, second: str) -> bool:
    one, two = PurePosixPath(first), PurePosixPath(second)
    return one == two or one in two.parents or two in one.parents


def _refuse(inputs: Inputs, run: str, write_roots: list[str]) -> None:
    if inputs.harness is Harness.AGY:
        message = "no agy run starts inside the sandbox in version 1"
        raise Invalid(message)
    workspace = PurePosixPath(inputs.workspace)
    if PurePosixPath(inputs.workspaces_root) not in workspace.parents:
        message = f"workspace {workspace} is outside {inputs.workspaces_root}"
        raise Invalid(message)
    if inputs.os is OS.MACOS and not inputs.connect_keychain:
        message = "a macOS policy needs the connect keychain path"
        raise Invalid(message)
    for root in write_roots:
        if root.startswith("~") or any(
            _overlaps(root, f"{run}/{name}") for name in ("private", "proof")
        ):
            message = f"write root {root} holds ~, {run}/private or {run}/proof"
            raise Invalid(message)


def render(inputs: Inputs) -> str:
    """The run's policy as JSON text; equal inputs give equal text."""
    run = f"{inputs.state_root}/runs/{inputs.run_id}"
    names = {
        "{run}": run,
        "{workspace}": inputs.workspace,
        "{workspaces_root}": inputs.workspaces_root,
        "{state_root}": inputs.state_root,
    }

    def fill(entries: list[str]) -> list[str]:
        filled: list[str] = []
        for entry in entries:
            for token, value in names.items():
                entry = entry.replace(token, value)  # noqa: PLW2901 -- fill in place
            filled.append(entry)
        return filled

    template = json.loads(
        files("tbhbdev.agent.sandbox_policy")
        .joinpath("common_policy.json")
        .read_text(encoding="utf-8")
    )
    filesystem = template["filesystem"]
    allow_write = [
        *fill(filesystem["allowWrite"]),
        inputs.run_log,
        inputs.steering_dir,
        *inputs.caches,
        *_TEMP_ROOTS[inputs.os],
    ]
    _refuse(inputs, run, allow_write)
    deny_read = fill(filesystem["denyRead"])
    deny_write = [*fill(filesystem["denyWrite"]), *inputs.installed_tools]
    if inputs.harness is Harness.CODEX:
        deny_write.append(f"{run}/harness/codex/auth.json")
    if inputs.os is OS.MACOS:
        deny_read += [inputs.connect_keychain, *inputs.other_user_homes]
    template["filesystem"] = {
        "allowRead": fill(filesystem["allowRead"]),
        "allowWrite": allow_write,
        "denyRead": deny_read,
        "denyWrite": deny_write,
    }
    return json.dumps(template, indent=2) + "\n"
