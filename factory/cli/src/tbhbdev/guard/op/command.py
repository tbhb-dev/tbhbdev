# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Run the 1Password account guard on a harness payload."""

import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev import userconfig
from tbhbdev.guard.op.decision import allowed, message
from tbhbdev.guard.op.edits import writes
from tbhbdev.guard.op.file_calls import file_calls
from tbhbdev.guard.op.shell_calls import shell_calls
from tbhbdev.guard.payload import command_of, deny, tool_of
from tbhbdev.run_telemetry.refusals import send_refusal
from tbhbdev.support.hook_input import read_hook_stdin

if TYPE_CHECKING:
    from collections.abc import Iterator
HOOK = "guard-op"
ADMIN = Path(sys.executable).with_name("tbhb-op-admin")
PLAIN = re.compile(r"[a-zA-Z0-9_./:@%+=,-]+(?: +[a-zA-Z0-9_./:@%+=,-]+)*")


def admin_command(text: str) -> bool:
    """Match the whole raw command, including the installed executable path."""
    return text.startswith(f"{ADMIN} ") and PLAIN.fullmatch(text) is not None


@dataclass
class Check:
    """Remember finds before any config read or other fallible operation."""

    found: str = ""
    account: str = ""
    antigravity: bool = False
    tool: str = "unknown"

    def offenders(self, calls: Iterator[list[str]]) -> set[str]:
        bad: set[str] = set()
        for words in calls:
            self.found = " ".join(words)
            self.account = userconfig.string("op", "account")
            if not allowed(words, self.account):
                bad.add(self.found)
        return bad


def main() -> int:
    """Read a PreToolUse payload and deny new offending invocations."""
    check = Check()
    try:
        data = read_hook_stdin()
        text, check.antigravity = command_of(data)
        check.tool = tool_of(data)
        bad: set[str] = set()
        if check.tool in {"Bash", "shell", "run_command"}:
            if ADMIN.name in text:
                if not admin_command(text):
                    bad.add(ADMIN.name)
            else:
                bad = check.offenders(shell_calls(text))
        for path, before, after in writes(data):
            old = check.offenders(file_calls(path, before))
            bad |= check.offenders(file_calls(path, after)) - old
        if not bad:
            return 0
        reason = message(min(bad), check.account)
    except Exception:  # noqa: BLE001 -- allow only before finding an op call
        if not check.found:
            return 0
        reason = message(check.found, check.account)
    send_refusal(reason.rule, check.tool, HOOK)
    print(deny(reason, antigravity=check.antigravity))
    return 0
