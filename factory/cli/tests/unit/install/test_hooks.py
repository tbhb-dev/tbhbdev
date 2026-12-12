"""Tests for install hooks."""

from typing import TYPE_CHECKING, cast
lazy from pathlib import Path

import pytest

from tbhbdev.install import hooks, settings

if TYPE_CHECKING:
    from tbhbdev.support.json import JSON


def commands(groups: list[JSON]) -> list[str]:
    return [
        cast("str", h["command"])
        for g in groups
        for h in cast("list[JSON]", g["hooks"])
    ]


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        ({"command": hooks.command("old")}, True),
        ({"command": "their-hook"}, False),
        ({"command": f"x {hooks.MARK} y"}, False),
        ({"command": 3}, False),
        ({}, False),
        ("text", False),
    ],
)
def test_ours(entry: object, *, expected: bool) -> None:
    assert hooks.ours(entry) is expected


def test_command_defaults_to_tbhbdev() -> None:
    assert hooks.command("x") == "tbhbdev x # tbhbdev install"


def test_command_quotes_the_program(tmp_path: Path) -> None:
    program = tmp_path / "state with spaces/agent-runs/n.cli/bin/tbhbdev"
    command = hooks.command("x", program=str(program))
    assert command == f"'{program}' x # tbhbdev install"
    assert hooks.ours({"command": command})


def test_every_command_is_marked_and_runs_tbhbdev_from_path() -> None:
    every = [
        *(c for gs in hooks.claude_hooks().values() for c in commands(gs)),
        *(c for gs in hooks.codex_hooks().values() for c in commands(gs)),
    ]
    agy = cast("dict[str, dict[str, list[JSON]]]", hooks.agy_hooks())
    for events in agy.values():
        for event, entries in events.items():
            flat = entries if event in {"SessionStart", "Stop"} else None
            every += (
                [cast("str", h["command"]) for h in flat] if flat else commands(entries)
            )
    assert every
    for text in every:
        assert text.startswith(("tbhbdev ", "tbhbdev-next guard memory "))
        assert text.endswith(f" {hooks.MARK}")


def memory(harness: str, timeout: int) -> JSON:
    return {
        "type": "command",
        "command": f"tbhbdev-next guard memory {harness} {hooks.MARK}",
        "timeout": timeout,
    }


def test_claude_hooks() -> None:
    record = {"type": "command", "command": hooks.command("identity record claude")}
    guard = {"type": "command", "command": hooks.command("state-guard"), "timeout": 10}
    context = {
        "type": "command",
        "command": hooks.command("session-context"),
        "timeout": 10,
    }
    assert hooks.claude_hooks() == {
        "Stop": [
            {
                "hooks": [
                    {
                        "type": "command",
                        "command": hooks.command("run-stop-hook claude"),
                        "timeout": 10,
                    }
                ]
            }
        ],
        "SessionStart": [
            {
                "hooks": [
                    {"type": "command", "command": hooks.command("install --hook")},
                    record,
                    guard,
                    context,
                ]
            }
        ],
        "SubagentStart": [{"hooks": [record]}],
        "PreToolUse": [
            {"matcher": "Bash|Agent", "hooks": [record]},
            {
                "matcher": "Bash",
                "hooks": [{"type": "command", "command": hooks.command("guard-gh-pr")}],
            },
            {
                "matcher": "Bash",
                "hooks": [{"type": "command", "command": hooks.command("guard-op")}],
            },
            {
                "matcher": "Write|Edit|MultiEdit|NotebookEdit",
                "hooks": [{"type": "command", "command": hooks.command("guard-op")}],
            },
            {
                "matcher": "Bash",
                "hooks": [
                    {"type": "command", "command": hooks.command("guard-gh-poll")}
                ],
            },
            {
                "matcher": "Write|Edit|MultiEdit|NotebookEdit",
                "hooks": [
                    {"type": "command", "command": hooks.command("guard-gh-poll")}
                ],
            },
            {
                "matcher": "Write|Edit|MultiEdit|NotebookEdit|Bash",
                "hooks": [
                    {"type": "command", "command": hooks.command("guard-scripts")}
                ],
            },
            {"matcher": "Bash|Write|Edit", "hooks": [guard]},
            {
                "matcher": "Bash",
                "hooks": [
                    {"type": "command", "command": hooks.command("guard-gh-config-dir")}
                ],
            },
            {
                "matcher": "Agent",
                "hooks": [
                    {"type": "command", "command": hooks.command("guard-agent-model")}
                ],
            },
            {
                "matcher": "Write|Edit|MultiEdit|NotebookEdit|Bash",
                "hooks": [memory("claude", 10)],
            },
        ],
        "PostToolUse": [
            {"matcher": "Write|Edit|MultiEdit|NotebookEdit|Bash", "hooks": [record]},
            {
                "matcher": "Write|Edit|MultiEdit",
                "hooks": [
                    {"type": "command", "command": hooks.command("pr hook claude")}
                ],
            },
        ],
        "PostToolUseFailure": [{"matcher": "Bash", "hooks": [record]}],
        "PostModelSwitch": [{"hooks": [record]}],
    }


