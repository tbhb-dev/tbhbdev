"""Test coordinator launch decisions with literal values."""

import argparse
import dataclasses

import pytest

from tbhbdev.agent.launch import command
from tbhbdev.agent.launch.decisions import launch
from tbhbdev.agent.model import Harness, Invalid, Profile
from tbhbdev.identity.models import AGY_MODELS
from tbhbdev.testing.builders.agent import LINUX, settings
from tbhbdev.testing.builders.driver_run import BUILD

CONFIG = settings()
COMMIT = "0123456789abcdef0123456789abcdef01234567"


@pytest.mark.parametrize(
    ("existing_name", "ref", "message"),
    [
        (
            "example",
            None,
            ("run metadata already exists. Run `tbhbdev agent clean --force example`"),
        ),
        (
            None,
            "main",
            (
                "--ref applies only to a review or read run. "
                "For a build run use --fetch-ref REF --start-ref REF"
            ),
        ),
    ],
)
def test_check_refuses(
    existing_name: str | None, ref: str | None, message: str
) -> None:
    with pytest.raises(Invalid) as caught:
        launch.check(BUILD, CONFIG, LINUX, existing_name=existing_name, ref=ref)
    assert str(caught.value) == message


@pytest.mark.parametrize("profile", [None, "Primary", "primary"])
def test_profile(profile: str | None) -> None:
    run = dataclasses.replace(
        BUILD, harness=Harness.CLAUDE, reason="example", claude_profile=profile
    )
    assert launch.check(
        run, CONFIG, LINUX, existing_name=None, ref=None
    ) == dataclasses.replace(run, claude_profile="primary")


def test_unknown_profile() -> None:
    run = dataclasses.replace(BUILD, harness=Harness.CLAUDE, claude_profile="Missing")
    with pytest.raises(Invalid, match="Claude capacity source 'Missing' isn't defined"):
        launch.check(run, CONFIG, LINUX, existing_name=None, ref=None)


def test_review_requires_a_ref() -> None:
    run = dataclasses.replace(BUILD, profile=Profile.REVIEW)
    with pytest.raises(Invalid, match="a review run needs --ref"):
        launch.check(run, CONFIG, LINUX, existing_name=None, ref=None)


def test_review_ref_allowed() -> None:
    run = dataclasses.replace(BUILD, profile=Profile.REVIEW, commit=COMMIT)
    assert launch.check(run, CONFIG, LINUX, existing_name=None, ref="topic") == run
    assert launch.check(BUILD, CONFIG, LINUX, existing_name=None, ref=None) == BUILD


@pytest.mark.parametrize(
    ("local", "remote", "matches"),
    [("one", "one", True), ("one", "two", False), ("", "one", False)],
)
def test_version(local: str, remote: str, matches: bool) -> None:
    if matches:
        assert launch.same_version(local, remote) is None
    else:
        with pytest.raises(Invalid) as caught:
            launch.same_version(local, remote)
        assert (
            str(caught.value) == f"version mismatch: driver {local!r}; host {remote!r}"
        )


@pytest.mark.parametrize(
    ("ref", "text", "result"),
    [
        (COMMIT, "", COMMIT),
        ("a" * 64, "", "a" * 64),
        ("topic", f"{COMMIT}\trefs/heads/topic\n", COMMIT),
        ("tag", f"{'a' * 40}\trefs/tags/tag\n{COMMIT}\trefs/tags/tag^{{}}\n", COMMIT),
        ("topic", "", None),
        ("topic", "bad refs/heads/topic\n", None),
        ("topic", f"{COMMIT} refs/heads/topic\n{'b' * 40} refs/tags/topic\n", None),
    ],
)
def test_ref(ref: str, text: str, result: str | None) -> None:
    if result is None:
        with pytest.raises(Invalid) as caught:
            launch.resolve_ref(ref, text)
        assert str(caught.value) == f"ref {ref!r} doesn't resolve to one commit"
    else:
        assert launch.resolve_ref(ref, text) == result


