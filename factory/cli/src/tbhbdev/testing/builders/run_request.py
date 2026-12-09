"""The run request the agent tests start from."""

BUILD: dict[str, object] = {
    "v": 2,
    "kind": "exec",
    "repo": "example-org/example-repo",
    "commit": None,
    "harness": "codex",
    "model": "example-model-1",
    "effort": "high",
    "profile": "build",
    "claude_profile": None,
    "reason": None,
    "account": "agent",
    "timeout": None,
    "class": None,
    "variant": None,
    "role": None,
    "unsandboxed": False,
    "authorized_by": None,
    "startup_deadline_seconds": 120,
    "fetch_refs": [],
    "max_concurrent_runs": None,
    "expect_commit": False,
}
CLAUDE: dict[str, object] = {
    **BUILD,
    "harness": "claude",
    "claude_profile": "primary",
    "reason": "swift-macos",
}