def test_the_harness_guards_are_ours_and_a_rerun_replaces_them() -> None:
    desired = hooks.claude_hooks()
    theirs = {"type": "command", "command": "theirs"}
    old: JSON = {"hooks": {"Stop": [{"hooks": [theirs]}]}}
    once = settings.merge_events(old, desired)
    assert settings.merge_events(once, desired) == once
    events = cast("dict[str, list[JSON]]", once["hooks"])
    assert events["Stop"] == [{"hooks": [theirs]}, *desired["Stop"]]
    guards = [
        h
        for groups in events.values()
        for g in groups
        for h in cast("list[JSON]", g["hooks"])
        if cast("str", h["command"]).startswith("tbhbdev state-guard")
    ]
    assert len(guards) == 2
    assert all(settings.ours(h) and h["timeout"] == 10 for h in guards)


def test_codex_hooks() -> None:
    def one(text: str) -> JSON:
        return {"type": "command", "command": hooks.command(text), "timeout": 600}

    record = one("identity record codex")
    assert hooks.codex_hooks() == {
        "Stop": [{"hooks": [one("run-stop-hook codex")]}],
        "SessionStart": [{"hooks": [record]}],
        "SubagentStart": [{"hooks": [record]}],
        "PostToolUse": [
            {"matcher": "apply_patch", "hooks": [record]},
            {"matcher": "apply_patch", "hooks": [one("pr hook codex")]},
        ],
        "PreToolUse": [
            {"matcher": "^Bash$", "hooks": [one("guard-gh-pr")]},
            {"matcher": "^Bash$", "hooks": [one("guard-gh-poll")]},
            {"matcher": "^Bash$", "hooks": [one("guard-scripts")]},
            {"matcher": "^apply_patch$", "hooks": [one("guard-scripts")]},
            {"matcher": "^(Bash|shell)$", "hooks": [one("guard-op")]},
            {"matcher": "apply_patch", "hooks": [one("guard-op")]},
            {"matcher": "^Bash$", "hooks": [one("guard-gh-config-dir")]},
            {
                "matcher": "^(apply_patch|Bash|shell)$",
                "hooks": [memory("codex", 600)],
            },
        ],
    }


def test_agy_hooks() -> None:
    edits = (
        "write_file|edit_file|write_to_file|replace_file_content"
        "|multi_replace_file_content"
    )
    record = {
        "type": "command",
        "command": hooks.command("identity record antigravity"),
        "timeout": 30,
    }
    assert hooks.agy_hooks() == {
        "tbhbdev-run-stop": {
            "Stop": [{**record, "command": hooks.command("run-stop-hook antigravity")}],
        },
        "tbhbdev-identity": {
            "SessionStart": [
                {
                    "type": "command",
                    "command": hooks.command("identity record antigravity"),
                }
            ],
            "PreToolUse": [{"matcher": "run_command", "hooks": [record]}],
            "PostToolUse": [{"matcher": edits, "hooks": [record]}],
        },
        "tbhbdev-op-account": {
            "PreToolUse": [
                {
                    "matcher": matcher,
                    "hooks": [
                        {
                            "type": "command",
                            "command": hooks.command("guard-op"),
                            "timeout": 30,
                        }
                    ],
                }
                for matcher in ("run_command", edits)
            ],
        },
        "tbhbdev-pull-request": {
            "PreToolUse": [
                {
                    "matcher": "run_command",
                    "hooks": [
                        {
                            "type": "command",
                            "command": hooks.command("guard-gh-pr"),
                            "timeout": 30,
                        }
                    ],
                }
            ],
            "PostToolUse": [
                {
                    "matcher": edits,
                    "hooks": [
                        {
                            "type": "command",
                            "command": hooks.command("pr hook antigravity"),
                            "timeout": 120,
                        }
                    ],
                }
            ],
        },
        "tbhbdev-gh-poll": {
            "PreToolUse": [
                {
                    "matcher": "run_command",
                    "hooks": [
                        {
                            "type": "command",
                            "command": hooks.command("guard-gh-poll"),
                            "timeout": 30,
                        }
                    ],
                }
            ],
        },
        "tbhbdev-gh-config-dir": {
            "PreToolUse": [
                {
                    "matcher": "run_command",
                    "hooks": [
                        {
                            "type": "command",
                            "command": hooks.command("guard-gh-config-dir"),
                            "timeout": 30,
                        }
                    ],
                }
            ],
        },
        "tbhbdev-memory": {
            "PreToolUse": [
                {
                    "matcher": f"run_command|add_ad_hoc_note|{edits}",
                    "hooks": [memory("antigravity", 30)],
                }
            ],
        },
        "tbhbdev-scripts": {
            "PreToolUse": [
                {
                    "matcher": "run_command|write_file",
                    "hooks": [
                        {
                            "type": "command",
                            "command": hooks.command("guard-scripts"),
                            "timeout": 30,
                        }
                    ],
                }
            ],
        },
    }