@pytest.mark.parametrize(
    ("harness", "model", "allow", "valid"),
    [
        (Harness.CODEX, "example", False, True),
        (Harness.CLAUDE, "example", False, True),
        (Harness.AGY, "gemini-example", False, True),
        (Harness.AGY, "example", True, True),
        (Harness.AGY, "example", False, False),
        (Harness.AGY, "gemini", False, False),
    ],
)
def test_model(harness: Harness, model: str, allow: bool, valid: bool) -> None:
    if valid:
        assert launch.check_model(harness, model, allow_non_gemini=allow) is None
    else:
        with pytest.raises(Invalid) as caught:
            launch.check_model(harness, model, allow_non_gemini=allow)
        rule, heading, *models = str(caught.value).splitlines()
        assert rule == "agy requires a gemini-* model or --allow-non-gemini"
        assert heading == "Models reported by agy"
        assert [model.strip() for model in models] == list(AGY_MODELS)


def test_peeled_tag_does_not_hide_an_ambiguous_branch() -> None:
    text = (
        f"{'b' * 40} refs/heads/topic\n{'a' * 40} refs/tags/topic\n"
        f"{COMMIT} refs/tags/topic^{{}}\n"
    )
    with pytest.raises(Invalid) as caught:
        launch.resolve_ref("topic", text)
    assert str(caught.value) == "ref 'topic' doesn't resolve to one commit"


def test_ref_branch_and_tag_may_share_a_commit() -> None:
    refs = f"{COMMIT} refs/heads/topic\n{COMMIT} refs/tags/topic\n"
    assert launch.resolve_ref("topic", refs) == COMMIT


def test_a_read_run_needs_no_ref_and_pins_a_commit() -> None:
    run = dataclasses.replace(BUILD, profile=Profile.READ, commit="0" * 40)
    assert launch.check(run, CONFIG, LINUX, existing_name=None, ref=None) == run


def test_plan_model_accepted_for_claude_build_and_refused_otherwise() -> None:
    args = argparse.Namespace(
        harness=None,
        model="claude-sonnet-4-6",
        effort="high",
        profile="build",
        repo="example-org/example-repo",
        claude_profile="primary",
        reason="split",
        timeout=None,
        class_=None,
        variant=None,
        role=None,
        unsandboxed=None,
        fetch_ref=[],
        start_ref=None,
        expect_commit=None,
        no_tools=False,
        allow_non_gemini=False,
        job_kind=None,
        plan_model="claude-opus-4-6",
    )
    req = launch.launch_request(CONFIG, args, LINUX)
    checked = launch.check(req, CONFIG, LINUX, existing_name=None, ref=None)
    assert (checked.harness, checked.plan_model, checked.claude_profile) == (
        Harness.CLAUDE,
        "claude-opus-4-6",
        "primary",
    )
    with pytest.raises(Invalid, match="claude run"):
        launch.check(
            dataclasses.replace(BUILD, plan_model="claude-opus-4-6"),
            CONFIG,
            LINUX,
            existing_name=None,
            ref=None,
        )
    with pytest.raises(Invalid, match="build run"):
        launch.check(
            dataclasses.replace(checked, profile=Profile.REVIEW, commit=COMMIT),
            CONFIG,
            LINUX,
            existing_name=None,
            ref="topic",
        )


@pytest.mark.parametrize(
    ("profile", "harness", "reason"),
    [
        ("build", "codex", "applies only to a scratch run"),
        ("review", "claude", "applies only to a scratch run"),
        ("scratch", "agy", "doesn't support agy yet"),
    ],
)
def test_no_tools_refuses_unsupported_launches(
    profile: str, harness: str, reason: str
) -> None:
    args = argparse.Namespace(profile=profile, harness=harness, no_tools=True)
    with pytest.raises(Invalid, match=f"--no-tools {reason}"):
        launch.check_repo(args)


def test_no_tools_is_passed_to_the_launch_request() -> None:
    args = command.build_parser("agent launch").parse_args(
        [
            "--profile",
            "scratch",
            "--model",
            "example",
            "--effort",
            "high",
            "--no-tools",
            "sample",
            "brief.md",
        ]
    )
    assert launch.launch_request(CONFIG, args, LINUX).no_tools
