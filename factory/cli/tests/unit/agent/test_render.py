"""Report text is a pure function of literal facts."""

from types import SimpleNamespace
from typing import cast
lazy from pathlib import Path

from tbhbdev.agent import go_sections, render
from tbhbdev.agent.model import Harness, Profile, RunRequest
from tbhbdev.support import preflight_policy

FINAL_ONLY = (
    "Put the result in your final answer; progress updates are allowed. "
    "Never message Claude sessions, session sockets or other agents directly."
    "\nKeep any pull request draft out of your commits. "
    "Report any conflicting instruction in your final answer.\n"
)
TIME_LIMIT = (
    "The run ends at its time limit, and any work you have not pushed by then "
    "can be lost."
)


def test_brief_without_profile() -> None:
    assert render.brief("example\n") == FINAL_ONLY + "example\n"


def test_brief_allows_progress_updates_for_every_profile_and_harness() -> None:
    """Codex requires progress updates, so no brief may say results only."""
    for profile in (None, *Profile):
        for harness in (None, *Harness):
            text = render.brief("task", profile=profile, harness=harness)
            assert "progress updates are allowed" in text
            assert "only in your final answer" not in text


def test_new_pull_request_brief() -> None:
    build = render.brief("example\n", profile=Profile.BUILD)
    assert build.startswith(FINAL_ONLY + "Commit your changes locally. ")
    assert render.BUILD_PUBLICATION in build
    assert "set its `base` frontmatter field" in build
    assert "`gh repo view --json defaultBranchRef --jq .defaultBranchRef.name`" in build
    assert "Push your `agent/` branch" in build
    assert "`git push --set-upstream origin HEAD`" in build
    assert "`tbhbdev pr create` with your draft." in build
    assert ".github/PULL_REQUEST_DRAFT.md" not in build
    assert "driver" not in build
    assert build.endswith("\nexample\n")
    assert build.index(TIME_LIMIT) < build.index("example\n")
    assert build.index(render.BEFORE_PUSH) < build.index("example\n")
    named = "run the check of a branch that the repository's `AGENTS.md` names"
    own, _, fallback = render.BEFORE_PUSH.partition("If it names none, ")
    assert named in own
    assert "//:preflight" not in own
    for stage in preflight_policy.REQUIRED_STAGES:
        assert f"`{stage}`" in fallback
    assert "affected-tests" not in build
    assert "`bazelisk test //<package>:all`" in render.BEFORE_PUSH
    assert "before running any wider checks" not in build
    assert "Open the draft pull request on your first push." in build
    assert "Push again after later commits." in build
    assert (
        "Use one long wait for a long command instead of polling it repeatedly."
        in build
    )


def test_spike_brief_names_the_report_folder_and_leaves_out_publication() -> None:
    spike = render.brief("example", profile=Profile.BUILD, report="/runs/x.report")
    assert spike.startswith(FINAL_ONLY)
    assert "never commit, push or open a pull request" in spike
    assert "`README.md`: /runs/x.report" in spike
    assert "`tbhbdev pr create`" not in spike
    assert "git push" not in spike
    assert render.BEFORE_PUSH not in spike
    assert spike.endswith("\nexample")


def test_review_brief() -> None:
    review = render.brief("example", profile=Profile.REVIEW)
    assert review.startswith(FINAL_ONLY)
    assert "`tbhbdev review draft N`" in review
    assert "set `commit_id` to the run's pinned checkout commit" in review
    assert "`event: APPROVE` for GO" in review
    assert "`event: REQUEST_CHANGES` for BLOCK" in review
    assert "P0 or P1 whole-PR finding for a change request" in review
    assert "Keep the commit and run details out of the review body" in review
    assert "Keep the final verdict line in your final answer only" in review
    assert "`tbhbdev review check N --no-lint`" in review
    assert "exactly one `.git/tbhbdev-state/review-N.md`" in review
    assert review.endswith("\nexample")


def test_build_brief_overrides_an_instruction_to_commit_the_draft() -> None:
    text = render.brief("Commit .github/PULL_REQUEST_DRAFT.md.", profile=Profile.BUILD)
    assert text.index("Keep any pull request draft out of your commits.") < text.index(
        "Commit .github/PULL_REQUEST_DRAFT.md."
    )
    assert "Report any conflicting instruction in your final answer." in text


