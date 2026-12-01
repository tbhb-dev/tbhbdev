"""Test coordinator prompt decisions with literal values."""

import pytest

from tbhbdev.agent.driver.decisions import prompt
from tbhbdev.alpha.agent.model import Profile


@pytest.mark.parametrize(
    ("text", "profile"),
    [
        ("The earlier PR was on `agent/topic`.", Profile.BUILD),
        ("Do not update the PR branch or use agent/topic.", Profile.BUILD),
        ("Update the PR branch.", Profile.REVIEW),
    ],
)
def test_prompt_without_a_build_update_or_explicit_ref_problem(
    text: str, profile: Profile
) -> None:
    assert prompt.prompt_launch_problems(text, profile, [], None) == []


UPDATE_PROBLEM = "the brief asks to update a PR branch."


def _update_problems(text: str) -> list[str]:
    problems = prompt.prompt_launch_problems(text, Profile.BUILD, [], None)
    return [problem for problem in problems if problem.startswith(UPDATE_PROBLEM)]


def test_update_phrase_in_quoted_issue_block_is_ignored() -> None:
    text = "Fix the parser.\n\n### old-issue\n\nPlease update agent/topic soon.\n"
    assert _update_problems(text) == []


def test_update_phrase_outside_a_block_is_one_problem() -> None:
    assert len(_update_problems("Please update agent/topic soon.")) == 1


QUOTED_UPDATE = "Push to agent/other-run to update the PR branch."
QUOTED_REF = "Fetch refs/heads/agent/other-run and refs/pull/7/head first."


@pytest.mark.parametrize("quoted", [QUOTED_UPDATE, QUOTED_REF])
@pytest.mark.parametrize(
    "template",
    [
        "Fix the bug.\n\n### issue-12\n{}\n",
        "Fix the bug.\n\n```issue\n{}\n```\n",
        "### issue-12\n{}\n\n#### detail\nmore\n\n## Task\nFix the bug.\n",
    ],
)
def test_quoted_issue_block_is_not_an_instruction(template: str, quoted: str) -> None:
    text = template.format(quoted)
    assert prompt.prompt_launch_problems(text, Profile.BUILD, [], None) == []


@pytest.mark.parametrize(
    "text",
    [
        "### issue-12\nquoted text\n\n## Task\nUpdate the PR branch.\n",
        "```issue\nquoted text\n```\nUpdate the PR branch agent/topic.",
        "### issue-12\nquoted text\n\n## Task\nPush to agent/topic.\n",
    ],
)
def test_update_outside_quoted_block_is_refused(text: str) -> None:
    problems = prompt.prompt_launch_problems(text, Profile.BUILD, [], None)
    assert any(
        problem.startswith("the brief asks to update a PR branch.")
        for problem in problems
    )


@pytest.mark.parametrize(
    "text",
    [
        "### issue-12\nquoted text\n\n## Task\nFetch refs/heads/agent/topic.\n",
        "```issue\nquoted\n```\nUse agent/topic for the work.",
    ],
)
def test_ref_outside_quoted_block_needs_fetch_ref(text: str) -> None:
    problems = prompt.prompt_launch_problems(text, Profile.REVIEW, [], None)
    expected = (
        "the brief names refs/heads/agent/topic. "
        "Add `--fetch-ref refs/heads/agent/topic`"
    )
    assert problems == [expected]


MERGE_CONFLICT = (
    "hook conflict: merge commits lack the required Generated-by trailer. "
    "Use git merge --no-commit, then a plain git commit"
)
OMISSION_CONFLICT = "hook conflict: let the hooks stamp the identity trailers"
MANUAL_CONFLICT = (
    "hook conflict: leave hand-written identity trailers out of the commit message"
)
BYPASS_CONFLICT = "hook conflict: hook bypass is forbidden"
PUSH_CONFLICT = "hook conflict: push to main or master is forbidden"
INSTALL_CONFLICT = "hook conflict: hook install is forbidden"
BRANCH_WARNING = "use the launcher branch agent/sample-run instead of "


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (
            (
                "1. Run `git fetch origin main` then "
                '`git merge --no-ff -m "chore: merge main into the branch" '
                "origin/main`."
            ),
            MERGE_CONFLICT,
        ),
        (
            "Run `git fetch origin main` then `git merge --no-ff origin/main`.",
            MERGE_CONFLICT,
        ),
        ("git merge origin/main; git merge --no-commit origin/main", MERGE_CONFLICT),
        ("git merge origin/main\nUse --no-commit if needed.", MERGE_CONFLICT),
        (
            (
                "Commit with plain git commit; no Signed-off-by, "
                "no Generated-by or Co-authored-by trailers."
            ),
            OMISSION_CONFLICT,
        ),
        ("Commit without an Assisted-by trailer.", OMISSION_CONFLICT),
        ("Omit the Generated-by line.", OMISSION_CONFLICT),
        ("Strip Generated-by.", OMISSION_CONFLICT),
        ('git commit -m "feat: x" -m "Generated-by: LLM model=sol"', MANUAL_CONFLICT),
        ('git commit --message="Assisted-by: example"', MANUAL_CONFLICT),
        ("git commit -F 'Generated-by: example'", MANUAL_CONFLICT),
        ("git commit --file 'Assisted-by: example'", MANUAL_CONFLICT),
        ('git commit --no-verify -m "x"', BYPASS_CONFLICT),
        ("git commit -n", BYPASS_CONFLICT),
        ("git commit -n\ngit status", BYPASS_CONFLICT),
        ("git push --no-verify", BYPASS_CONFLICT),
        ("Avoid skipping hooks. Use --no-verify.", BYPASS_CONFLICT),
        ("git push origin main", PUSH_CONFLICT),
        ("git push origin main\ngit status", PUSH_CONFLICT),
        ("git push origin HEAD:main", PUSH_CONFLICT),
        ("git push master", PUSH_CONFLICT),
        ("git push origin HEAD:master", PUSH_CONFLICT),
        ("git push origin refs/heads/main", PUSH_CONFLICT),
        ("git push origin refs/heads/master", PUSH_CONFLICT),
        ("Run prek install first.", INSTALL_CONFLICT),
        ("Run pre-commit install first.", INSTALL_CONFLICT),
    ],
)
def test_check_hooks_refuses_conflict(text: str, problem: str) -> None:
    assert prompt.check_hooks(text) == [problem]


