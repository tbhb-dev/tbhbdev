"""Safe error reporting for worktree preparation failures."""

import os
import subprocess
lazy from pathlib import Path

import pytest

from tbhbdev.agent.model import Invalid
from tbhbdev.agent.worktree import errors as worktree_errors
from tbhbdev.agent.worktree import git as worktree_git
from tbhbdev.support import host_tools
from tbhbdev.testing.builders.agent_host_example import constant


@pytest.mark.parametrize(
    ("error", "cause"),
    [
        (
            Invalid("host executable prek was not found on PATH /usr/bin:/bin"),
            "host executable prek was not found on PATH bin",
        ),
        (
            OSError(13, "Permission denied", "/home/example/private/hooks"),
            "Permission denied: hooks",
        ),
        (
            OSError("cannot read /home/example/private/commondir"),
            "cannot read commondir",
        ),
        (OSError("cannot read /root"), "cannot read root"),
        (OSError(5, "Input/output error"), "Input/output error"),
        (
            OSError(5, "Input/output error", b"/home/example/private/HEAD"),
            "Input/output error: HEAD",
        ),
        (ValueError("sensitive-input"), "invalid value"),
        (subprocess.SubprocessError("sensitive-command"), "git command failed"),
        (subprocess.CalledProcessError(1, "sensitive-command"), "git command failed"),
        (
            subprocess.CalledProcessError(1, "sensitive-command", stderr=""),
            "git command failed",
        ),
        (
            subprocess.CalledProcessError(
                1, "sensitive-command", stderr="fatal: no access\nprivate detail"
            ),
            "fatal: no access",
        ),
        (
            subprocess.TimeoutExpired(
                "sensitive-command", 5, stderr=b"fatal: bad \xff\nprivate detail"
            ),
            "fatal: bad \ufffd",
        ),
        (Invalid("bad\x00\t\x1b\x7f\u200b value"), "bad value"),
        (Invalid(""), "cause unavailable"),
        (Invalid("\x00\x7f"), "cause unavailable"),
        (Invalid("a" * 199), "a" * 199),
        (Invalid("a" * 200), "a" * 200),
        (Invalid("a" * 201), "a" * 200),
    ],
)
def test_preparation_cause(error: Exception, cause: str) -> None:
    with pytest.raises(Invalid) as caught, worktree_errors.preparation_step("example"):
        raise error
    assert str(caught.value) == f"run preparation failed at example: {cause}"
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__ is True


def test_preparation_success_and_unexpected_error() -> None:
    with worktree_errors.preparation_step("example"):
        pass
    message = "unexpected"
    with (
        pytest.raises(RuntimeError, match="unexpected"),
        worktree_errors.preparation_step("example"),
    ):
        raise RuntimeError(message)


@pytest.mark.parametrize(
    ("detail", "expected"),
    [
        (
            "fatal: https://x-access-token:SECRET@github.com/org/repo",
            "fatal: https://[redacted]@github.com/org/repo",
        ),
        (
            "fatal: ssh://SECRET@github.com/org/repo",
            "fatal: ssh://[redacted]@github.com/org/repo",
        ),
        (
            "fatal: https://name:pass@word@github.com/org/repo",
            "fatal: https://[redacted]@github.com/org/repo",
        ),
        ("fatal: https://github.com/org/repo", "fatal: https://github.com/org/repo"),
        ("Authorization: Basic example", "[redacted]"),
        ("Authorization=Bearer example-secret", "[redacted]"),
        (
            "token=example-secret password:example-secret secret=example-secret",
            "[redacted] [redacted] [redacted]",
        ),
        ("ghp_example github_pat_example", "[redacted] [redacted]"),
        ("credential=environment-value", "credential=[redacted]"),
        ("environment-value-long environment-value", "[redacted] [redacted]"),
        ("a-environment-value environment-value", "[redacted] [redacted]"),
        (
            "fatal: " + "a" * 190 + "https://x-access-token:SECRET@github.com/org/repo",
            "fatal: " + "a" * 190 + "htt",
        ),
    ],
)
def test_preparation_redacts_before_truncation(
    monkeypatch: pytest.MonkeyPatch, detail: str, expected: str
) -> None:
    # A controlled environment also proves that empty values leave text intact.
    monkeypatch.setattr(
        os,
        "environ",
        {
            "EXAMPLE_CREDENTIAL": "environment-value",
            "EXAMPLE_LONG_CREDENTIAL": "environment-value-long",
            "EXAMPLE_PREFIXED_CREDENTIAL": "a-environment-value",
            "EXAMPLE_EMPTY": "",
        },
    )
    with pytest.raises(Invalid) as caught, worktree_errors.preparation_step("example"):
        raise subprocess.CalledProcessError(1, "sensitive-command", stderr=detail)
    assert str(caught.value) == f"run preparation failed at example: {expected}"


def test_git_stderr_reaches_preparation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(host_tools, "resolve", constant("/fixed/git"))

    def output(command: list[str], **kwargs: object) -> str:
        assert kwargs["stderr"] == subprocess.PIPE
        raise subprocess.CalledProcessError(
            128,
            command,
            stderr=(
                "fatal: https://x-access-token:SECRET@github.com/org/repo\n"
                "private detail"
            ),
        )

    monkeypatch.setattr(subprocess, "check_output", output)
    with (
        pytest.raises(Invalid) as caught,
        worktree_errors.preparation_step("mirror init"),
    ):
        worktree_git.run(tmp_path, "init", "--bare")
    assert str(caught.value) == (
        "run preparation failed at mirror init: "
        "fatal: https://[redacted]@github.com/org/repo"
    )


@pytest.mark.parametrize(
    ("error", "category"),
    [
        (Invalid("bad"), "invalid"),
        (OSError(13, "Permission denied"), "os"),
        (ValueError("bad"), "value"),
        (subprocess.CalledProcessError(1, "git"), "subprocess"),
    ],
)
def test_preparation_step_preserves_category_across_nesting(
    error: Exception, category: str
) -> None:
    with (
        pytest.raises(worktree_errors.PreparationError) as caught,
        worktree_errors.preparation_step("outer"),
        worktree_errors.preparation_step("inner"),
    ):
        raise error
    assert isinstance(caught.value, Invalid)
    assert caught.value.category == category
