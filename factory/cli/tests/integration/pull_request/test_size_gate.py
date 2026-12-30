"""Size counter and review reads use fakes; no test runs Bazel."""

import argparse
import subprocess
from unittest.mock import Mock, call
lazy from pathlib import Path

import pytest

from tbhbdev.pull_request import attribution as pr_attribution
from tbhbdev.pull_request import command as pr_command
from tbhbdev.pull_request import draft as pr_draft
from tbhbdev.pull_request import draft_io as pr_draft_io
from tbhbdev.pull_request import github as pr_github
from tbhbdev.pull_request import publish as pr_publish
from tbhbdev.pull_request import repository as pr_repository
from tbhbdev.pull_request import size_gate as sg
from tbhbdev.pull_request import sizing as pr_sizing
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.support import tools as support_tools
from tbhbdev.testing.git import git


@pytest.mark.parametrize(
    ("source_lines", "yaml_lines", "expected"),
    [
        (366, 2, sg.SizeCounts(411, 400, 415, 1500, "code")),
        (355, 1098, sg.SizeCounts(400, 400, 1500, 1500, None)),
        (355, 1099, sg.SizeCounts(400, 400, 1501, 1500, "raw")),
        (356, 1099, sg.SizeCounts(401, 400, 1502, 1500, "code")),
    ],
)
def test_size_count_matches_rules_counting(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    source_lines: int,
    yaml_lines: int,
    expected: sg.SizeCounts,
) -> None:
    """CI counts BUILD code too, while exempting prose and generated files."""
    monkeypatch.chdir(tmp_path)

    git(tmp_path, "init", "-q")
    (tmp_path / ".gitattributes").write_text(
        "marked.py linguist-generated\nlocal/** -pr-size\nlocal/counted.py pr-size\n"
    )
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    base = git(tmp_path, "rev-parse", "HEAD")
    for name, content in {
        "source.py": "x = 1\n" * source_lines + "# comment\n\n",
        "BUILD": "x = 1\n" * 9,
        "BUILD.bazel": "x = 1\n" * 9,
        "MODULE.bazel": "x = 1\n" * 9,
        "tool.bzl": "x = 1\n" * 9,
        "config.yaml": "key: value\n" * yaml_lines,
        "readme.md": "prose\n" * 500,
        "uv.lock": "x = 1\n" * 500,
        "vendor/a.py": "x = 1\n" * 500,
        "tests/testdata/a.py": "x = 1\n" * 500,
        "generated.py": "# Code generated; DO NOT EDIT.\n" + "x = 1\n" * 500,
        "marked.py": "x = 1\n" * 500,
        "local/a.py": "x = 1\n" * 500,
        "local/deep/a.py": "x = 1\n" * 500,
        "local/counted.py": "x = 1\n" * 9,
        "binary.py": "\0binary\n",
    }.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "change")
    runner = sg.process.run

    def without_bazel(
        argv: list[str], *, timeout: float, options: sg.process.Options | None
    ) -> sg.process.Result:
        assert "bazel" not in argv[0], "the controller must not start Bazel"
        return runner(argv, timeout=timeout, options=options)

    monkeypatch.setattr(sg.process, "run", without_bazel)
    assert sg.size_counts(base, "HEAD") == expected


@pytest.fixture
def exempt_repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """A change over the limit in api/ and docs/; the base commit's hash."""
    monkeypatch.chdir(tmp_path)
    git(tmp_path, "init", "-q")
    (tmp_path / ".gitattributes").write_text("api/counted.py pr-size\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    base = git(tmp_path, "rev-parse", "HEAD")
    counts = {"api/deep/a.py": 401, "docs/a.py": 402, "api/counted.py": 9}
    for name, lines in counts.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x = 1\n" * lines)
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "change")
    return base


@pytest.mark.parametrize(
    ("patterns", "lines"),
    [("", 812), ("api/**", 411), ("api/**:docs/*.py", 9), ("api/**:docs/*.py:", 9)],
)
def test_variable_exempts_what_gitattributes_does_not_count(
    exempt_repo: str, monkeypatch: pytest.MonkeyPatch, patterns: str, lines: int
) -> None:
    monkeypatch.setenv("PR_SIZE_EXEMPT", patterns)
    counts = sg.size_counts(exempt_repo, "HEAD")
    assert (counts.code_lines, counts.raw_lines) == (lines, lines)


