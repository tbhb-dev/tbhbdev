"""Sanitize and label failures during run preparation."""

import os
import re
import subprocess  # nosec B404
import time
import unicodedata
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
lazy from collections.abc import Generator

from tbhbdev.agent.model import Invalid

# When a caller measures checkout, collect only the steps it names.
step_seconds: ContextVar[dict[str, float] | None] = ContextVar(
    "step_seconds", default=None
)

PREPARATION_CAUSE_LIMIT = 200
STDERR_LINES = 3
URL_CREDENTIALS = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)[^/\s]*@")
SECRET_DETAIL = re.compile(
    r"(?i)\b(?:gh[pousr]_[\w]+|github_pat_[\w]+)"
    r"|\b(?:authorization[=:]\s*(?:basic|bearer)\s+"
    r"|(?:token|password|secret)[=:]\s*)[^\s,'\"]+"
)
ABSOLUTE_PATH = re.compile(r"(?<![\w:/])/(?:[^\s/'\"]+/)*([^\s/'\"]+)")


class PreparationError(Invalid):
    """Preparation failure that preserves the underlying error category."""

    def __init__(self, message: str, *, category: str) -> None:
        super().__init__(message)
        self.category = category


def preparation_category(
    exc: OSError | ValueError | subprocess.SubprocessError,
) -> str:
    """Classify a preparation failure into a supervisor exit category."""
    if isinstance(exc, PreparationError):
        return exc.category
    if isinstance(exc, Invalid):
        return "invalid"
    if isinstance(exc, subprocess.SubprocessError):
        return "subprocess"
    if isinstance(exc, OSError):
        return "os"
    return "value"


@contextmanager
def preparation_step(step: str) -> Generator[None]:
    measurements = step_seconds.get()
    started = time.monotonic()
    try:
        yield
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        message = f"run preparation failed at {step}: {preparation_cause(exc)}"
        raise PreparationError(message, category=preparation_category(exc)) from None
    finally:
        if measurements is not None and step in measurements:
            measurements[step] += time.monotonic() - started


def preparation_cause(exc: OSError | ValueError | subprocess.SubprocessError) -> str:
    if isinstance(exc, Invalid):
        detail = str(exc)
    elif isinstance(exc, OSError):
        detail = exc.strerror or str(exc)
        if exc.filename is not None:
            detail += f": {Path(os.fsdecode(exc.filename)).name}"
    elif isinstance(exc, subprocess.SubprocessError):
        detail = getattr(exc, "stderr", None) or "git command failed"
        if isinstance(detail, bytes):
            detail = detail.decode(errors="replace")
    else:
        # Other ValueErrors can contain third-party inputs or credential values.
        detail = "invalid value"
    return safe_preparation_detail(detail)


def safe_preparation_detail(detail: str) -> str:
    detail = next(iter(detail.splitlines()), "")
    detail = "".join(c for c in detail if not unicodedata.category(c).startswith("C"))
    detail = URL_CREDENTIALS.sub(r"\1[redacted]@", detail)
    detail = SECRET_DETAIL.sub("[redacted]", detail)
    for value in sorted(set(os.environ.values()) - {""}, key=len, reverse=True):
        detail = detail.replace(value, "[redacted]")
    detail = ABSOLUTE_PATH.sub(r"\1", detail)
    return detail[:PREPARATION_CAUSE_LIMIT] or "cause unavailable"


def safe_stderr_detail(stderr: str) -> str:
    """The last lines of a command's stderr, each one sanitized."""
    lines = [line for line in stderr.splitlines() if line.strip()]
    return "; ".join(safe_preparation_detail(line) for line in lines[-STDERR_LINES:])
