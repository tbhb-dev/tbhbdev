"""Render the common sandbox policy for Linux and macOS runs."""

import dataclasses
import json

import pytest

from tbhbdev.agent.model import OS, Harness, Invalid
from tbhbdev.agent.sandbox_policy import render

RUN = "/state/runs/r1"
LINUX = render.Inputs(
    os=OS.LINUX,
    harness=Harness.CLAUDE,
    state_root="/state",
    run_id="r1",
    workspace="/work/repo",
    workspaces_root="/work",
    run_log="/state/logs/r1.log",
    steering_dir="/state/steering/r1",
    caches=("/cache/bazel", "/cache/uv"),
    installed_tools=("/opt/tools/gh", "/opt/tools/srt"),
)
MACOS = dataclasses.replace(
    LINUX,
    os=OS.MACOS,
    connect_keychain="/Users/agent/connect.keychain-db",
    other_user_homes=("/Users/other", "/Users/third"),
)
SECRETS = [
    "~/.ssh",
    "~/.gnupg",
    "~/.aws",
    "~/.netrc",
    "~/.docker/config.json",
    "~/.config/devtools/agent-signing-key",
    "~/.config/tbhbdev",
    "~/.codex/auth.json",
    "~/.gemini/antigravity-cli/antigravity-oauth-token",
    "~/.gemini/antigravity-cli/antigravity-oauth-token-unified",
    "/work",
    "/state/runs",
    f"{RUN}/private",
]
DENY_WRITE = [
    "~/.ssh",
    "~/.gnupg",
    "~/.bashrc",
    "~/.zshrc",
    "~/.zshenv",
    "~/.zprofile",
    "~/.gitconfig",
    "~/.bazelrc",
    "~/.local/bin",
    "~/.local/libexec",
    "~/.config",
    "~/.claude",
    "~/.codex",
    "~/.gemini",
    "/work/repo/.git/hooks",
    "/work/repo/.git/config",
    "/opt/tools/gh",
    "/opt/tools/srt",
]
LINUX_TEMP = [f"/{name}" for name in ("tmp", "var/tmp", "dev/shm")]
WRITES = [
    "/work/repo",
    f"{RUN}/harness",
    f"{RUN}/temp",
    "/state/logs/r1.log",
    "/state/steering/r1",
    "/cache/bazel",
    "/cache/uv",
]


def _policy(inputs: render.Inputs) -> dict[str, object]:
    policy: dict[str, object] = json.loads(render.render(inputs))
    return policy


def test_linux_lists() -> None:
    policy = _policy(LINUX)
    assert policy == {
        "enableWeakerNetworkIsolation": True,
        "filesystem": {
            "allowRead": [
                "/work/repo",
                f"{RUN}/proof",
                f"{RUN}/harness",
                f"{RUN}/temp",
            ],
            "allowWrite": [*WRITES, *LINUX_TEMP],
            "denyRead": SECRETS,
            "denyWrite": DENY_WRITE,
        },
    }
    assert "network" not in policy


def test_macos_lists() -> None:
    filesystem = _policy(MACOS)["filesystem"]
    assert isinstance(filesystem, dict)
    assert filesystem["allowWrite"] == [
        *WRITES,
        "/private/tmp",
        "/private/var/folders",
    ]
    assert filesystem["denyRead"] == [
        *SECRETS,
        "/Users/agent/connect.keychain-db",
        "/Users/other",
        "/Users/third",
    ]
    assert filesystem["denyWrite"] == DENY_WRITE


def test_codex_denies_its_auth_file() -> None:
    inputs = dataclasses.replace(LINUX, harness=Harness.CODEX)
    filesystem = _policy(inputs)["filesystem"]
    assert isinstance(filesystem, dict)
    assert filesystem["denyWrite"] == [*DENY_WRITE, f"{RUN}/harness/codex/auth.json"]


def test_equal_inputs_render_equal_bytes() -> None:
    assert render.render(LINUX) == render.render(dataclasses.replace(LINUX))
    assert render.render(LINUX).endswith("}\n")


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"harness": Harness.AGY}, "agy"),
        ({"workspace": "/elsewhere/repo"}, "outside /work"),
        ({"workspace": "/work"}, "outside /work"),
        ({"caches": ("~/.cache",)}, "holds ~"),
        ({"run_log": "/state/runs/r1/private/log"}, "private"),
        ({"steering_dir": "/state/runs/r1/proof"}, "proof"),
        ({"caches": ("/state/runs/r1",)}, "private"),
    ],
)
def test_refuses_unsafe_inputs(change: dict[str, object], message: str) -> None:
    with pytest.raises(Invalid, match=message):
        render.render(dataclasses.replace(LINUX, **change))  # pyrefly: ignore[bad-argument-type]


def test_macos_needs_the_keychain() -> None:
    with pytest.raises(Invalid, match="keychain"):
        render.render(dataclasses.replace(MACOS, connect_keychain=""))