def guard_groups(groups: list[dict[str, object]]) -> list[dict[str, object]]:
    """The PreToolUse groups that run the guard."""
    return [
        g
        for g in groups
        if any(
            "guard-gh-pr" in h["command"]
            for h in cast("list[dict[str, str]]", g["hooks"])
        )
    ]


@pytest.mark.parametrize(
    ("groups", "matcher"),
    [
        (hooks.claude_hooks()["PreToolUse"], "Bash"),
        (hooks.codex_hooks()["PreToolUse"], "^Bash$"),
        (
            cast(
                "dict[str, list[dict[str, object]]]",
                hooks.agy_hooks()["tbhbdev-pull-request"],
            )["PreToolUse"],
            "run_command",
        ),
    ],
)
def test_every_harness_config_runs_the_guard(
    groups: list[dict[str, object]], matcher: str
) -> None:
    (group,) = guard_groups(groups)
    assert group["matcher"] == matcher
    (handler,) = cast("list[dict[str, str]]", group["hooks"])
    assert handler["command"] == "tbhbdev guard-gh-pr # tbhbdev install"


def test_private_run_hooks_record_sessions_and_guard_git_hooks() -> None:
    def one(text: str, timeout: int) -> JSON:
        return {"type": "command", "command": hooks.command(text), "timeout": timeout}

    codex = hooks.run_hooks("codex")
    assert codex["Stop"] == hooks.stop_hooks("codex")["Stop"]
    assert codex["SessionStart"] == [{"hooks": [one("identity record codex", 600)]}]
    assert codex["PreToolUse"] == [
        {"matcher": "^Bash$", "hooks": [one("guard-gh-poll", 600)]}
    ]
    claude = hooks.run_hooks("claude")
    assert claude["Stop"] == hooks.stop_hooks("claude")["Stop"]
    assert claude["SessionStart"] == [
        {
            "hooks": [
                {"type": "command", "command": hooks.command("identity record claude")}
            ]
        }
    ]
    assert claude["PreToolUse"] == [
        {
            "matcher": "Bash",
            "hooks": [{"type": "command", "command": hooks.command("guard-gh-poll")}],
        }
    ]


@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_the_memory_guard_joins_other_hooks_and_a_rerun_replaces_it(
    harness: str,
) -> None:
    theirs: JSON = {"type": "command", "command": "theirs"}
    old: JSON = {
        "model": "x",
        "hooks": {"PreToolUse": [{"matcher": "Write", "hooks": [theirs]}]},
    }
    once = settings.merged_config(harness, old)
    again = settings.merged_config(harness, once)
    assert again == once
    assert once["model"] == "x"
    groups = cast("dict[str, list[JSON]]", once["hooks"])["PreToolUse"]
    assert groups[0] == {"matcher": "Write", "hooks": [theirs]}
    guards = [
        g
        for g in groups
        if any("guard memory" in cast("str", h["command"]) for h in g["hooks"])  # type: ignore[attr-defined]
    ]
    assert len(guards) == 1