@pytest.mark.parametrize("pattern", ["a b", "a\tb", "a\nb", '"a"', "!a"])
def test_variable_with_a_refused_pattern_names_it(
    exempt_repo: str, monkeypatch: pytest.MonkeyPatch, pattern: str
) -> None:
    monkeypatch.setenv("PR_SIZE_EXEMPT", f"api/**:{pattern}")
    with pytest.raises(sg.SizeCountError) as refusal:
        sg.size_counts(exempt_repo, "HEAD")
    assert str(refusal.value) == (
        "pr_size_count: PR_SIZE_EXEMPT has a pattern with whitespace, "
        f'or with " or ! at its start: {pattern}'
    )


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (
            subprocess.CompletedProcess([], 0, "api/**:docs/**\n", ""),
            (None, "PR_SIZE_EXEMPT exempts api/**:docs/** from the size limit"),
        ),
        (
            subprocess.CompletedProcess([], 0, "docs/**\n", ""),
            (410, "PR_SIZE_EXEMPT exempts docs/** from the size limit"),
        ),
        (
            subprocess.CompletedProcess([], 1, "", "HTTP 403\n"),
            (812, "no exemption from PR_SIZE_EXEMPT: HTTP 403"),
        ),
        (
            SystemExit("gh not found"),
            (812, "no exemption from PR_SIZE_EXEMPT: gh not found"),
        ),
    ],
    ids=["exempts", "still-over", "no-answer", "no-gh"],
)
def test_over_the_limit_asks_github_once(
    exempt_repo: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    answer: subprocess.CompletedProcess[str] | SystemExit,
    expected: tuple[int | None, str],
) -> None:
    lines, note = expected
    monkeypatch.delenv("PR_SIZE_EXEMPT")
    monkeypatch.setattr(pr_sizing, "_size_base", Mock(return_value=(exempt_repo, None)))
    monkeypatch.setattr(pr_tools, "find_tool", Mock(return_value="scc"))
    monkeypatch.setattr(pr_repository, "origin_repository", Mock(return_value="o/r"))
    gh = Mock(side_effect=[answer])
    monkeypatch.setattr(support_tools, "gh", gh)
    checked = pr_draft.Checked([], meta={"base": "main"})
    pr_sizing.check_size(argparse.Namespace(command="create", draft="d.md"), checked)
    why = f"{lines} lines, limit 400: split into stacked PRs"
    assert checked.problems == ([(1, why)] if lines else [])
    assert capsys.readouterr().err == f"{note}\n"
    gh.assert_called_once_with(["variable", "get", "PR_SIZE_EXEMPT", "--repo", "o/r"])


@pytest.mark.parametrize(
    ("failed", "dry_run"), [(None, False), ("code", True)], ids=["within", "dry-run"]
)
def test_github_is_not_asked(
    monkeypatch: pytest.MonkeyPatch, failed: str | None, dry_run: bool
) -> None:
    monkeypatch.delenv("PR_SIZE_EXEMPT")
    counts = sg.SizeCounts(401, 400, 401, 1500, failed)
    monkeypatch.setattr(sg, "size_counts", Mock(return_value=counts))
    monkeypatch.setattr(pr_tools, "git", git_exits())
    monkeypatch.setattr(pr_tools, "find_tool", Mock(return_value="scc"))
    gh = Mock()
    monkeypatch.setattr(support_tools, "gh", gh)
    args = argparse.Namespace(command="create", draft="d.md", dry_run=dry_run)
    pr_sizing.check_size(args, pr_draft.Checked([], meta={"base": "main"}))
    gh.assert_not_called()


