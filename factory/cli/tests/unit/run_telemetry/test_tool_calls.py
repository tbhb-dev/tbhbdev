"""A shell call becomes one line with its head, size, exit and cut, never its values."""

import hashlib
import io
import json
import sys

import pytest

from tbhbdev.run_telemetry import tool_calls

MARKER = "hunter2"


def payload(command: str, **response: object) -> dict[str, object]:
    return {
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "tool_response": response,
    }


def failure(command: str, error: str, **extra: object) -> dict[str, object]:
    return {
        "hook_event_name": "PostToolUseFailure",
        "tool_name": "Bash",
        "tool_input": {"command": command},
        "error": error,
        **extra,
    }


def test_line_has_head_length_hash_exit_bytes_and_cut() -> None:
    command = "git commit -m 'fix it'"
    data = payload(command, stdout="héllo", stderr="ab", exit_code=1)

    assert json.loads(tool_calls.line(data)) == {
        "head": "git commit",
        "command_length": len(command),
        "command_hash": "sha-256-64:"
        + hashlib.sha256(command.encode()).hexdigest()[:16],
        "exit_code": 1,
        "output_bytes": len("héllo".encode()) + 2,
        "cut": False,
    }


@pytest.mark.parametrize(
    "prefix", ["Exit code", "Command exited with non-zero status code"]
)
def test_failure_records_exit_and_output_size(prefix: str) -> None:
    output = f"ERROR {MARKER}"
    result = tool_calls.line(
        failure("bazelisk test //factory/cli:x", f"{prefix} 2\n{output}")
    )

    parsed = json.loads(result)
    assert parsed["exit_code"] == 2
    assert parsed["output_bytes"] == len(output)
    assert parsed["cut"] is False
    assert MARKER not in result


def test_interrupted_failure_without_status_counts_the_whole_error() -> None:
    parsed = json.loads(tool_calls.line(failure("ls", "boom", is_interrupt=True)))

    assert parsed["exit_code"] is None
    assert parsed["output_bytes"] == 4
    assert parsed["cut"] is True


def test_failure_preserves_response_status_and_counts_both_outputs() -> None:
    data = failure(
        "ls", "Exit code 2\né", tool_response={"exit_code": 1, "stdout": "x"}
    )
    parsed = json.loads(tool_calls.line(data))

    assert parsed["exit_code"] == 1
    assert parsed["output_bytes"] == len("xé".encode())


@pytest.mark.parametrize("flag", ["truncated", "interrupted"])
def test_cut_is_set_when_the_output_was_cut_or_interrupted(flag: str) -> None:
    assert json.loads(tool_calls.line(payload("ls", **{flag: True})))["cut"] is True


@pytest.mark.parametrize(
    ("command", "head"),
    [
        ("bazelisk test //factory/cli:x", "bazelisk test"),
        ("git --no-pager log -3", "git"),
        ("cat secrets.txt", "cat"),
        ("/bin/ls -la", "ls"),
        ("TOKEN=hunter2 gh pr view 5", "gh pr"),
        ("echo 'unterminated", "echo"),
    ],
)
def test_head_is_program_and_a_known_subcommand(command: str, head: str) -> None:
    assert json.loads(tool_calls.line(payload(command)))["head"] == head


def test_line_omits_argument_environment_and_output_text() -> None:
    data = payload(
        f"API_KEY={MARKER} curl -H 'Authorization: {MARKER}' https://x/{MARKER}",
        stdout=f"out {MARKER}",
        stderr=f"err {MARKER}",
    )

    assert MARKER not in tool_calls.line(data)


def test_missing_response_has_no_exit_and_no_output() -> None:
    data: dict[str, object] = {"tool_input": {"command": "ls"}}

    parsed = json.loads(tool_calls.line(data))
    assert (parsed["exit_code"], parsed["output_bytes"], parsed["cut"]) == (
        None,
        0,
        False,
    )


def test_main_sends_the_line_with_the_run_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[tuple[str | None, dict[str, str], str]] = []

    def record(endpoint: str | None, keys: dict[str, str], body: str) -> None:
        sent.append((endpoint, keys, body))

    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector:4318")
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "tbhb.run.id=run-1")
    monkeypatch.setattr(tool_calls.records, "send", record)
    stdin = json.dumps(payload("git status", stdout="x", exit_code=0))
    monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))

    assert tool_calls.main([], "tbhbdev tool-call") == 0

    endpoint, keys, body = sent[0]
    assert (endpoint, keys) == ("http://collector:4318", {"tbhb.run.id": "run-1"})
    assert json.loads(body)["head"] == "git status"


def test_main_ignores_a_payload_that_is_not_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(*_: object) -> None:
        pytest.fail("sent a line for no call")

    monkeypatch.setattr(tool_calls.records, "send", refuse)
    monkeypatch.setattr(sys, "stdin", io.StringIO("not json"))

    assert tool_calls.main([], "tbhbdev tool-call") == 0
