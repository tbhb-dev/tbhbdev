"""Push checks for agent-signed commits and agent-run pushes."""

import io
import json
import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest
import unit.guard.test_pre_push_guard_hooks_io as shared
from unit.guard.test_pre_push_guard_hooks_io import ZERO, commit, git, guard, origin_url

import tbhbdev.guard.pre_push_guard as pg
from tbhbdev.support.process import Outcome, run

# Fixtures the shared module defines, bound here so pytest finds them.
isolated_agent_environment = shared.isolated_agent_environment
repo = shared.repo
signing_key_request = shared.signing_key_request

PYTHON = sys.executable
AGENT = "tbhb.dev Agent"
AGENT_MAIL = "agent@tonyburns.net"


def make_key(folder: Path, name: str) -> Path:
    path = folder / name
    subprocess.run(
        ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(path)],
        check=True,
        capture_output=True,
    )
    return path


def agent_commit(repo: Path, key: Path | None, message: bytes = b"agent") -> str:
    """Commit as the agent, signed by KEY or unsigned when it is None."""
    assert "SSH_AUTH_SOCK" not in os.environ, "signing must never reach an agent"
    env = {
        **os.environ,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": AGENT,
        "GIT_AUTHOR_EMAIL": AGENT_MAIL,
        "GIT_COMMITTER_NAME": AGENT,
        "GIT_COMMITTER_EMAIL": AGENT_MAIL,
    }
    signing = ["-c", "gpg.format=ssh", "-c", f"user.signingkey={key}"] if key else []
    # A non-UTF-8 message stays byte for byte, so Git never recodes it.
    signing += ["-c", "i18n.commitEncoding=ISO-8859-1"]
    flag = ["-S"] if key else ["--no-gpg-sign"]
    subprocess.run(
        [
            "git",
            *signing,
            "commit",
            *flag,
            "--allow-empty",
            "--cleanup=verbatim",
            "-qF",
            "-",
        ],
        input=message,
        cwd=repo,
        env=env,
        check=True,
        capture_output=True,
    )
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def agent_key(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The agent key, with its public half at the path the hook reads."""
    key = make_key(tmp_path, "agent")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    target = tmp_path / "home" / pg.AGENT_KEY
    target.parent.mkdir(parents=True)
    target.write_text(key.with_suffix(".pub").read_text())
    return key


def push_agent(monkeypatch: pytest.MonkeyPatch, local: str) -> int:
    return guard(monkeypatch, local, ref="refs/heads/agent/topic")


@pytest.fixture
def agent_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CODEX_SESSION_ID", "test-session")


@pytest.mark.parametrize("context", ["session", "account", "launcher", "human", "run"])
def test_run_name_is_not_required_for_agent_pushes_to_the_org(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    context: str,
) -> None:
    git(repo, "remote", "add", "publish", "https://github.com/tbhb-dev/example.git")
    if context in {"session", "run"}:
        monkeypatch.setenv("CODEX_SESSION_ID", "test-session")
    if context == "account":
        git(repo, "config", "user.email", AGENT_MAIL)
    if context == "launcher":
        monkeypatch.setenv("TBHBDEV_AGENT_RUN", "1")
    if context == "run":
        monkeypatch.setenv(pg.RUN_NAME_ENV, "topic")
    head = commit(repo)
    row = f"HEAD {head} refs/heads/agent/topic {ZERO}\n"
    monkeypatch.setattr(sys, "stdin", io.StringIO(row))
    url = git(repo, "remote", "get-url", "--push", "publish")
    assert pg.main(["publish", url], "p") == 0
    assert capsys.readouterr().err == ""


@pytest.mark.usefixtures("agent_session")
@pytest.mark.parametrize("ref", ["refs/heads/main", "refs/heads/feature/x"])
def test_a_session_with_no_run_name_cannot_push_main_or_a_feature_branch(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    ref: str,
) -> None:
    git(repo, "remote", "add", "publish", "https://github.com/tbhb-dev/example.git")
    row = f"HEAD {commit(repo)} {ref} {ZERO}\n"
    monkeypatch.setattr(sys, "stdin", io.StringIO(row))
    url = git(repo, "remote", "get-url", "--push", "publish")
    assert pg.main(["publish", url], "p") == 1
    assert capsys.readouterr().err.startswith(ref)


@pytest.mark.usefixtures("agent_session")
def test_a_session_with_no_run_name_still_needs_signed_agent_commits(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    git(repo, "remote", "add", "publish", "https://github.com/tbhb-dev/example.git")
    head = agent_commit(repo, None)
    row = f"HEAD {head} refs/heads/agent/topic {ZERO}\n"
    monkeypatch.setattr(sys, "stdin", io.StringIO(row))
    url = git(repo, "remote", "get-url", "--push", "publish")
    assert pg.main(["publish", url], "p") == 1
    assert "lacks a valid agent signature" in capsys.readouterr().err


@pytest.mark.usefixtures("repo", "agent_session")
def test_an_org_agent_can_retry_a_push_with_no_ref_updates(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv(pg.RUN_NAME_ENV, "topic")
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert pg.main(["origin", "https://github.com/tbhb-dev/example.git"], "p") == 0
    assert capsys.readouterr().err == ""


def test_push_refuses_a_blank_destination(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "stdin", io.StringIO(""))
    assert pg.main(["origin", " "], "p") == 1
    assert capsys.readouterr().err == (
        "pre-push-guard: cannot determine the push destination; push refused\n"
    )


@pytest.mark.parametrize("query", ["for-each-ref", "batch", "commit"])
def test_an_unreadable_object_query_refuses_the_push(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    query: str,
) -> None:
    head = commit(repo)
    run = Mock(wraps=subprocess.run)

    def fail_object_query(argv: list[str], **kwargs: object) -> object:
        if query == "for-each-ref" and query in argv:
            return subprocess.CompletedProcess(argv, 1, "")
        if query == "batch" and argv[-1].startswith("--batch-check"):
            return subprocess.CompletedProcess(argv, 1, b"", b"")
        if query == "commit" and "cat-file" in argv and "commit" in argv:
            return subprocess.CompletedProcess(argv, 1, b"", b"")
        return run(argv, **kwargs)

    monkeypatch.setattr("tbhbdev.support.process.subprocess.run", fail_object_query)
    assert push_agent(monkeypatch, head) == 1
    tool = query if query == "for-each-ref" else "cat-file"
    assert f"git {tool}" in capsys.readouterr().err


@pytest.mark.usefixtures("agent_session")
@pytest.mark.parametrize(
    "ref",
    ["refs/heads/agent/x", "refs/heads/renovate/x", "refs/tags/x", "refs/notes/x"],
)
def test_an_agent_commit_signed_with_the_agent_key_passes(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    agent_key: Path,
    signing_key_request: Mock,
    ref: str,
) -> None:
    head = agent_commit(repo, agent_key)
    assert guard(monkeypatch, head, ref=ref) == 0
    signing_key_request.assert_not_called()


@pytest.mark.usefixtures("agent_session")
@pytest.mark.parametrize("branch", ["feat/x", "agent", "renovate", "agents/x"])
def test_an_agent_push_requires_an_allowed_remote_branch_prefix(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    branch: str,
) -> None:
    head = commit(repo)
    inspect_commits = Mock(wraps=pg.pushed_commits)
    monkeypatch.setattr(pg, "pushed_commits", inspect_commits)
    ref = f"refs/heads/{branch}"
    assert guard(monkeypatch, head, ref=ref) == 1
    assert capsys.readouterr().err == (
        f"{ref}: push refused; push to an agent/<name> branch instead\n"
    )
    inspect_commits.assert_not_called()


@pytest.mark.usefixtures("agent_session")
@pytest.mark.parametrize(
    "ref",
    [
        "refs/heads/agent/x",
        "refs/heads/feat/x",
        "refs/heads/renovate/x",
        "refs/tags/x",
        "refs/notes/x",
    ],
)
def test_an_agent_can_delete_only_agent_branches(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    ref: str,
) -> None:
    old = git(repo, "rev-parse", "origin/main")
    denied = ref in {"refs/heads/feat/x", "refs/heads/renovate/x"}
    assert guard(monkeypatch, ZERO, old, ref=ref) == int(denied)
    err = f"{ref}: deletion refused; agents may delete only agent/ branches\n"
    assert capsys.readouterr().err == (err if denied else "")


@pytest.mark.usefixtures("agent_session")
@pytest.mark.parametrize("source", ["origin/main", "origin/agent/x", "local-tag"])
def test_an_agent_cannot_push_an_excluded_tip_to_a_feature_branch(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    agent_key: Path,
    source: str,
) -> None:
    if source == "origin/main":
        head = git(repo, "rev-parse", source)
    else:
        head = agent_commit(repo, agent_key)
        if source == "origin/agent/x":
            git(repo, "push", "-q", "origin", "HEAD:refs/heads/agent/x")
            assert git(repo, "rev-parse", source) == head
        else:
            git(repo, "tag", source, head)
    assert guard(monkeypatch, head, ref="refs/heads/feat/x") == 1
    assert capsys.readouterr().err == (
        "refs/heads/feat/x: push refused; push to an agent/<name> branch instead\n"
    )


@pytest.mark.usefixtures("agent_session")
def test_an_agent_cannot_rewind_a_fetched_feature_branch(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    base = git(repo, "rev-parse", "origin/main")
    old = commit(repo)
    git(repo, "push", "-q", "origin", "HEAD:refs/heads/feat/x")
    assert git(repo, "rev-parse", "origin/feat/x") == old
    assert guard(monkeypatch, base, old, ref="refs/heads/feat/x") == 1
    assert capsys.readouterr().err == (
        "refs/heads/feat/x: push refused; push to an agent/<name> branch instead\n"
    )


@pytest.mark.usefixtures("agent_session")
def test_an_agent_push_checks_every_destination_branch(
    repo: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    head = commit(repo)
    rows = (
        f"HEAD {head} refs/heads/agent/x {ZERO}\nHEAD {head} refs/heads/feat/x {ZERO}\n"
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(rows))
    assert pg.main(["origin", origin_url()], "p pre-push-guard") == 1
    assert capsys.readouterr().err == (
        "refs/heads/feat/x: push refused; push to an agent/<name> branch instead\n"
    )


def test_a_non_agent_commit_can_go_to_a_feature_branch(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert guard(monkeypatch, commit(repo), ref="refs/heads/feat/x") == 0


@pytest.mark.parametrize("signed", [True, False])
def test_a_human_can_push_an_agent_commit_to_a_feature_branch_if_signed(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    agent_key: Path,
    capsys: pytest.CaptureFixture[str],
    *,
    signed: bool,
) -> None:
    agent = agent_commit(repo, agent_key if signed else None)
    head = commit(repo, "human")
    assert guard(monkeypatch, head, ref="refs/heads/feat/x") == int(not signed)
    err = (
        f"refs/heads/feat/x: agent commit {agent} lacks a valid agent signature; "
        "push refused\n"
    )
    assert capsys.readouterr().err == ("" if signed else err)


def test_registered_signers_are_accepted_across_refs(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    signing_key_request: Mock,
) -> None:
    first = make_key(tmp_path, "first")
    second = make_key(tmp_path, "second")
    one = agent_commit(repo, first)
    two = agent_commit(repo, second)
    rows = (
        f"HEAD {one} refs/heads/agent/one {ZERO}\n"
        f"HEAD {two} refs/heads/agent/two {ZERO}\n"
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(rows))
    body = [
        {"key": key.with_suffix(".pub").read_text().strip()} for key in (first, second)
    ]
    body.insert(0, {"key": "invalid public key"})
    signing_key_request.configure_mock(return_value=json.dumps(body).encode())

    assert pg.main(["origin", origin_url()], "p pre-push-guard") == 0
    signing_key_request.assert_called_once()
    request = signing_key_request.call_args.args[0]
    assert str(request.url) == (
        "https://api.github.com/users/tbhb-agent/ssh_signing_keys?per_page=100"
    )
    assert request.method == "GET"
    assert "Authorization" not in request.headers
    assert request.extensions["timeout"]["read"] == 5


@pytest.mark.usefixtures("agent_key")
@pytest.mark.parametrize("signed_by", ["other", "nobody"])
def test_an_agent_commit_without_the_agent_key_is_refused(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    signed_by: str,
    signing_key_request: Mock,
) -> None:
    known = (Path.home() / pg.AGENT_KEY).read_text().strip()
    signing_key_request.configure_mock(
        return_value=json.dumps([{"key": known}]).encode()
    )
    other = make_key(repo.parent, "personal") if signed_by == "other" else None
    head = agent_commit(repo, other)
    assert push_agent(monkeypatch, head) == 1
    assert capsys.readouterr().err == (
        f"refs/heads/agent/topic: agent commit {head} lacks a valid agent signature; "
        "push refused\n"
    )


def test_failed_key_lookup_falls_back_to_local_key(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    agent_key: Path,
    signing_key_request: Mock,
) -> None:
    signing_key_request.configure_mock(side_effect=TimeoutError)
    other = agent_commit(repo, make_key(repo.parent, "other"))
    local = agent_commit(repo, agent_key)
    rows = (
        f"HEAD {other} refs/heads/agent/one {ZERO}\n"
        f"HEAD {local} refs/heads/agent/two {ZERO}\n"
    )
    monkeypatch.setattr(sys, "stdin", io.StringIO(rows))

    assert pg.main(["origin", origin_url()], "p pre-push-guard") == 1
    signing_key_request.assert_called_once()
    err = capsys.readouterr().err
    for ref in ("one", "two"):
        assert (
            f"refs/heads/agent/{ref}: agent commit {other} "
            "lacks a valid agent signature "
            "(could not fetch GitHub signing keys, checked the local key only); "
            "push refused\n"
        ) in err
    assert local not in err


@pytest.mark.parametrize(
    "body", [b"invalid JSON", b"{}", b"[{}]", b"[null]", b'[{"key": 1}]']
)
def test_malformed_github_response_is_a_lookup_failure(
    signing_key_request: Mock, body: bytes
) -> None:
    signing_key_request.configure_mock(return_value=body)
    assert pg.SigningKeys().registered is None


def test_a_bad_signature_is_refused(
    repo: Path, monkeypatch: pytest.MonkeyPatch, agent_key: Path
) -> None:
    head = agent_commit(repo, agent_key)
    raw = git(repo, "cat-file", "commit", head)
    forged = raw.replace("\n\nagent", "\n\ntampered", 1)
    new = subprocess.run(
        ["git", "hash-object", "-t", "commit", "-w", "--stdin"],
        cwd=repo,
        input=forged + "\n",
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert push_agent(monkeypatch, new) == 1


@pytest.mark.usefixtures("agent_key")
def test_a_non_tip_agent_commit_is_refused(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_commit(repo, None)
    tip = commit(repo, "human")
    assert push_agent(monkeypatch, tip) == 1


@pytest.mark.usefixtures("agent_key")
def test_commits_below_the_remote_tip_are_not_checked(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    already_there = agent_commit(repo, None)
    tip = commit(repo, "human")
    assert push_agent(monkeypatch, tip) == 1
    assert guard(monkeypatch, tip, already_there) == 0


@pytest.mark.usefixtures("agent_key")
def test_a_new_branch_skips_commits_under_other_remote_refs(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    held = agent_commit(repo, None)
    git(repo, "push", "-q", "origin", f"{held}:refs/heads/other")
    tip = commit(repo, "human")
    assert guard(monkeypatch, tip) == 0


@pytest.mark.usefixtures("agent_key")
def test_an_existing_branch_skips_commits_under_other_remote_refs(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = git(repo, "rev-parse", "HEAD")
    held = agent_commit(repo, None)
    git(repo, "push", "-q", "origin", f"{held}:refs/heads/main-copy")
    tip = commit(repo, "human")
    assert guard(monkeypatch, tip, old) == 0


@pytest.mark.usefixtures("agent_key")
def test_an_existing_branch_skips_commits_under_remote_tags(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    old = git(repo, "rev-parse", "HEAD")
    held = agent_commit(repo, None)
    git(repo, "tag", "v1", held)
    tip = commit(repo, "human")
    assert guard(monkeypatch, tip, old) == 0


@pytest.mark.parametrize("message", [b"agent\r\nbody\r\n", b"caf\xe9"])
def test_a_signed_message_with_crlf_or_latin1_bytes_passes(
    message: bytes, repo: Path, monkeypatch: pytest.MonkeyPatch, agent_key: Path
) -> None:
    tip = agent_commit(repo, agent_key, message)
    assert push_agent(monkeypatch, tip) == 0


def test_a_sha256_repository_signature_is_read(tmp_path: Path, agent_key: Path) -> None:
    other = tmp_path / "sha256"
    other.mkdir()
    git(other, "init", "-q", "--object-format=sha256")
    tip = agent_commit(other, agent_key)
    raw = subprocess.run(
        ["git", "cat-file", "commit", tip], cwd=other, capture_output=True, check=True
    ).stdout
    assert b"\ngpgsig-sha256 " in raw
    assert pg.signature_fingerprint(raw) == pg.agent_fingerprint()


def test_a_signed_message_with_trailing_blank_lines_passes(
    repo: Path, monkeypatch: pytest.MonkeyPatch, agent_key: Path
) -> None:
    tip = agent_commit(repo, agent_key, b"agent\n\n\n")
    assert push_agent(monkeypatch, tip) == 0


@pytest.mark.usefixtures("agent_key")
def test_a_range_over_the_limit_is_refused(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    commit(repo, "one")
    tip = commit(repo, "two")
    monkeypatch.setattr(pg, "RANGE_LIMIT", 1)
    assert push_agent(monkeypatch, tip) == 1
    assert capsys.readouterr().err == (
        "refs/heads/agent/topic: the push adds over 1 commits; push refused\n"
    )


@pytest.mark.usefixtures("repo")
def test_a_range_that_cannot_be_listed_is_refused(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert push_agent(monkeypatch, "f" * 40) == 1
    assert capsys.readouterr().err == (
        "refs/heads/agent/topic: cannot list the commits to push; push refused\n"
    )


def test_an_unreadable_agent_key_refuses_closed(
    repo: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    head = agent_commit(repo, make_key(tmp_path, "agent"))
    monkeypatch.setenv("HOME", str(tmp_path / "empty"))
    assert push_agent(monkeypatch, head) == 1
    assert capsys.readouterr().err == (
        f"refs/heads/agent/topic: agent commit {head} lacks a valid agent signature; "
        "push refused\n"
    )


def test_a_signature_header_without_a_signature_is_empty() -> None:
    assert pg.signature_fingerprint(b"tree x\n\nmessage") == ""


def test_a_garbled_signature_has_no_fingerprint() -> None:
    raw = (
        b"tree x\ngpgsig -----BEGIN SSH SIGNATURE-----\n junk\n"
        b" -----END SSH SIGNATURE-----\n\nmsg"
    )
    assert pg.signature_fingerprint(raw) == ""


def test_signing_refuses_when_an_agent_socket_is_set(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SSH_AUTH_SOCK", "/nonexistent")
    with pytest.raises(AssertionError, match="never reach an agent"):
        agent_commit(repo, None)


def test_a_zero_exit_returns_its_output() -> None:
    done = run(
        [PYTHON, "-c", "import sys; sys.stdout.write(sys.stdin.read() + '!')"],
        timeout=30,
        stdin=b"hi",
    )
    assert (done.outcome, done.returncode, done.stdout) == (Outcome.OK, 0, b"hi!")
    assert done.ok


def test_a_nonzero_exit_is_failed_and_keeps_the_output() -> None:
    script = "import sys; sys.stderr.write('bad'); sys.exit(3)"
    done = run([PYTHON, "-c", script], timeout=30)
    assert (done.outcome, done.returncode, done.stderr) == (Outcome.FAILED, 3, b"bad")
    assert not done.ok


def test_a_program_past_the_limit_is_timed_out() -> None:
    done = run([PYTHON, "-c", "import time; time.sleep(60)"], timeout=0.5)
    assert (done.outcome, done.returncode) == (Outcome.TIMED_OUT, None)
    assert not done.ok


def test_a_missing_program_is_missing() -> None:
    done = run(["tbhbdev-no-such-program"], timeout=30)
    assert (done.outcome, done.returncode, done.stdout) == (Outcome.MISSING, None, b"")


def test_the_program_runs_in_the_given_directory(tmp_path: Path) -> None:
    script = "import os; print(os.getcwd())"
    done = run([PYTHON, "-c", script], timeout=30, cwd=tmp_path)
    assert done.stdout.decode().strip() == str(tmp_path.resolve())
