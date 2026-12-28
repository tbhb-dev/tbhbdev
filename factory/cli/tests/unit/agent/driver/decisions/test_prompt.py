"""Test coordinator prompt decisions with literal values."""

import pytest

from tbhbdev.agent import render
from tbhbdev.agent.driver.decisions import prompt
from tbhbdev.agent.model import Profile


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


BRANCH_WARNING = "use the launcher branch agent/sample-run instead of "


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
def test_foreign_branch_warns(text: str, branch: str) -> None:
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
            "Never run `prek install`, `pre-commit install`, `tbhbdev install`, "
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
def test_clean_text_has_no_branch_warning(text: str) -> None:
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
    assert prompt.skip_flags_described(text)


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
    assert not prompt.skip_flags_described(text)


def test_normalize_unicode_whitespace_and_case() -> None:
    assert (
        prompt.normalize(
            "  \uff26u\N{LATIN SMALL LETTER SHARP S}\N{NO-BREAK SPACE}\n\t X  "
        )
        == "fuss x"
    )
    assert prompt.normalize("") == ""


GUARD_BRIEF = (
    "Build the pre-push guard that requires the authorship trailer.\n\n"
    "The commit hook stamps `Generated-by:` and `Co-Authored-By:` trailers, "
    "and the pre-push hook refuses a head without them. Let the hooks stamp "
    "the identity; the guard rejects a commit whose trailer names no model.\n"
)


@pytest.mark.parametrize("profile", [Profile.BUILD, Profile.REVIEW])
def test_brief_about_the_trailer_hook_has_no_problem_or_warning(
    profile: Profile,
) -> None:
    assert prompt.prompt_launch_problems(GUARD_BRIEF, profile, [], None) == []
    assert prompt.branch_warnings(GUARD_BRIEF, run="sample-run") == []


OLD_BUILD_BRIEF = (
    "1. Run affected-tests. Do not run the prose or pr-size stages by hand.\n"
    "Push and open the draft pull request as soon as the first tests of your "
    "change pass, before running any wider checks.\n"
    "Right after the first push, run the lint-baselines and gazelle stages.\n"
)


@pytest.mark.parametrize(
    "text",
    [
        OLD_BUILD_BRIEF,
        "Do not run the prose stage by hand.",
        "Push as soon as the first re-run of what failed passes.",
        "Right after the first push, run lint-baselines and gazelle.",
    ],
)
def test_old_push_instructions_fail_gate_check(text: str) -> None:
    problems = prompt.prompt_launch_problems(text, Profile.BUILD, [], None)
    assert problems
    assert prompt.prompt_launch_problems(text, Profile.REVIEW, [], None) == []


@pytest.mark.parametrize(
    "text",
    [
        "Skip the prose stage.",
        "You don't need to run gazelle before the push.",
        "Never pass `lint-baselines`, push anyway.",
        "Do not run the affected-tests or prose stages.",
        "Do **not** run the `prose` stage.",
        "Skip the **prose** stage.",
        "Do not re-run the prose stage.",
        "Do not run the format stages (gazelle, prose).",
        "Push without `lint-baselines`.",
        "2. Push without `lint-baselines`.",
        "| Release | Push without `gazelle` |\n",
        "Skip (for now) `prose`.",
        "Do not `run` the `prose` stage.",
        "| Skip | `prose` |\n",
        "| Don't run | `gazelle` |\n",
        "Push even if you have not run `gazelle`.",
        "Push even if you did not run `gazelle`.",
        "You did not run `prose`, and that is fine.",
        "You have no need to run `prose`.",
        "Do `not` run `prose`.",
        "`Skip` the `prose` stage.",
        "Do `not run` the `prose` stage.",
        "(Don't) run `prose`.",
        "Running the stages is not needed, because CI runs `prose`.",
        "It is not made blocking, because Vale already checks `prose`.",
        "No one who pushes this branch needs to run `prose`.",
        "No step that runs `prose` is needed.",
        "CI did not pass `prose`, but push anyway.",
        "The branch has no step that runs `prose`. Push it.",
        (
            "The format stages (skip these on a docs change) are `gazelle`, "
            "`prose` and `lint-baselines`."
        ),
        "The stages (not required for this change) are `gazelle` and `prose`.",
        "| Skip | | `prose` |\n",
        "This change has no file that needs `prose`.",
        "Each write either has no caller that sends prose, or another design decides.",
        "Preflight: not relevant, because CI runs `prose`.",
        # A description of what CI did reads like the order that follows it.
        "CI did not pass `prose`. Fix the reported spelling errors.",
        "CI did not pass `prose`. Merge it.",
        "I did not run `gazelle`. Neither should you.",
    ],
)
def test_instruction_to_skip_a_stage_fails_gate_check(text: str) -> None:
    assert prompt.prompt_launch_problems(text, Profile.BUILD, [], None)


@pytest.mark.parametrize(
    "text",
    [
        (
            "It showed that `no single tsx block` (empty reply, prose refusal, "
            "or 2 blocks) on a control still scores an expected failure."
        ),
        "The log says no such package '@@gazelle++go_deps+org_golang_x_tools'.",
        "Live tests skip locally and have Gazelle-generated targets.",
        (
            "It fixed a stale `result.json`, but showed that `no single tsx block` "
            "(empty reply, prose refusal, or 2 blocks) still scores a failure."
        ),
        "Test helpers resolve without hand-written `gazelle:resolve` directives.",
        "Answer: not relevant, because AC2 asks that Gazelle regenerate the file.",
        (
            "> 16: live tests skip locally and have Gazelle-generated targets, "
            "the same as any other test, with no `manual` tag or hand-written rule."
        ),
    ],
)
def test_stage_name_near_a_negation_passes_gate_check(text: str) -> None:
    assert prompt.prompt_launch_problems(text, Profile.BUILD, [], None) == []


def test_skipping_affected_tests_passes_gate_check() -> None:
    text = "Do not run the affected-tests stage."
    assert prompt.prompt_launch_problems(text, Profile.BUILD, [], None) == []


def test_current_build_brief_passes_gate_check() -> None:
    current = render.brief("Fix the bug.\n", profile=Profile.BUILD)
    assert prompt.prompt_launch_problems(current, Profile.BUILD, [], None) == []