@pytest.mark.parametrize("command", ["check", "create"])
@pytest.mark.parametrize(
    "head_branch", ["agent/cleanup-module", "agent/other", "agent/self-exempt"]
)
def test_branch_exemption_uses_the_base_policy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
    head_branch: str,
) -> None:
    monkeypatch.chdir(tmp_path)

    git(tmp_path, "init", "-q")
    policy = tmp_path / ".github/pr-size-exempt-branches.txt"
    policy.parent.mkdir()
    policy.write_text("# Cleanup exemption\n\nagent/cleanup-*")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "base")
    base = git(tmp_path, "rev-parse", "HEAD")
    (tmp_path / "source.py").write_text("x = 1\n" * 401)
    policy.write_text(policy.read_text() + "\nagent/self-exempt\n")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "change")

    monkeypatch.setattr(pr_tools, "git", Mock(return_value=(0, head_branch)))
    monkeypatch.setattr(pr_sizing, "_size_base", Mock(return_value=(base, None)))
    monkeypatch.setattr(pr_tools, "find_tool", Mock(return_value="scc"))
    checked = pr_draft.Checked([], meta={"base": "main"})
    pr_sizing.check_size(argparse.Namespace(command=command, draft="d.md"), checked)

    captured = capsys.readouterr()
    if head_branch == "agent/cleanup-module":
        assert checked.problems == []
        output = (
            "401 code lines, limit 400\n401 raw lines, limit 1500\n"
            f"Branch {head_branch} is exempt from the size limit by "
            ".github/pr-size-exempt-branches.txt\n"
        )
        assert captured == ((output, "") if command == "check" else ("", output))
    else:
        assert checked.problems == [(1, "401 lines, limit 400: split into stacked PRs")]
        assert "is exempt" not in captured.out + captured.err


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("clean", (605, 0, 0)),
        ("handwritten", (605, 500, 500)),
        ("mismatch", (5, 600, 600)),
        ("missing", (0, 600, 605)),
        ("invalid", (0, 600, 606)),
    ],
)
def test_only_verified_imports_are_exempt(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
    expected: tuple[int, int, int],
) -> None:
    def commit(repo: Path, *, base: bool = False) -> str:
        if base:
            repo.mkdir()
            git(repo, "init", "-q")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "test", "--allow-empty")
        return git(repo, "rev-parse", "HEAD")

    source = tmp_path / "source"
    commit(source, base=True)
    (source / "module.py").write_text("copied = 1\n" * 600)
    frozen = commit(source)
    repo = tmp_path / "monorepo"
    base = commit(repo, base=True)
    (repo / "project").mkdir()
    (repo / "project/module.py").write_text(
        ("different = 1\n" if change == "mismatch" else "copied = 1\n") * 600
    )
    if change == "handwritten":
        (repo / "project/extra.py").write_text("handwritten = 1\n" * 500)
    import_map = (
        f'repo = "example/source"\ncommit = "{frozen}"\ndest = "project"\n'
        '[copy]\n"module.py" = "project/module.py"\n'
    )
    if change == "invalid":
        import_map += "[rewrite\n"
    (repo / "project/IMPORT-MAP.toml").write_text(import_map)
    head = commit(repo)
    clone = source if change != "missing" else tmp_path / "absent"
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{clone.as_uri()}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "https://github.com/example/source.git")
    monkeypatch.chdir(repo)
    counts = sg.size_counts(base, head)
    assert (counts.imported_lines, counts.code_lines, counts.raw_lines) == expected
    assert counts.failed == ("code" if expected[1] > 400 else None)


