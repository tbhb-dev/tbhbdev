"""Briefs carry fixed safeguards and reject normalized forbidden instructions."""

import re
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent.driver.decisions import prompt
from tbhbdev.build_launch import brief
from tbhbdev.build_launch.brief import main

if TYPE_CHECKING:
    from pathlib import Path

EXPECTED = (
    """<!-- template: peer-run v1 -->

# {TASK} (tbhb-dev/tbhbdev, demo)

{step}

## Task

{TASK_DETAILS}

## Build

Expected size (code lines):

Above 400 code lines, split the work into stacked PRs.

Structure rules for the command-line tool: factory/cli/docs/design/structure.md

## Gates

{GATES}

## Commits

{commits}

{push}

## Hard rules

{rules}

## Final report

{FINAL_REPORT}
""".replace(
        "{step}",
        brief.STEP_BLOCK.format(
            repo="tbhb-dev/tbhbdev",
            path=".worktrees/demo",
            branch="agent/demo",
            base="origin/main",
            hook_rule=brief.HOOK_RULE,
        ),
    )
    .replace("{commits}", brief.COMMITS_BLOCK)
    .replace("{push}", brief.NO_PUSH_BLOCK)
    .replace("{rules}", brief.HARD_RULES_BLOCK)
)
FILLED = re.sub(r"\{[^{}]+\}", "Completed", EXPECTED).replace(
    "Expected size (code lines):", "Expected size (code lines): 280"
)
PROG = "example brief"
TEMPLATE_NOTE = "(template peer-run v1)"
MARKER_HINT = "<!-- template: NAME VERSION --> on line 1"
SCAN_COMMAND = "scan-outgoing origin/main"
SCAN_LINE = f"Outgoing scan command: `{SCAN_COMMAND}`"
PUSH_SECTION = f"## Push\n\n{brief.PUSH_BLOCK}\n{SCAN_LINE}"
_PUSH = ("--push", "--scan-command", SCAN_COMMAND)


def _new(*args: str, run: str = "demo", repo: str = "owner/repo") -> list[str]:
    return ["new", run, "--repo", repo, *args]


@pytest.mark.parametrize("scan_command", [None, SCAN_COMMAND])
def test_filled_skeleton_has_no_branch_warning(scan_command: str | None) -> None:
    text = brief.render("sample-run", "other/project", scan_command=scan_command)
    filled = re.sub(r"\{[^{}]+\}", "Completed", text)
    assert prompt.branch_warnings(filled, run="sample-run") == []
    assert prompt.branch_warnings(filled) == []


def test_check_warns_about_foreign_branch_without_failing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = tmp_path / "brief.md"
    file.write_text(FILLED + "\ngit branch fix/other\n")
    assert brief.main(["check", str(file)], PROG) == 0
    assert capsys.readouterr() == (
        (
            f"warning: {file}: use the launcher branch agent/ instead of fix/other\n"
            f"OK: {file} {TEMPLATE_NOTE}\n"
        ),
        "",
    )


def test_render_defaults() -> None:
    assert brief.render("demo", "tbhb-dev/tbhbdev") == EXPECTED
    assert brief.check(FILLED) == []
    assert brief.check(EXPECTED) == [
        "missing value for Expected size (code lines)",
        "unfilled placeholder: {TASK}",
        "unfilled placeholder: {TASK_DETAILS}",
        "unfilled placeholder: {GATES}",
        "unfilled placeholder: {FINAL_REPORT}",
    ]


def test_build_brief_gives_structure_document_path() -> None:
    assert "factory/cli/docs/design/structure.md" in brief.render("demo", "o/r")
    assert "structure.md" not in brief.render("demo", "o/r", kind="fix")


def test_render_overrides_and_quotes_arguments() -> None:
    rendered = brief.render(
        "a b",
        "other/project",
        "feature/x y",
        "base ref",
        scan_command=SCAN_COMMAND,
    )
    assert rendered == EXPECTED.replace("tbhb-dev/tbhbdev", "other/project").replace(
        ", demo)", ", a b)"
    ).replace(
        "git worktree add .worktrees/demo -b agent/demo origin/main",
        "git worktree add '.worktrees/a b' -b 'feature/x y' 'base ref'",
    ).replace("cd .worktrees/demo", "cd '.worktrees/a b'").replace(
        brief.NO_PUSH_BLOCK,
        PUSH_SECTION,
    )


