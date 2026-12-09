# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Parse pull request options from argument lists."""

from pathlib import Path

import pytest

from tbhbdev.pull_request.arguments import build_parser
from tbhbdev.pull_request.draft import DRAFT


def test_create_uses_the_default_draft() -> None:
    args = build_parser().parse_args(["create", "--dry-run"])
    assert (args.command, args.draft, args.dry_run) == ("create", DRAFT, True)


def test_edit_reads_a_draft_and_pull_request_number() -> None:
    args = build_parser().parse_args(["edit", "draft.md", "--pr", "7"])
    assert (args.command, args.draft, args.pr) == ("edit", Path("draft.md"), 7)


def test_triage_is_a_usage_error() -> None:
    with pytest.raises(SystemExit) as exit_info:
        build_parser().parse_args(["triage", "7"])
    assert exit_info.value.code == 2


def test_retitle_reads_a_pull_request_number_and_a_title() -> None:
    args = build_parser().parse_args(["retitle", "7", "refactor: x"])
    assert (args.command, args.pr, args.title) == ("retitle", 7, "refactor: x")