def test_stacked_conflict_counts_against_parent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "commit", "-qm", "root", "--allow-empty")
    source = tmp_path / "source.py"
    build = tmp_path / "BUILD.bazel"
    git(tmp_path, "switch", "-qc", "parent")
    source.write_text("parent = 1\n")
    build.write_text("parent\n")
    git(tmp_path, "add", "source.py", "BUILD.bazel")
    git(tmp_path, "commit", "-qm", "parent work")
    git(tmp_path, "switch", "-q", "main")
    source.write_text("main = 1\n")
    build.write_text("main\n")
    git(tmp_path, "add", "source.py", "BUILD.bazel")
    git(tmp_path, "commit", "-qm", "main work")

    git(tmp_path, "switch", "-qc", "child", "parent")
    with pytest.raises(subprocess.CalledProcessError) as conflict:
        git(tmp_path, "merge", "--no-edit", "main")
    assert conflict.value.returncode == 1
    source.write_text("parent = 1\nmain = 1\n")
    build.write_text("parent\nmain\n")
    git(tmp_path, "add", "source.py", "BUILD.bazel")
    git(tmp_path, "commit", "-qm", "merge main")
    source.write_text("parent = 1\nmain = 1\n" + "child = 1\n" * 10)
    git(tmp_path, "commit", "-qam", "child work")

    with pytest.raises(sg.SizeCountError) as refusal:
        sg.size_counts("parent", "HEAD", default_ref="main")
    assert str(refusal.value) == (
        "pr_size_count: main conflicts with parent in these files:\n"
        "  BUILD.bazel\n"
        "  source.py\n"
        "The parent needs main merged into it first; merge it, then count again."
    )


def _commit_lines(repo: Path, name: str, lines: int) -> str:
    (repo / name).write_text("x = 1\n" * lines)
    git(repo, "add", name)
    git(repo, "commit", "-qm", name)
    return git(repo, "rev-parse", "HEAD")


def _merge_main(repo: Path, subject: str, lines: int) -> str:
    """Advance main past the branch's base, then merge it into the branch."""
    git(repo, "switch", "-q", "upstream")
    tip = _commit_lines(repo, f"main{lines}.py", lines)
    git(repo, "switch", "-q", "change")
    git(repo, "merge", "-q", "--no-ff", "-m", subject, tip)
    return tip


@pytest.mark.parametrize("own", [10, 401])
@pytest.mark.parametrize(
    ("clone", "subjects"),
    [
        ("old", ("chore: merge main", "chore(cli): merge origin/main into change")),
        ("old", ("Merge branch 'main' of github.com:o/r", "chore: bring main into x")),
        ("old", ("Merge remote-tracking branch 'origin/main'", "chore: merge main")),
        ("current", ("chore: sync", "chore: sync again")),
        ("partly fetched", ("chore: sync", "chore: merge main")),
    ],
)
def test_merged_main_lines_are_not_counted(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    clone: str,
    subjects: tuple[str, str],
    own: int,
) -> None:
    monkeypatch.chdir(tmp_path)
    git(tmp_path, "init", "-q", "-b", "upstream")
    start = _commit_lines(tmp_path, "root.py", 1)
    git(tmp_path, "switch", "-qc", "change")
    _commit_lines(tmp_path, "own.py", own)
    first = _merge_main(tmp_path, subjects[0], 500)
    second = _merge_main(tmp_path, subjects[1], 600)
    if clone != "old":
        fetched = second if clone == "current" else first
        git(tmp_path, "update-ref", "refs/remotes/origin/main", fetched)

    counts = sg.size_counts(start, "HEAD")

    assert (counts.code_lines, counts.failed) == (own, "code" if own > 400 else None)


@pytest.mark.parametrize(
    "subject", ["chore: merge stack base", "chore: merge maintenance", "merged"]
)
def test_a_merge_that_does_not_name_main_still_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, subject: str
) -> None:
    monkeypatch.chdir(tmp_path)
    git(tmp_path, "init", "-q", "-b", "upstream")
    start = _commit_lines(tmp_path, "root.py", 1)
    git(tmp_path, "switch", "-qc", "change")
    _merge_main(tmp_path, subject, 500)

    assert sg.size_counts(start, "HEAD").code_lines == 500


