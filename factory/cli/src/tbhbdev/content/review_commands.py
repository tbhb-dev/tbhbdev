# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""The commands that a review may use to read files and write shell text.

`tbhbdev.guard.review_commands` applies them on this host. `allowed_commands`
writes them out for a launch in afakt.
"""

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
# The options that make a program change a file or run something.
REFUSED_OPTIONS = {
    "find": (
        *("-exec", "-execdir", "-ok", "-okdir", "-delete"),
        *("-fprint", "-fprint0", "-fprintf", "-fls"),
    ),
    "rg": ("--pre",),
    "sed": ("-i", "--in-place"),
    "sort": ("-o", "--output", "--compress-program"),
    "tree": ("-o",),
}


def allowed_commands() -> list[dict[str, str | list[str]]]:
    """The list for `harness_settings.allowed_commands` of a launch."""
    entries: list[dict[str, str | list[str]]] = []
    for name in sorted(FILES | SHELL | {"command -v"}):
        entry: dict[str, str | list[str]] = {"command": name}
        if name in REFUSED_OPTIONS:
            entry["refused_options"] = list(REFUSED_OPTIONS[name])
        entries.append(entry)
    return entries
