# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""The only shell commands that a review run may use: reading files, Git, and GitHub.

A review judges a change by reading it. CI runs the tests, builds, and linters. This
stops a reviewer's mistake. It isn't a sandbox.
"""

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import override
lazy from collections.abc import Iterator

from tbhbdev.guard.git_command import subcommand
from tbhbdev.guard.refusal import Refusal
from tbhbdev.guard.shell_commands import SHELLS, Scanner, shell_script, skip_prefix

# `tbhbdev.agent.run_stop_hook` sets it for every run.
RUN = "TBHBDEV_RUN_STOP"

# The list. A program that isn't here is refused.
FILES = frozenset({
    "basename", "cat", "cmp", "comm", "cut", "diff", "dirname", "file", "find",
    "grep", "head", "jq", "ls", "nl", "paste", "readlink", "realpath", "rg", "sed",
    "sort", "stat", "tail", "tr", "tree", "uniq", "wc",
})  # fmt: skip
SHELL = frozenset({
    ":", "[", "[[", "break", "case", "cd", "continue", "done", "echo", "esac", "exit",
    "export", "false", "fi", "for", "local", "printf", "pwd", "read", "return", "set",
    "shift", "test", "true", "unset", "wait",
})  # fmt: skip
GIT = frozenset({
    "blame", "cat-file", "diff", "grep", "log", "ls-files", "ls-tree", "merge-base",
    "rev-list", "rev-parse", "show", "show-ref", "status",
})  # fmt: skip
GH = frozenset({
    ("api",), ("query",), ("issue", "list"), ("issue", "view"), ("pr", "checks"),
    ("pr", "diff"), ("pr", "list"), ("pr", "view"), ("run", "view"),
})  # fmt: skip

# Options that make a program on the list run or change something.
REFUSED_OPTIONS = {
    "find": re.compile(r"-(exec|execdir|ok|okdir|delete|fprint0?|fprintf|fls)$"),
    "sed": re.compile(r"-[nErsuz]*i|--in-place"),
    "git": re.compile(r"--(config-env|output|ext-diff|textconv)"),
    "gh": re.compile(r"-[XfF]|--(method|field|raw-field|input|watch)"),
    "rg": re.compile(r"--pre(=|$)"),
    "sort": re.compile(r"-[a-zA-Z]*o|--(output|compress-program)"),
    "tree": re.compile(r"-o"),
}
XARGS_VALUES = {"-n", "-I", "-P", "-L", "-d", "-s"}
REDIRECTION = re.compile(r"\d*&?[<>]")
# One whose file is the next word.
BARE_REDIRECTION = re.compile(r"\d*&?[<>]+&?")

REASON = (
    "refused in a review run: `{}` isn't on the list of commands for reviews. A review "
    "reads the change and runs nothing: no tests, builds, linters or scripts. CI runs "
    "those, so read its results with `gh pr checks`. Allowed: {}; git {}; gh query, gh "
    "api (reads only), gh pr view|diff|list|checks, gh issue view|list, gh run view; "
    "tbhbdev review."
)


@dataclass
class ReadScanner(Scanner):
    """Keep the words around a substitution together, unlike `Scanner`."""

    outer: list[tuple[list[str], list[str]] | None] = field(default_factory=list)

    @override
    def open_nesting(self, kind: str, width: int) -> None:
        """Set the outer command aside, unless a subshell starts here."""
        inside = kind != "(" or "".join(self.word)[-1:] in {"<", ">"}
        self.outer.append((self.words, [*self.word, "$()"]) if inside else None)
        if inside:
            self.words = list[str]()
            self.word = list[str]()
            self.in_word = False
        super().open_nesting(kind, width)

    @override
    def close_nesting(self) -> None:
        """Go back to the outer command, with a stand-in for the output."""
        super().close_nesting()
        outer = self.outer.pop() if self.outer else None
        if outer:
            self.words, self.word = outer
            self.in_word = True

    @override
    def plain(self, char: str) -> None:
        """Read the `&` of `2>&1` and `&>` as a part of the redirection."""
        before = self.text[self.pos - 1 : self.pos] if self.pos else ""
        after = self.text[self.pos + 1 : self.pos + 2]
        if char == "&" and (before in {"<", ">"} or after == ">"):
            self.pos += 1
            self.add(char)
            return
        super().plain(char)


def unwrapped(command: list[str]) -> list[str]:
    """The command without wrappers such as `env`; empty if it runs nothing."""
    if command[0] == "command" and command[1:2] in (["-v"], ["-V"]):
        return []  # It only looks the program up.
    words = command
    while True:
        rest = skip_prefix(words)
        before = words[: len(words) - len(rest)]
        if "xargs" in before and before[-1] in XARGS_VALUES:
            words = ["xargs", *rest[1:]]
        elif rest and REDIRECTION.match(rest[0]):
            words = rest[2 if BARE_REDIRECTION.fullmatch(rest[0]) else 1 :]
        else:
            break
    # A redirection may touch the program's name.
    return [REDIRECTION.split(rest[0])[0], *rest[1:]] if rest else []


def commands(text: str) -> Iterator[list[str]]:
    """The words of each command that the shell would run, without wrappers."""
    for command in ReadScanner(re.sub(r"\$\(\([^()]*\)\)", "0", text)).run():
        words = unwrapped(command)
        script = shell_script(words[1:]) if words and words[0] in SHELLS else None
        if script is not None:
            yield from commands(script)
        elif words:
            yield words


def allowed(words: list[str]) -> bool:
    """Whether the list has this command."""
    program, args = words[0], words[1:]
    refused = REFUSED_OPTIONS.get(program)
    if refused and any(refused.match(word) for word in args):
        return False
    if program == "git":
        at, name = subcommand(words)
        return name in GIT and "-c" not in words[1:at]
    if program == "gh":
        return tuple(args[:1]) in GH or tuple(args[:2]) in GH
    if program == "tbhbdev":
        return args[:1] == ["review"]
    return program in FILES or program in SHELL


def refusal(text: str) -> Refusal | None:
    """Why a review may not run this shell text; None if it may."""
    for words in commands(text):
        if not allowed(words):
            shown = " ".join(words[:3])[:80]
            listed = " ".join(sorted(FILES)), "|".join(sorted(GIT))
            return Refusal("review-command", REASON.format(shown, *listed))
    return None


def verdict(text: str) -> Refusal | None:
    """In a review run, judge the shell text and record it; None anywhere else."""
    run = json.loads(os.environ.get(RUN) or "{}")
    if run.get("profile") != "review" or not text.strip():
        return None
    refused = refusal(text)
    if record := run.get("commands"):
        line = {"time": int(time.time()), "command": text, "refused": bool(refused)}
        with Path(record).open("a", encoding="utf-8") as log:
            log.write(json.dumps(line) + "\n")
    return refused