@pytest.mark.parametrize(
    ("counts", "problem"),
    [
        (sg.SizeCounts(400, 400, 1500, 1500, None), ""),
        (sg.SizeCounts(401, 400, 1400, 1500, "code"), "401 lines, limit 400"),
        (sg.SizeCounts(401, 400, 1501, 1500, "code"), "401 lines, limit 400"),
        (sg.SizeCounts(100, 400, 1501, 1500, "raw"), "1501 lines, limit 1500"),
    ],
)
@pytest.mark.usefixtures("mock_pr_tools")
def test_pr_check(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    counts: sg.SizeCounts,
    problem: str,
) -> None:
    checked = pr_draft.Checked([])
    lint = Mock(return_value=checked)
    monkeypatch.setattr(pr_draft_io, "read_checked", lint)
    counter = Mock(return_value=counts)
    monkeypatch.setattr(sg, "size_counts", counter)
    monkeypatch.setattr(pr_tools, "git", Mock(return_value=(0, "")))
    monkeypatch.setattr(pr_repository, "base_of", Mock(return_value="main"))
    assert pr_command.command(
        argparse.Namespace(command="check", draft="draft.md"), {}
    ) == bool(problem)
    lint.assert_called_once_with("draft.md")
    counter.assert_called_once_with(
        "refs/remotes/origin/main",
        "HEAD",
        default_ref=None,
        head_branch="",
        scc="/tools/scc",
        git="/tools/git",
    )
    captured = capsys.readouterr()
    assert captured.err == ""
    assert captured.out.startswith(
        f"{counts.code_lines} code lines, limit 400\n"
        f"{counts.raw_lines} raw lines, limit 1500\n"
    )
    if problem:
        assert checked.problems == [(1, f"{problem}: split into stacked PRs")]
        assert captured.out.endswith(f"draft.md:1: {problem}: split into stacked PRs\n")
    else:
        assert captured.out.endswith("OK: the draft conforms\n")