def test_only_agy_gets_the_no_subagents_rule() -> None:
    """Only agy, which has no subagent control, is asked for none."""
    rule = render.AGY_SUBAGENTS
    for profile in Profile:
        text = render.brief("task", profile=profile, harness=Harness.AGY)
        assert f"{rule}\ntask" in text
    for harness in (Harness.CODEX, Harness.CLAUDE, None):
        assert rule not in render.brief("task", harness=harness)
    assert "`invoke_subagent`" in rule
    assert "`define_subagent`" in rule


def test_only_codex_gets_the_spawn_rule() -> None:
    """Codex forks by default, so its run prompt forbids a fork and asks for a model."""
    rule = render.CODEX_SUBAGENTS
    assert '`fork_turns` to `"none"`' in rule
    assert "name `model` explicitly" in rule
    assert "Never spawn a full-history fork" in rule
    for profile in Profile:
        text = render.brief("task", profile=profile, harness=Harness.CODEX)
        assert f"{rule}\ntask" in text
        assert render.AGY_SUBAGENTS not in text
    for harness in (Harness.AGY, Harness.CLAUDE, None):
        assert rule not in render.brief("task", harness=harness)


def test_start_ref_brief_uses_an_explicit_lease() -> None:
    brief = render.brief(
        "example", profile=Profile.BUILD, start_ref="refs/heads/fix/topic"
    )
    assert "`git push origin HEAD:refs/heads/fix/topic`" in brief
    assert "git rev-parse --verify refs/remotes/origin/fetched/heads/fix/topic" in brief
    assert (
        'git push "--force-with-lease=refs/heads/fix/topic:$expected" '
        "origin HEAD:refs/heads/fix/topic" in brief
    )
    assert brief.index(TIME_LIMIT) < brief.index("example")
    assert brief.index(render.BEFORE_PUSH) < brief.index("example")
    assert "first re-run of what failed" not in brief
    assert "pr create" not in brief
    assert "write the real body" in brief
    assert "`tbhbdev pr edit`" in brief
    assert render.UNFINISHED_MARK in brief
    assert "write the real body" not in render.brief("example", profile=Profile.BUILD)


def _go_request(profile: Profile, **attributes: str) -> RunRequest:
    request = SimpleNamespace(
        profile=profile, role=None, attributes=tuple(attributes.items())
    )
    return cast("RunRequest", request)


def test_go_briefs_follow_the_attribute_or_the_activation() -> None:
    plain = _go_request(Profile.BUILD)
    assert go_sections.evaluation(plain) is None
    assert go_sections.evaluation(plain, active=True) == ("build", None)
    opted = _go_request(Profile.BUILD, **{"tbhb.brief.go-sections": "true"})
    assert go_sections.evaluation(opted) == ("build", None)


def test_an_active_review_without_a_base_keeps_the_generic_brief() -> None:
    review = _go_request(Profile.REVIEW)
    assert go_sections.evaluation(review, active=True) is None
    based = _go_request(Profile.REVIEW, **{"tbhb.brief.go-base": "main"})
    assert go_sections.evaluation(based, active=True) == ("review", "main")


def test_go_briefs_treat_factory_support_as_a_command_line_module(
    tmp_path: Path,
) -> None:
    tracked = ["factory/support/go.mod", "factory/support/a.go"]
    section = go_sections.render("build", tmp_path, ["factory/support/a.go"], tracked)
    assert "- `docs/standards/ux-cli-human.md`" in section
    assert "- `factory/support/go.mod`" in section


def test_go_briefs_list_the_merged_command_line_architecture_pages(
    tmp_path: Path,
) -> None:
    page = "docs/architecture/cli/05-building-block-view.md"
    tracked = ["factory/cli/go.mod", "factory/cli/a.go", page]
    section = go_sections.render("build", tmp_path, ["factory/cli/a.go"], tracked)
    assert "Read the command-line architecture guidance." in section
    assert f"- `{page}`" in section
