"""Top-level help parser for ``tbhbdev issue``."""

import argparse

STAGED = frozenset(
    {
        "lint",
        "check",
        "relations-audit",
    }
)

_COMMANDS: tuple[tuple[str, str], ...] = (
    ("amend", "Amend an active Decision ruling and keep it active."),
    ("block", "Block one issue on another."),
    ("check", "Check a live GitHub issue."),
    ("close", "Close an issue."),
    ("comment", "Append a note to owner/repo#N."),
    ("create", "Create and verify a typed GitHub issue."),
    ("decision", "Read and list decision issues."),
    ("edit", "Edit named fields and sections of an issue."),
    ("expire", "End a Decision ruling because it expired."),
    ("link", "Link an issue to a parent, blocker, or duplicate."),
    ("link-sub", "Link a child issue to a parent."),
    ("list", "List issues."),
    ("lint", "Lint a draft or an issue."),
    ("move", "Check a proposed GitHub issue transfer."),
    ("plan", "Read and edit a Plan's members."),
    ("refresh", "Apply event gateway changes to the issue snapshot."),
    ("rehearse", "Rehearse the writer switch from a scenario."),
    ("relations-audit", "Audit issue relations on a snapshot."),
    ("render", "Render the issue snapshot as read-only Markdown notes."),
    ("reopen", "Reopen a closed issue."),
    ("show", "Show one issue."),
    ("supersede", "Replace a Decision ruling with a later one."),
    ("transition", "Set an open issue's Work status."),
    ("unblock", "Remove a blocker between issues."),
    ("unlink-sub", "Unlink a child issue from a parent."),
    ("update", "Update an existing issue."),
    ("verify", "Verify a Defect with reproduction evidence."),
    ("view", "View a GitHub issue."),
    ("withdraw", "End a Decision ruling by withdrawing it."),
)


def run(argv: list[str], prog: str) -> None:
    """Print top-level ``tbhbdev issue`` help and exit."""
    parser = argparse.ArgumentParser(prog=prog, description="Manage issues.")
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in _COMMANDS:
        sub.add_parser(name, help=help_text)
    parser.parse_args(argv)