@pytest.mark.usefixtures("mock_pr_tools")
def test_pr_check_refuses_unavailable_count(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(pr_tools, "git", Mock(return_value=(0, "")))
    monkeypatch.setattr(pr_repository, "base_of", Mock(return_value="main"))
    monkeypatch.setattr(
        pr_draft_io, "read_checked", Mock(return_value=pr_draft.Checked([]))
    )
    monkeypatch.setattr(
        sg, "size_counts", Mock(side_effect=sg.SizeCountError("missing target"))
    )
    assert (
        pr_command.command(argparse.Namespace(command="check", draft="draft.md"), {})
        == 1
    )
    captured = capsys.readouterr()
    assert captured.err == "size count unavailable: missing target\n"
    assert captured.out == ""


REAL_TARGET_IS_ORIGIN = pr_repository.target_is_origin


@pytest.fixture
def mock_pr_tools(monkeypatch: pytest.MonkeyPatch) -> None:
    def paths(names: tuple[str, ...], **_options: object) -> dict[str, str]:
        return {name: f"/tools/{name}" for name in names}

    monkeypatch.setattr(support_tools, "find_tools", Mock(side_effect=paths))


@pytest.fixture(autouse=True)
def gh_targets_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    # Set but empty, so a count over the limit doesn't ask GitHub.
    monkeypatch.setenv("PR_SIZE_EXEMPT", "")
    monkeypatch.setattr(pr_repository, "target_is_origin", Mock(return_value=True))


FETCH = ["fetch", "--quiet", "--no-tags", "--no-write-fetch-head", "--refmap="]


def fetch_result(code: int = 0, stderr: str = "") -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess([], code, "", stderr)


@pytest.fixture(autouse=True)
def fetch_succeeds(monkeypatch: pytest.MonkeyPatch) -> Mock:
    run = Mock(return_value=fetch_result())
    monkeypatch.setattr(pr_tools, "run", run)
    return run


def git_exits(code: int = 0) -> Mock:
    """A git mock that exits ``code`` with no output."""
    return Mock(return_value=(code, ""))


@pytest.mark.parametrize("failure", ["count", "over", "base", "missing"])
@pytest.mark.usefixtures("mock_pr_tools")
def test_pr_create_size(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fetch_succeeds: Mock,
    failure: str,
) -> None:
    counts = sg.SizeCounts(401, 400, 500, 1500, "code")
    counter = Mock(return_value=counts)
    if failure == "count":
        counter = Mock(side_effect=sg.SizeCountError("missing target"))
    if failure != "missing":
        monkeypatch.setattr(sg, "size_counts", counter)

    def inspect_git(verb: str, *_args: str) -> tuple[int, str]:
        if verb == "branch":
            return 0, "topic"
        return int(failure == "base"), ""

    git = Mock(side_effect=inspect_git)
    monkeypatch.setattr(pr_tools, "git", git)
    monkeypatch.setattr(pr_repository, "base_of", Mock(return_value="main"))
    monkeypatch.setattr(
        pr_draft_io, "read_checked", Mock(return_value=pr_draft.Checked([]))
    )
    monkeypatch.setattr(pr_attribution, "branch_trailers", Mock(return_value=[]))
    monkeypatch.setattr(pr_publish, "post_text", Mock())
    monkeypatch.setattr(pr_repository, "base_visibility", Mock(return_value="public"))
    post = Mock(return_value=0)
    monkeypatch.setattr(pr_publish, "create_pr", post)
    assert (
        pr_command.command(
            argparse.Namespace(command="create", draft="d.md", dry_run=False), {}
        )
        == 1
    )
    captured = capsys.readouterr()
    post.assert_not_called()
    if failure == "over":
        assert captured.out == "d.md:1: 401 lines, limit 400: split into stacked PRs\n"
    elif failure == "missing":
        assert captured.err == (
            "size count unavailable: pr_size_count: "
            "/tools/scc missing or not executable\n"
        )
    else:
        assert captured.err.startswith("size count unavailable: ")
    fetched = [*FETCH, "origin", "+refs/heads/main:refs/remotes/origin/main"]
    fetch_succeeds.assert_called_once_with(["/tools/git", *fetched])
    if failure in ("count", "over"):
        counter.assert_called_once_with(
            "refs/remotes/origin/main",
            "HEAD",
            default_ref=None,
            head_branch="topic",
            scc="/tools/scc",
            git="/tools/git",
        )
    elif failure == "base":
        counter.assert_not_called()


@pytest.mark.parametrize("command", ["check", "create"])
@pytest.mark.parametrize("imported_lines", [0, 600])
def test_size_reports_verified_imports(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
    imported_lines: int,
) -> None:
    counts = sg.SizeCounts(5, 400, 9, 1500, None, imported_lines=imported_lines)
    monkeypatch.setattr(sg, "size_counts", Mock(return_value=counts))
    monkeypatch.setattr(pr_tools, "git", git_exits())
    checked = pr_draft.Checked([], meta={"base": "main"})
    pr_sizing.check_size(argparse.Namespace(command=command, draft="d.md"), checked)
    assert checked.problems == []
    output = (
        f"{imported_lines} added lines verified by import maps\n"
        "5 code lines, limit 400\n"
        "9 raw lines, limit 1500\n"
    )
    assert capsys.readouterr() == ((output, "") if command == "check" else ("", output))


@pytest.mark.parametrize("direct_ref", [True, False])
def test_both_stacked_refs_are_refreshed_without_tags_then_counted(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    fetch_succeeds: Mock,
    direct_ref: bool,
) -> None:
    counter = Mock(return_value=sg.SizeCounts(5, 400, 9, 1500, None))
    monkeypatch.setattr(sg, "size_counts", counter)
    topic_ref = "refs/heads/topic"
    mirror_ref = "refs/heads/fetched/heads/topic"
    advertised = f"def\t{mirror_ref}"
    if direct_ref:
        advertised += f"\nabc\t{topic_ref}"
    git = Mock(
        side_effect=[
            *[(0, str(tmp_path / "mirror.git"))] * 3,
            (0, advertised),
            (0, ""),
            (0, ""),
            (0, ""),
        ]
    )
    monkeypatch.setattr(pr_tools, "git", git)
    monkeypatch.setattr(pr_repository, "default_base", Mock(return_value="main"))
    find = Mock(return_value="/tools/scc")
    monkeypatch.setattr(pr_tools, "find_tool", find)
    checked = pr_draft.Checked([], meta={"base": "topic"})
    pr_sizing.check_size(argparse.Namespace(command="create", draft="d.md"), checked)
    assert checked.problems == []
    assert git.call_args_list[2:5] == [
        call("remote", "get-url", "origin"),
        call("ls-remote", "origin", topic_ref, mirror_ref),
        call("ls-remote", "origin", "refs/heads/main"),
    ]
    assert fetch_succeeds.call_args_list == [
        call(
            [
                "git",
                *FETCH,
                "origin",
                f"+{topic_ref if direct_ref else mirror_ref}:refs/remotes/origin/topic",
                "+refs/heads/main:refs/remotes/origin/main",
            ]
        )
    ]
    counter.assert_called_once_with(
        "refs/remotes/origin/topic",
        "HEAD",
        default_ref="refs/remotes/origin/main",
        head_branch="",
        scc="/tools/scc",
        git="git",
    )
    find.assert_called_once_with("scc")


def test_a_failed_fetch_refuses_and_never_counts_a_stale_ref(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    fetch_succeeds: Mock,
) -> None:
    counter = Mock(return_value=sg.SizeCounts(411, 400, 500, 1500, "code"))
    monkeypatch.setattr(sg, "size_counts", counter)
    fetch_succeeds.return_value = fetch_result(
        128, "fatal: couldn't find remote ref refs/heads/main\n"
    )
    git = git_exits(1)
    monkeypatch.setattr(pr_tools, "git", git)
    monkeypatch.setattr(pr_repository, "base_of", Mock(return_value="main"))
    checked = pr_draft.Checked([])
    pr_sizing.check_size(argparse.Namespace(command="create", draft="d.md"), checked)
    message = (
        "size count unavailable: cannot fetch main: "
        "fatal: couldn't find remote ref refs/heads/main"
    )
    assert checked.problems == [(1, message)]
    assert capsys.readouterr().err == f"{message}\n"
    counter.assert_not_called()
    assert "--refmap=" in fetch_succeeds.call_args.args[0]


def test_a_failed_fetch_without_git_output_still_names_the_branch(
    monkeypatch: pytest.MonkeyPatch, fetch_succeeds: Mock
) -> None:
    fetch_succeeds.return_value = fetch_result(1)
    monkeypatch.setattr(pr_tools, "git", git_exits())
    monkeypatch.setattr(pr_repository, "base_of", Mock(return_value="main"))
    checked = pr_draft.Checked([])
    pr_sizing.check_size(argparse.Namespace(command="create", draft="d.md"), checked)
    assert checked.problems == [(1, "size count unavailable: cannot fetch main")]


def test_a_failed_stacked_fetch_from_github_refuses_without_retrying(
    monkeypatch: pytest.MonkeyPatch, fetch_succeeds: Mock
) -> None:
    counter = Mock()
    monkeypatch.setattr(sg, "size_counts", counter)
    fetch_succeeds.return_value = fetch_result(1, "boom")
    url = (0, "https://github.com/o/r.git")
    git = Mock(side_effect=[url, url, (0, "")])
    monkeypatch.setattr(pr_tools, "git", git)
    monkeypatch.setattr(pr_repository, "default_base", Mock(return_value="main"))
    checked = pr_draft.Checked([], meta={"base": "topic"})
    pr_sizing.check_size(argparse.Namespace(command="create", draft="d.md"), checked)

    assert checked.problems == [(1, "size count unavailable: cannot fetch topic: boom")]
    assert git.call_args_list == [
        call("remote", "get-url", "origin"),
        call("remote", "get-url", "origin"),
        call("ls-remote", "origin", "refs/heads/main"),
    ]
    fetch_succeeds.assert_called_once_with(
        [
            "git",
            *FETCH,
            "origin",
            "+refs/heads/topic:refs/remotes/origin/topic",
            "+refs/heads/main:refs/remotes/origin/main",
        ]
    )
    counter.assert_not_called()


def test_a_mirror_base_without_a_default_branch_is_fetched_and_counted(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fetch_succeeds: Mock
) -> None:
    counter = Mock(return_value=sg.SizeCounts(5, 400, 9, 1500, None))
    monkeypatch.setattr(sg, "size_counts", counter)
    mirror_ref = "refs/heads/fetched/heads/topic"
    git = Mock(
        side_effect=[
            *[(0, str(tmp_path / "mirror.git"))] * 3,
            (0, f"def\t{mirror_ref}"),
            (0, ""),
            (0, ""),
            (0, ""),
        ]
    )
    monkeypatch.setattr(pr_tools, "git", git)
    monkeypatch.setattr(pr_repository, "default_base", Mock(side_effect=SystemExit(1)))
    checked = pr_draft.Checked([], meta={"base": "topic"})
    pr_sizing.check_size(argparse.Namespace(command="create", draft="d.md"), checked)
    assert checked.problems == []
    fetch_succeeds.assert_called_once_with(
        ["git", *FETCH, "origin", f"+{mirror_ref}:refs/remotes/origin/topic"]
    )
    assert counter.call_args.args[0] == "refs/remotes/origin/topic"
    assert counter.call_args.kwargs["default_ref"] is None


def test_create_refuses_when_gh_targets_another_repository(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    counter = Mock(return_value=sg.SizeCounts(411, 400, 500, 1500, "code"))
    monkeypatch.setattr(sg, "size_counts", counter)
    git = Mock(return_value=(0, ""))
    monkeypatch.setattr(pr_tools, "git", git)
    monkeypatch.setattr(pr_repository, "target_is_origin", Mock(return_value=False))
    monkeypatch.setattr(pr_repository, "base_of", Mock(return_value="main"))
    checked = pr_draft.Checked([])
    pr_sizing.check_size(argparse.Namespace(command="create", draft="d.md"), checked)
    assert len(checked.problems) == 1
    assert capsys.readouterr().err == (
        "size count unavailable: gh may target a repository other than origin\n"
    )
    counter.assert_not_called()
    git.assert_not_called()


@pytest.mark.parametrize(
    ("view", "origin", "expected"),
    [
        ({"nameWithOwner": "o/r"}, "O/R", True),
        ({"nameWithOwner": "parent/r"}, "o/r", False),
        ({}, "o/r", False),
        (None, "o/r", False),
        ({"nameWithOwner": "o/r"}, SystemExit("cannot read origin"), False),
    ],
)
def test_target_is_origin(
    monkeypatch: pytest.MonkeyPatch,
    view: object,
    origin: str | BaseException,
    expected: bool,
) -> None:
    monkeypatch.setattr(pr_tools, "find_tool", Mock(return_value="gh"))
    monkeypatch.setattr(pr_tools, "run", Mock())
    monkeypatch.setattr(pr_github, "gh_data", Mock(return_value=view))
    monkeypatch.setattr(pr_repository, "origin_repository", Mock(side_effect=[origin]))
    monkeypatch.delenv("GH_REPO", raising=False)
    assert REAL_TARGET_IS_ORIGIN() is expected


def test_gh_repo_env_means_the_target_is_not_origin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run = Mock()
    monkeypatch.setattr(pr_tools, "run", run)
    monkeypatch.setenv("GH_REPO", "parent/r")
    assert REAL_TARGET_IS_ORIGIN() is False
    run.assert_not_called()


def test_a_dry_run_fetches_nothing_and_warns_on_an_excess(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    counts = sg.SizeCounts(401, 400, 500, 1500, "code")
    monkeypatch.setattr(sg, "size_counts", Mock(return_value=counts))
    git = git_exits()
    monkeypatch.setattr(pr_tools, "git", git)
    monkeypatch.setattr(pr_repository, "base_of", Mock(return_value="main"))
    monkeypatch.setattr(pr_tools, "find_tool", Mock(return_value="/tools/scc"))
    checked = pr_draft.Checked([])
    args = argparse.Namespace(command="create", draft="d.md", dry_run=True)
    pr_sizing.check_size(args, checked)
    captured = capsys.readouterr()
    assert checked.problems == []
    assert captured.out == ""
    assert (
        captured.err
        == "warning: d.md:1: 401 lines, limit 400: split into stacked PRs\n"
    )
    assert all(c.args[0] != "fetch" for c in git.call_args_list)
    failing = Mock(return_value=(1, ""))
    monkeypatch.setattr(pr_tools, "git", failing)
    pr_sizing.check_size(args, checked)
    assert capsys.readouterr().err == (
        "size count unavailable: base branch refs/remotes/origin/main not found\n"
    )
    assert all(c.args[0] != "fetch" for c in failing.call_args_list)