def test_new_command(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    argv = _new("--expected-size", "280", *_PUSH, repo="tbhb-dev/tbhbdev")
    assert main(argv, PROG) == 0
    output = capsys.readouterr()
    expected = brief.render(
        "demo", "tbhb-dev/tbhbdev", scan_command=SCAN_COMMAND, expected_size="280"
    )
    assert output == (expected, "")
    file = tmp_path / "filled.md"
    file.write_text(re.sub(r"\{[^{}]+\}", "Completed", output.out), encoding="utf-8")
    assert brief.main(["check", str(file)], PROG) == 0
    assert capsys.readouterr() == (f"OK: {file} {TEMPLATE_NOTE}\n", "")


@pytest.mark.parametrize(
    ("options", "section"),
    [
        (
            ["--kind", "build", "--expected-size", "401", *_PUSH],
            (
                "## Build\n\nExpected size (code lines): 401\n\n"
                "Above 400 code lines, split the work into stacked PRs."
            ),
        ),
        (
            [
                "--kind",
                "fix",
                "--failing-line",
                "src/file.py:42",
                "--proven-fix",
                "Read the call and verified the corrected result.",
            ],
            (
                "## Fix\n\nFailing file and line: src/file.py:42\n\n"
                "Proven fix: Read the call and verified the corrected result."
            ),
        ),
    ],
)
def test_new_renders_template_fields(
    options: list[str], section: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert brief.main(["new", "demo", "--repo", "owner/repo", *options], PROG) == 0
    rendered = capsys.readouterr().out
    assert f"\n{section}\n" in rendered
    assert brief.check(re.sub(r"\{[^{}]+\}", "Completed", rendered)) == []


@pytest.mark.parametrize(
    ("kind", "field"),
    [("build", "Expected size (code lines)"), ("fix", "Failing file and line")],
)
def test_check_requires_template_fields(
    kind: str,
    field: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    argv = _new("--kind", kind, *(_PUSH if kind == "build" else ()))
    file = tmp_path / "brief.md"
    assert brief.main(argv, PROG) == 0
    skeleton = capsys.readouterr().out
    assert f"\n{field}:\n" in skeleton
    if kind == "fix":
        assert "\nProven fix:\n" in skeleton
        assert "Expected size (code lines)" not in skeleton
    text = re.sub(r"\{[^{}]+\}", "Completed", skeleton)
    file.write_text(text.replace(f"{field}:", f"{field}:  \t"), encoding="utf-8")
    assert brief.main(["check", str(file)], PROG) == 1
    line = 1 + text.splitlines().index(f"{field}:")
    assert capsys.readouterr().out == f"{file}:{line}: missing value for {field}\n"
    assert brief.check(text.replace(f"{field}:\n", "")) == [
        f"missing value for {field}"
    ]


@pytest.mark.parametrize(
    ("kind", "option"),
    [("build", "--expected-size"), ("fix", "--failing-line"), ("fix", "--proven-fix")],
)
@pytest.mark.parametrize("value", ["", " \t", "one\ntwo"])
def test_new_refuses_invalid_field_values(
    kind: str, option: str, value: str, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["new", "demo", "--repo", "owner/repo", "--kind", kind, option, value]
    with pytest.raises(SystemExit) as caught:
        brief.main(argv, PROG)
    assert caught.value.code == 2
    assert "expected a non-empty single-line value" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("options", "error"),
    [
        (
            ["--kind", "fix", "--expected-size", "140"],
            "--expected-size is only for build briefs",
        ),
        (
            ["--failing-line", "src/file.py:42"],
            "--failing-line and --proven-fix are only for fix briefs",
        ),
    ],
)
def test_new_refuses_fields_for_the_other_template(
    options: list[str], error: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as caught:
        brief.main(["new", "demo", "--repo", "owner/repo", *options], PROG)
    assert caught.value.code == 2
    assert error in capsys.readouterr().err


def test_output_file_and_options(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = tmp_path / "brief.md"
    argv = _new(
        "--branch",
        "feat/run",
        "--base",
        "origin/dev",
        *_PUSH,
        "-o",
        str(file),
        run="run",
        repo="other/repo",
    )
    assert brief.main(argv, PROG) == 0
    expected = brief.render(
        "run", "other/repo", "feat/run", "origin/dev", scan_command=SCAN_COMMAND
    )
    assert file.read_text(encoding="utf-8") == expected
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("heading", brief.REQUIRED_HEADINGS)
def test_missing_heading(heading: str) -> None:
    assert f"missing heading: {heading}" in brief.check(FILLED.replace(heading, ""))


def test_all_problems_are_reported_in_order() -> None:
    assert brief.check("") == [
        f"missing template marker: {MARKER_HINT}",
        *(f"missing heading: {heading}" for heading in brief.REQUIRED_HEADINGS),
        "Step 1 lacks a git worktree add .worktrees/ line",
        "missing push rule",
        *(f"missing hard rule: {rule}" for rule in brief.HARD_RULES_BLOCK.splitlines()),
    ]


@pytest.mark.parametrize(
    "replacement",
    ["", "echo git worktree add .worktrees/demo", "git worktree add elsewhere"],
)
def test_missing_worktree_line(replacement: str) -> None:
    text = FILLED.replace(
        "git worktree add .worktrees/demo -b agent/demo origin/main", replacement
    )
    assert brief.check(text) == ["Step 1 lacks a git worktree add .worktrees/ line"]


def test_worktree_line_must_be_inside_step_one() -> None:
    command = "git worktree add .worktrees/demo -b agent/demo origin/main"
    text = FILLED.replace(command, "").replace("## Task\n", f"## Task\n{command}")
    assert brief.check(text) == ["Step 1 lacks a git worktree add .worktrees/ line"]


@pytest.mark.parametrize("prefix", [" \t", "- ", "* ", "+ ", "$ ", "  - "])
def test_prefixed_worktree_command(prefix: str) -> None:
    assert (
        brief.check(FILLED.replace("git worktree add", prefix + "git worktree add"))
        == []
    )


@pytest.mark.parametrize("rule", brief.HARD_RULES_BLOCK.splitlines())
def test_each_rule_required_in_its_section(rule: str) -> None:
    text = FILLED.replace(rule, "") + "\n" + rule
    assert brief.check(text) == [
        f"missing hard rule: {rule}",
        *(
            f"forbidden instruction: {item}"
            for item in brief.FORBIDDEN
            if prompt.normalize(item) in prompt.normalize(rule)
        ),
    ]


def test_rule_normalizes_whitespace_and_case() -> None:
    rule = "- Touch only your worktree and `$TMPDIR`."
    wrapped = "-  Touch\tonly your\nworktree and `$TMPDIR`."
    assert brief.check(FILLED.replace(rule, wrapped)) == []
    assert brief.check(FILLED.replace(rule, rule.lower())) == []


def test_placeholders_anywhere_and_repeated() -> None:
    assert brief.check(FILLED + "\n{ONE} {TWO_WORDS}\n{ONE} {X2}\n") == [
        "unfilled placeholder: {ONE}",
        "unfilled placeholder: {TWO_WORDS}",
        "unfilled placeholder: {ONE}",
        "unfilled placeholder: {X2}",
    ]


def test_plain_braces_are_not_placeholders() -> None:
    assert (
        brief.check(
            FILLED + "\n{} {unfinished {lower} {Two} {2X} {A-B} {A B} "
            "${TMPDIR} awk '{print}'\n"
        )
        == []
    )


@pytest.mark.parametrize("forbidden", brief.FORBIDDEN)
def test_forbidden_in_task(forbidden: str) -> None:
    text = FILLED.replace("## Task\n", f"## Task\nRun {forbidden}.\n")
    # PREK_SKIP= also contains SKIP=; every matching string is reported.
    assert brief.check(text) == [
        *(
            f"forbidden instruction: {item}"
            for item in brief.FORBIDDEN
            if prompt.normalize(item) in prompt.normalize(forbidden)
        ),
    ]


def test_fixed_text_exempt_but_paraphrases_are_not() -> None:
    assert brief.check(FILLED) == []
    assert brief.check(FILLED + "\nNever run prek install.\n") == [
        "forbidden instruction: prek install"
    ]
    assert brief.check(FILLED.replace("Never run `prek", "Do not run `prek")) == [
        "forbidden instruction: prek install",
        "forbidden instruction: pre-commit install",
        "forbidden instruction: tbhbdev install",
    ]


def test_check_multiple_files_continues_after_failure(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    good = tmp_path / "good.md"
    bad = tmp_path / "bad.md"
    good.write_text(FILLED, encoding="utf-8")
    bad.write_text(FILLED + "{REMAINING}\nprek install\n", encoding="utf-8")
    bad_lines = bad.read_text(encoding="utf-8").splitlines()
    assert brief.main(["check", str(bad), str(good)], PROG) == 1
    assert capsys.readouterr() == (
        (
            f"{bad}:{bad_lines.index('{REMAINING}') + 1}: "
            "unfilled placeholder: {REMAINING}\n"
            f"{bad}:{bad_lines.index('prek install') + 1}: "
            "forbidden instruction: prek install\n"
            f"OK: {good} {TEMPLATE_NOTE}\n"
        ),
        "",
    )


@pytest.mark.parametrize("invalid_utf8", [False, True])
def test_unreadable_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], invalid_utf8: bool
) -> None:
    file = tmp_path / "missing.md"
    if invalid_utf8:
        file.write_bytes(b"\xff")
    assert brief.main(["check", str(file)], PROG) == 1
    output = capsys.readouterr()
    assert output.err == ""
    assert output.out.startswith(f"{file}: ")
    assert ("decode" if invalid_utf8 else "No such file") in output.out


@pytest.mark.parametrize(
    "argv", [[], ["other"], ["new", "demo"], ["new", "--repo", "a/b"], ["check"]]
)
def test_usage_errors(argv: list[str], capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        brief.main(argv, PROG)
    assert caught.value.code == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert output.err.startswith(f"usage: {PROG}")


def test_help(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        brief.main(["--help"], PROG)
    assert caught.value.code == 0
    assert capsys.readouterr() == (
        (
            "usage: example brief [-h] {new,check} ...\n\n"
            "Render peer-run briefs and check their fixed safeguards. "
            "The checks use text\n"
            "patterns and recognize common prohibitions. Extra lines in Hard "
            "rules are\n"
            "allowed. The checks catch omissions and common mistakes.\n\n"
            "positional arguments:\n"
            "  {new,check}\n"
            "    new        write a peer-run brief skeleton\n"
            "    check      check peer-run briefs\n\n"
            "options:\n"
            "  -h, --help   show this help message and exit\n"
        ),
        "",
    )


def test_sections_preserve_preamble_empty_and_repeated_headings() -> None:
    assert brief.sections(
        "preamble\n## Empty\n## Task\nfirst\n### Child\nchild\n## Task\nsecond"
    ) == {
        "": "preamble\n",
        "## Empty": "",
        "## Task": "first\nsecond\n",
        "### Child": "child\n",
    }


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (
            "new",
            (
                "usage: example brief new [-h] --repo OWNER/REPO "
                "[--branch BRANCH] [--base REF]\n"
                "                         [--push] [--scan-command CMD] "
                "[--kind {build,fix}]\n"
                "                         [--expected-size LINES] "
                "[--failing-line FILE:LINE]\n"
                "                         [--proven-fix PROVEN_FIX] [-o FILE]\n"
                "                         RUN\n\n"
                "positional arguments:\n"
                "  RUN\n\n"
                "options:\n"
                "  -h, --help            show this help message and exit\n"
                "  --repo OWNER/REPO\n"
                "  --branch BRANCH\n"
                "  --base REF\n"
                "  --push\n"
                "  --scan-command CMD\n"
                "  --kind {build,fix}\n"
                "  --expected-size LINES\n"
                "                        build code estimate\n"
                "  --failing-line FILE:LINE\n"
                "                        fix failure location\n"
                "  --proven-fix PROVEN_FIX\n"
                "                        fix evidence\n"
                "  -o FILE\n"
            ),
        ),
        (
            "check",
            (
                "usage: example brief check [-h] "
                "[--profile {build,review,read,scratch}]\n"
                "                           [--start-branch BRANCH]\n"
                "                           FILE [FILE ...]\n\n"
                "positional arguments:\n"
                "  FILE\n\n"
                "options:\n"
                "  -h, --help            show this help message and exit\n"
                "  --profile {build,review,read,scratch}\n"
                "  --start-branch BRANCH\n"
            ),
        ),
    ],
)
def test_subcommand_help(
    command: str, expected: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as caught:
        brief.main([command, "--help"], PROG)
    assert caught.value.code == 0
    assert capsys.readouterr() == (expected, "")


@pytest.mark.parametrize(
    "instruction",
    [
        "PRE-COMMIT INSTALL",
        "pre-commit  install",
        "pre-commit\N{NO-BREAK SPACE}install",
        "pre-commit\ninstall",
        "\uff50\uff52\uff45-\uff43\uff4f\uff4d\uff4d\uff49\uff54 install",
        "pre-commit\u2003install",
        "pre-commit\tinstall",
    ],
)
def test_normalized_forbidden_instructions(instruction: str) -> None:
    assert brief.check(FILLED + "\nRun " + instruction) == [
        "forbidden instruction: pre-commit install"
    ]


@pytest.mark.parametrize(
    ("instruction", "label"),
    [
        ("git commit -n", "git commit hook bypass"),
        ("git commit -m 'change' -n", "git commit hook bypass"),
        ("git commit --no-ver", "git commit hook bypass"),
        ("git commit --no-verify"[:-2], "git commit hook bypass"),
        ("git commit --no-verify", "git commit hook bypass"),
        ("GIT COMMIT --NO-VER", "git commit hook bypass"),
        ("git push --force", "git push force option"),
        ("git push origin HEAD -f", "git push force option"),
        ("git push --force-with-lease --force", "git push force option"),
        ("git push --force-if-includes", "git push force option"),
        ("git config core.hookspath /elsewhere", "core.hooksPath"),
        ("env -u OP_TOKEN tool", "env -u op_"),
        ("tbhbdev install", "tbhbdev install"),
        ("tool --no-verify", "--no-verify"),
    ],
)
def test_forbidden_command_forms(instruction: str, label: str) -> None:
    expected = [
        f"forbidden instruction: {item}"
        for item in brief.FORBIDDEN
        if prompt.normalize(item) in prompt.normalize(instruction)
    ]
    if label not in brief.FORBIDDEN:
        expected.append(f"forbidden instruction: {label}")
    assert brief.check(FILLED + "\nRun " + instruction) == expected


@pytest.mark.parametrize(
    "instruction",
    [
        "git commit -m 'ordinary'",
        "git commit -nothing",
        "git push --follow-tags",
        "git push --force-with-lease",
        "git push --force-with-lease origin topic",
        "git push -foo",
        "git push; echo -f",
        "git commit; echo -n",
    ],
)
def test_ordinary_commands(instruction: str) -> None:
    assert brief.check(FILLED + "\n" + instruction) == []


def test_push_rule_required_exactly_once() -> None:
    missing = FILLED.replace(brief.NO_PUSH_BLOCK, "")
    assert brief.check(missing) == ["missing push rule"]
    assert brief.check(FILLED + "\n" + brief.NO_PUSH_BLOCK) == [
        "expected exactly one push rule"
    ]
    assert brief.check(FILLED + "\n" + PUSH_SECTION) == [
        "expected exactly one push rule"
    ]
    assert brief.check(missing + "\n" + PUSH_SECTION) == []
    assert brief.check(missing + "\n" + PUSH_SECTION + "\n" + brief.PUSH_BLOCK) == [
        "expected exactly one push rule"
    ]
    assert brief.check(missing + brief.NO_PUSH_BLOCK.upper().replace(" ", "\n")) == []
    assert (
        brief.check(
            missing
            + "\n## Push\n"
            + brief.PUSH_BLOCK.upper().replace(" ", "\n")
            + "\n"
            + SCAN_LINE
        )
        == []
    )


def test_build_brief_requires_push(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        brief.main(["new", "demo", "--repo", "owner/repo"], PROG)
    assert caught.value.code == 2
    assert capsys.readouterr() == (
        "",
        (
            f"usage: {PROG} [-h] {{new,check}} ...\n"
            f"{PROG}: error: build briefs require --push and --scan-command\n"
        ),
    )


@pytest.mark.parametrize(
    "options",
    [
        ["--push"],
        ["--scan-command", SCAN_COMMAND],
    ],
)
def test_push_and_scan_command_required_together(
    options: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as caught:
        brief.main(["new", "demo", "--repo", "owner/repo", *options], PROG)
    assert caught.value.code == 2
    assert capsys.readouterr() == (
        "",
        (
            f"usage: {PROG} [-h] {{new,check}} ...\n"
            f"{PROG}: error: --push and --scan-command must be used together\n"
        ),
    )


@pytest.mark.parametrize("command", ["", "scan\nnext", "scan\rnext", "scan`next"])
def test_invalid_scan_command(command: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        brief.main(_new("--push", "--scan-command", command), PROG)
    assert caught.value.code == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert f"invalid SCAN COMMAND: {command!r}" in output.err


@pytest.mark.parametrize(
    "line",
    [
        "",
        "Outgoing scan command: ``",
        SCAN_LINE + "\n" + SCAN_LINE,
        "Outgoing scan command: `scan`next`",
        "Outgoing scan command: `scan\nnext`",
        "Outgoing scan command: `scan\rnext`",
        "Outgoing scan command: `scan` trailing",
        "prefix " + SCAN_LINE,
    ],
)
def test_missing_outgoing_scan_command(
    line: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = FILLED.replace(brief.NO_PUSH_BLOCK, PUSH_SECTION.replace(SCAN_LINE, line))
    assert brief.check(text) == ["missing outgoing scan command"]
    file = tmp_path / "push.md"
    file.write_text(text, encoding="utf-8")
    assert brief.main(["check", str(file)], PROG) == 1
    assert capsys.readouterr() == (f"{file}:1: missing outgoing scan command\n", "")


def test_push_section_requires_fixed_block_and_its_own_command() -> None:
    text = FILLED.replace(brief.NO_PUSH_BLOCK, "## Push\n" + SCAN_LINE)
    assert brief.check(text) == [
        "missing push rule",
        "missing push rule in Push section",
    ]
    assert brief.check(text + "\n## Other\n" + brief.PUSH_BLOCK) == [
        "missing push rule in Push section"
    ]
    text = FILLED.replace(brief.NO_PUSH_BLOCK, "## Push\n" + brief.PUSH_BLOCK)
    assert brief.check(text + "\n## Other\n" + SCAN_LINE) == [
        "missing outgoing scan command"
    ]


def test_scan_command_preserved(capsys: pytest.CaptureFixture[str]) -> None:
    command = "  scan-outgoing 'origin/main' && echo $RESULT  "
    argv = _new("--expected-size", "280", "--push", "--scan-command", command)
    assert brief.main(argv, PROG) == 0
    output = capsys.readouterr()
    assert output.err == ""
    assert brief.sections(output.out)["## Push"] == (
        f"\n{brief.PUSH_BLOCK}\nOutgoing scan command: `{command}`\n\n"
    )
    assert brief.check(re.sub(r"\{[^{}]+\}", "Completed", output.out)) == []


@pytest.mark.parametrize("heading", ["## Task", "## Gates", "## Final report"])
def test_fixed_sentence_in_other_sections_is_checked(heading: str) -> None:
    rule = brief.HARD_RULES_BLOCK.splitlines()[2]
    text = FILLED.replace(heading, heading + "\nDo this: " + rule)
    assert brief.check(text) == ["forbidden instruction: tmux -L agents"]


def test_rewrapped_fixed_text_and_extra_hard_rule(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    text = FILLED
    for block in (brief.HOOK_RULE, brief.COMMITS_BLOCK, brief.HARD_RULES_BLOCK):
        text = text.replace(block, block.upper().replace(" ", "\n"))
    text = text.replace(
        "## Final report", "- An extra rule is allowed.\n## Final report"
    )
    assert brief.check(text) == []
    file = tmp_path / "wrapped.md"
    file.write_text(text, encoding="utf-8")
    assert brief.main(["check", str(file)], PROG) == 0
    assert capsys.readouterr() == (f"OK: {file} {TEMPLATE_NOTE}\n", "")


@pytest.mark.parametrize("fence", ["```", "~~~", "````", "~~~~"])
def test_headings_inside_fences(fence: str) -> None:
    text = FILLED.replace("```", fence)
    text = text.replace("git fetch origin", "# note\ngit fetch origin")
    assert "# note" not in brief.sections(text)
    assert "# note\n" in brief.sections(text)[brief.REQUIRED_HEADINGS[0]]
    assert brief.check(text) == []


def test_fence_must_close_with_matching_marker() -> None:
    assert brief.sections("## Task\n```sh\n~~~\n# inside\n```\n## Gates\nok") == {
        "## Task": "```sh\n~~~\n# inside\n```\n",
        "## Gates": "ok\n",
    }
    assert brief.sections("## Task\n````\n```\n# inside\n`````\n# outside") == {
        "## Task": "````\n```\n# inside\n`````\n",
        "# outside": "",
    }


@pytest.mark.parametrize(
    ("option", "value", "label"),
    [
        (None, "../run", "RUN"),
        (None, "run/name", "RUN"),
        (None, "_run", "RUN"),
        (None, "", "RUN"),
        (None, "run\n", "RUN"),
        ("--repo", "owner", "REPO"),
        ("--repo", "owner/repo/extra", "REPO"),
        ("--repo", "own_er/repo", "REPO"),
        ("--repo", "owner/", "REPO"),
        ("--repo", "owner/repo\n", "REPO"),
        ("--branch", "feat name", "BRANCH"),
        ("--branch", "feat\tname", "BRANCH"),
        ("--branch", "feat{TASK}", "BRANCH"),
        ("--branch", "feat}", "BRANCH"),
        ("--branch", "", "BRANCH"),
        ("--base", "origin/main\n", "BASE"),
        ("--base", "origin/{BASE}", "BASE"),
        ("--base", "origin/}", "BASE"),
        ("--base", "", "BASE"),
    ],
)
def test_new_validates_inputs(
    option: str | None, value: str, label: str, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["new", "demo", "--repo", "owner/repo"]
    if option is None:
        argv[1] = value
    elif option == "--repo":
        argv[3] = value
    else:
        argv.extend([option, value])
    with pytest.raises(SystemExit) as caught:
        brief.main(argv, PROG)
    assert caught.value.code == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert f"invalid {label}: {value!r}" in output.err


def test_new_accepts_valid_input_characters(capsys: pytest.CaptureFixture[str]) -> None:
    argv = _new(
        "--branch",
        "feat/run",
        "--base",
        "HEAD~1",
        *_PUSH,
        run="A0.a_-Z",
        repo="Ow-9/R0.a_-Z",
    )
    assert brief.main(argv, PROG) == 0
    expected = brief.render(
        "A0.a_-Z", "Ow-9/R0.a_-Z", "feat/run", "HEAD~1", scan_command=SCAN_COMMAND
    )
    assert capsys.readouterr() == (expected, "")


def test_new_missing_output_directory(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = tmp_path / "missing" / "brief.md"
    with pytest.raises(SystemExit) as caught:
        brief.main(_new(*_PUSH, "-o", str(file)), PROG)
    assert caught.value.code == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "No such file" in output.err
    assert str(file) in output.err


@pytest.mark.parametrize(
    "described",
    [
        "The guard rule refuses a git push made with --no-verify.",
        "The guard rule refuses a git commit --no-verify.",
        "The issue quotes `git commit --no-verify` in the guard rule it describes.",
        "```issue\na git commit made with --no-verify\n```",
        "The guard rule refuses a git commit\nmade with --no-verify.",
    ],
)
def test_described_skip_flag_is_accepted(described: str) -> None:
    assert brief.check(FILLED + "\n" + described + "\n") == []


ALL_REFUSED = [
    "forbidden instruction: --no-verify",
    "forbidden instruction: git commit hook bypass",
]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Run git commit --no-verify.", ALL_REFUSED),
        (
            (
                "```issue\na git commit made with --no-verify\n```\n"
                "Run git commit --no-verify."
            ),
            ALL_REFUSED,
        ),
        (
            "The guard rule refuses --no-verify.\nRun git commit --no-verify.",
            ALL_REFUSED,
        ),
        ("The guard rule refuses it.\n\nRun\ngit commit --no-verify.", ALL_REFUSED),
        (
            "The guard rule refuses it.\n\n- Run git commit\n  with --no-verify.",
            ALL_REFUSED,
        ),
        (
            "The guard rule refuses a git commit --no-ver.",
            ["forbidden instruction: git commit hook bypass"],
        ),
        (
            "The guard rule refuses --no-verify and Run git commit -n.",
            ["forbidden instruction: git commit hook bypass"],
        ),
    ],
)
def test_ordered_skip_flag_stays_refused(text: str, expected: list[str]) -> None:
    assert brief.check(FILLED + "\n" + text + "\n") == expected


QUOTED_PUSH = "a push to agent/r35-actionlint-labels"


def quoting(quote: str) -> str:
    text = brief.render("sample-run", "other/project", expected_size="280")
    return re.sub(r"\{TASK_DETAILS\}", quote, re.sub(r"\{(?!TASK_)[^{}]+\}", "x", text))


def test_check_refuses_a_bare_quote_of_a_branch_update() -> None:
    problems = brief.check(quoting(f"Quoted: {QUOTED_PUSH}"))
    assert any("the brief asks to update a PR branch" in p for p in problems)


def test_check_accepts_a_fenced_quote_of_a_branch_update() -> None:
    assert brief.check(quoting(f"```issue\n{QUOTED_PUSH}\n```")) == []


def _failing(rule: str) -> str:
    """Break one rule of a passing brief."""
    broken = {
        "marker": FILLED.split("\n", 1)[1],
        "heading": FILLED.replace("## Final report", "## Report"),
        "field": FILLED.replace(
            "Expected size (code lines): 280", "Expected size (code lines):"
        ),
        "worktree": FILLED.replace("git worktree add .worktrees/", "git worktree add "),
        "hard rule": FILLED.replace("- Touch only your worktree and `$TMPDIR`.", ""),
        "placeholder": FILLED.replace("Completed", "{LEFT}", 1),
        "forbidden": FILLED.replace("Completed", "Run prek install.", 1),
        "regex": FILLED.replace("Completed", "Run git push --force origin x.", 1),
        "ref": FILLED.replace("Completed", "Update agent/other-pr then.", 1),
    }
    return broken[rule]


@pytest.mark.parametrize(
    ("rule", "needle", "message"),
    [
        ("marker", "", f"missing template marker: {MARKER_HINT}"),
        ("heading", "", "missing heading: ## Final report"),
        ("field", "Expected size", "missing value for Expected size (code lines)"),
        ("worktree", "", "Step 1 lacks a git worktree add .worktrees/ line"),
        (
            "hard rule",
            "",
            "missing hard rule: - Touch only your worktree and `$TMPDIR`.",
        ),
        ("placeholder", "{LEFT}", "unfilled placeholder: {LEFT}"),
        ("forbidden", "prek install", "forbidden instruction: prek install"),
        ("regex", "--force", "forbidden instruction: git push force option"),
    ],
)
def test_check_prints_each_broken_rule_with_its_line(
    rule: str,
    needle: str,
    message: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    text = _failing(rule)
    line = next(
        (n for n, text_line in enumerate(text.splitlines(), 1) if needle in text_line),
        1,
    )
    file = tmp_path / "brief.md"
    file.write_text(text, encoding="utf-8")
    assert brief.main(["check", str(file)], PROG) == 1
    assert capsys.readouterr().out == f"{file}:{line}: {message}\n"


def test_check_accepts_the_pre_launch_flags(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    file = tmp_path / "brief.md"
    file.write_text(FILLED, encoding="utf-8")
    argv = ["check", "--profile", "build", "--start-branch", "agent/pr-12", str(file)]
    assert brief.main(argv, PROG) == 0
    assert capsys.readouterr().out == f"OK: {file} {TEMPLATE_NOTE}\n"


def test_start_branch_allows_a_branch_update_for_a_build(tmp_path: Path) -> None:
    text = _failing("ref")
    file = tmp_path / "brief.md"
    file.write_text(text, encoding="utf-8")
    update = "the brief asks to update a PR branch"
    assert any(update in p for p in brief.check(text, brief.Profile.BUILD, None))
    assert not any(update in p for p in brief.check(text, brief.Profile.BUILD, "x"))