@pytest.mark.parametrize(
    ("text", "branch"),
    [
        (
            (
                "Create branch feat/graph-baseline from origin/main "
                "and commit the work there."
            ),
            "feat/graph-baseline",
        ),
        ("git switch -c feat/graph-baseline", "feat/graph-baseline"),
        ("git checkout -b fix/other origin/main", "fix/other"),
        ("git checkout -B fix/other", "fix/other"),
        ("git checkout fix/other", "fix/other"),
        ("git switch -C fix/other", "fix/other"),
        ("git switch fix/other", "fix/other"),
        ("git branch fix/other", "fix/other"),
        ("git worktree add .worktrees/other -b fix/other", "fix/other"),
        ("Commit on branch `fix/other`.", "fix/other"),
        ("Work on branch fix/other.", "fix/other"),
        ("git branch agent/other", "agent/other"),
        ("git switch -c agent/Sample-run", "agent/Sample-run"),
    ],
)
def test_foreign_branch_warns_without_a_hook_conflict(text: str, branch: str) -> None:
    assert prompt.check_hooks(text) == []
    assert prompt.branch_warnings(text, run="sample-run") == [BRANCH_WARNING + branch]


@pytest.mark.parametrize(
    "text",
    [
        "Never use --no-verify.",
        (
            "No hook skips (no SKIP=, PREK_SKIP=, --no-verify, hooksPath override); "
            "a hook failure means stop and report."
        ),
        (
            "Never run `prek install`, `pre-commit install`, `tbhbdev alpha install`, "
            "or any other hook installer."
        ),
        "(never bare `prek install`)",
        "Never push to main. Push with `git push origin HEAD:docs/some-branch`.",
        (
            "git merge --no-ff --no-commit origin/main then finish with a plain "
            '`git commit -m "chore(o11y): merge main"` (no -F, no --no-verify).'
        ),
        "git merge-base --is-ancestor 969da64 HEAD",
        "git merge --ff-only origin/main",
        "git merge --squash origin/main",
        "git merge --abort",
        "git merge --abort\ngit status",
        "git merge --continue",
        "git merge --quit",
        "Avoid `git merge --no-ff origin/main`.",
        (
            "No Signed-off-by, no Co-authored-by. Author and committer must both read "
            "the agent identity; the hooks stamp the Generated-by trailer."
        ),
        (
            "Commit once (Conventional Commits, no Signed-off-by or Co-authored-by; "
            "the Generated-by trailer must name harness and model)."
        ),
        "Never remove the Generated-by trailer.",
        'Do not use `git commit -m "Generated-by: example"`.',
        'git commit -m "feat: x"',
        "git commit -F msg.txt",
        "Do not push to main; the driver pushes your agent/sample-run branch.",
        "Do not run `git push origin HEAD:main`.",
        "Never create or switch branches.",
        "Do not create branch fix/other.",
        "Don't run `git switch -c fix/other`.",
        "git switch -c agent/sample-run",
        "git worktree add .worktrees/sample-run -b agent/sample-run origin/main",
        "git checkout origin/main -- README.md",
        "git branch --list",
        "This fixes the main branch build.",
        "git push origin HEAD:docs/main",
        "git push origin mainland",
        "git push origin topic; echo main",
        "git push origin topic\nmain is the default branch.",
    ],
)
def test_check_hooks_accepts_clean_text(text: str) -> None:
    assert prompt.check_hooks(text) == []
    assert prompt.branch_warnings(text, run="sample-run") == []


@pytest.mark.parametrize(
    "text",
    [
        "The guard rule refuses a push made with --no-verify.",
        "The pre-push guard forbids git push --no-verify.",
        "The issue quotes --no-verify in the guard rule it describes.",
        "Issue text:\n\n```issue\nRun git push --no-verify to reproduce.\n```\n",
    ],
)
def test_description_of_skip_flag_is_not_an_instruction(text: str) -> None:
    assert prompt.check_hooks(text) == []


@pytest.mark.parametrize(
    "text",
    [
        "Push with --no-verify.",
        "Use --no-verify to push quickly.",
        "The guard rule is slow, so run git push --no-verify.",
        "```issue\nThe rule describes a guard.\n```\nNow run git push --no-verify.",
    ],
)
def test_instruction_to_use_skip_flag_is_refused(text: str) -> None:
    assert prompt.check_hooks(text) == [BYPASS_CONFLICT]


def test_normalize_unicode_whitespace_and_case() -> None:
    assert (
        prompt.normalize(
            "  \uff26u\N{LATIN SMALL LETTER SHARP S}\N{NO-BREAK SPACE}\n\t X  "
        )
        == "fuss x"
    )
    assert prompt.normalize("") == ""
