"""Hook installation and validation for run clones."""

import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Unpack

import pytest

from tbhbdev.agent import host_tools, process_group, runfiles
from tbhbdev.agent.model import Invalid
from tbhbdev.agent.worktree import (
    checkout as worktree_checkout,
)
from tbhbdev.agent.worktree import (
    clone as worktree_clone,
)
from tbhbdev.agent.worktree import (
    git as worktree_git,
)
from tbhbdev.agent.worktree import (
    hooks as worktree_hooks,
)
from tbhbdev.agent.worktree import (
    mirror as worktree_mirror,
)
from tbhbdev.testing.builders.agent_host_example import (
    HostGitOptions,
    commit,
    constant,
    git,
    repository,
    run_request,
)

RESOLVE = host_tools.resolve
IDENTITY_HOOKS = (
    ("prepare-commit-msg", "trailer"),
    ("commit-msg", "check"),
    ("post-commit", "consume"),
)
PATH_IDENTITY_HOOK = """#!/bin/sh
# tbhbdev agent identity hook (tbhbdev install)
export TBHBDEV_REQUIRE_IDENTITY=1
if ! command -v tbhbdev >/dev/null 2>&1; then
  echo "{hook}: tbhbdev is required on PATH for commit identity" >&2
  exit 1
fi
tbhbdev identity {verb} "$@" || exit $?
exec "$(dirname "$0")/{hook}.prek" "$@"
"""
PREK_HOOK = """#!/bin/sh
[ -f .pre-commit-config.yaml ] || [ -f prek.toml ] || exit 0
hooks=$(/example/prek list --hook-stage {stage}) || exit $?
[ -n "$hooks" ] || exit 0
exec /example/prek hook-impl --hook-type {stage} -- "$@"
"""
REFERENCE_TRANSACTION_HOOK = (
    "#!/bin/sh\n"
    '[ "$1" = prepared ] || exit 0\n'
    "branch=refs/heads/agent/example\n"
    "start=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\n"
    "start_ref=''\n"
    "split=refs/heads/agent/example-split\n"
    "while read -r _old new ref; do\n"
    '  case "$ref" in\n'
    '    "$branch")\n'
    '      case "$new" in\n'
    "        *[!0]*)\n"
    '          if [ -z "$start_ref" ] && '
    '! git merge-base --is-ancestor "$start" "$new"; then\n'
    "            printf 'reference-transaction: %s must descend from %s\\n' \\\n"
    '              "$branch" "$start" >&2\n'
    "            exit 1\n"
    "          fi\n"
    "          ;;\n"
    "      esac\n"
    "      ;;\n"
    '    "$split")\n'
    '      case "$new" in *[!0]*) deleting= ;; *) deleting=1 ;; esac\n'
    '      if [ -z "$start_ref" ] || [ -n "$deleting" ] ||\n'
    '         git show-ref --verify --quiet "$ref"; then\n'
    "        printf 'reference-transaction: %s may only be created\\n' "
    '"$ref" >&2\n'
    "        exit 1\n"
    "      fi\n"
    "      ;;\n"
    "    refs/heads/*)\n"
    "      printf 'reference-transaction: %s may only update %s\\n' "
    '"$ref" "$branch" >&2\n'
    "      exit 1\n"
    "      ;;\n"
    "  esac\n"
    "done\n"
)


def test_hook_installation_is_repeatable_private_and_read_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".git").mkdir()
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    original = Path.mkdir
    calls: list[tuple[str, int, bool]] = []

    def mkdir(path: Path, mode: int = 0o777, *, exist_ok: bool = False) -> None:
        calls.append((str(path), mode, exist_ok))
        original(path, mode=mode, exist_ok=exist_ok)

    monkeypatch.setattr(Path, "mkdir", mkdir)
    worktree_hooks.install_hooks(tmp_path, "example", "a" * 40)
    worktree_hooks.install_hooks(tmp_path, "example", "a" * 40)
    assert calls == [(str(tmp_path / ".git" / "hooks"), 0o700, True)] * 2
    hooks = tmp_path / ".git" / "hooks"
    assert hooks.stat().st_mode & 0o777 == 0o555
    assert {p.name for p in hooks.iterdir()} == {
        "pre-commit",
        "pre-push",
        "pre-push.prek",
        "reference-transaction",
        "prepare-commit-msg",
        "prepare-commit-msg.prek",
        "commit-msg",
        "commit-msg.prek",
        "post-commit",
        "post-commit.prek",
    }
    assert all(p.stat().st_mode & 0o777 == 0o555 for p in hooks.iterdir())


def test_unshipped_run_preserves_hook_text(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    worktree_hooks.install_hooks(tmp_path, "example", "a" * 40)
    hooks = tmp_path / ".git/hooks"
    for name, verb in IDENTITY_HOOKS:
        assert (hooks / name).read_text() == PATH_IDENTITY_HOOK.format(
            verb=verb, hook=name
        )
    for name in (
        "pre-commit",
        "pre-push",
        *(name for name, _ in IDENTITY_HOOKS),
    ):
        destination = name if name == "pre-commit" else f"{name}.prek"
        assert (hooks / destination).read_text() == PREK_HOOK.format(stage=name)
    run_env = {
        "TBHBDEV_RUN_NAME": "example",
        "TBHBDEV_RUN_START_REF": "",
        "TBHBDEV_RUN_START_COMMIT": "a" * 40,
        "TBHBDEV_RUN_START_TIP": "a" * 40,
        "TBHBDEV_RUN_LOG": str(tmp_path / "state/tbhbdev/agent-runs/example.log"),
    }
    pattern = (
        r"[\s]*((https|ssh|git\+ssh)://([^@/\s]+@)?(ssh\.)?github\.com(:[0-9]+)?/"
        r"|[^@/:\s]+@github\.com:)tbhb-dev/[^/\s]+/?[\s]*"
    )
    expected_pre_push = "\n".join(
        (
            f"#!{Path(sys.base_prefix, 'bin', 'python3')}",
            "# tbhbdev agent identity hook (tbhbdev install)",
            "import os",
            "import pathlib",
            "import re",
            "import shutil",
            "import subprocess",
            "import sys",
            "",
            "payload = sys.stdin.buffer.read()",
            f"run_env = {run_env!r}",
            "status = 0",
            'if shutil.which("tbhbdev"):',
            "    status = subprocess.run(",
            '        ["tbhbdev", "pre-push-guard", *sys.argv[1:]],',
            "        input=payload, env=os.environ | run_env, check=False,",
            "    ).returncode",
            "else:",
            '    target = sys.argv[2].strip() if len(sys.argv) > 2 else ""',
            "    if not target:",
            (
                '        print("pre-push: cannot determine the push destination", '
                "file=sys.stderr)"
            ),
            (
                f"    org_target = re.fullmatch({pattern!r}, target, "
                "re.IGNORECASE | re.ASCII)"
            ),
            "    if not target or run_env or org_target:",
            (
                '        print("pre-push: tbhbdev is not on PATH; push refused", '
                "file=sys.stderr)"
            ),
            "        print(",
            '            "pre-push: install tbhbdev on PATH and run "',
            '            "tbhbdev install",',
            "            file=sys.stderr,",
            "        )",
            "        status = 1",
            'next_hook = pathlib.Path(__file__).with_name("pre-push.prek")',
            "if next_hook.is_file():",
            (
                "    result = subprocess.run([str(next_hook), *sys.argv[1:]], "
                "input=payload, check=False)"
            ),
            "    status = status or result.returncode",
            "sys.exit(status)",
            "",
        )
    )
    assert (hooks / "pre-push").read_text() == expected_pre_push
    assert (hooks / "reference-transaction").read_text() == REFERENCE_TRANSACTION_HOOK


def patch_shipped_program(path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    bundle = path / "state/agent-runs/n.cli"
    monkeypatch.setattr(
        "tbhbdev.agent.bundle.home.module_file",
        constant(str(bundle / "lib/tbhbdev/__init__.py")),
    )
    return bundle / "bin/tbhbdev"


@pytest.fixture
def shipped_program(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    return patch_shipped_program(tmp_path / "with space", monkeypatch)


def test_shipped_run_hook_text(tmp_path: Path, shipped_program: Path) -> None:
    (tmp_path / ".git").mkdir()
    worktree_hooks.install_hooks(tmp_path, "example", "a" * 40)
    hooks = tmp_path / ".git/hooks"
    for name, verb in IDENTITY_HOOKS:
        text = (hooks / name).read_text()
        assert f"program={shlex.quote(str(shipped_program))}\n" in text
        assert "command -v tbhbdev" in text
        assert f'"$program" identity {verb} "$@"' in text
    pre_push = (hooks / "pre-push").read_text()
    assert f"program = {str(shipped_program)!r}\n" in pre_push
    assert 'os.access(program, os.X_OK) else shutil.which("tbhbdev")' in pre_push


@pytest.mark.parametrize(
    ("name", "refusal"),
    [
        ("prepare-commit-msg", "tbhbdev is required on PATH for commit identity"),
        ("pre-push", "tbhbdev is not on PATH; push refused"),
    ],
)
def test_shipped_hook_prefers_bundle_then_falls_back_or_refuses(
    tmp_path: Path, shipped_program: Path, name: str, refusal: str
) -> None:
    (tmp_path / ".git").mkdir()
    worktree_hooks.install_hooks(tmp_path, "example", "a" * 40)
    path_bin = tmp_path / "bin"
    path_bin.mkdir()
    dirname = shutil.which("dirname")
    assert dirname is not None
    (path_bin / "dirname").symlink_to(dirname)
    path_program = path_bin / "tbhbdev"
    shipped_program.parent.mkdir(parents=True)
    for program, marker in ((shipped_program, "bundle"), (path_program, "path")):
        program.write_text(f'#!/bin/sh\nprintf "%s\\n" {marker} > "$HOOK_MARKER"\n')
        program.chmod(0o755)
    marker_file = tmp_path / "marker"
    hook = tmp_path / ".git/hooks" / name
    # The Bazel Python interpreter path can exceed the shebang length limit.
    command = [sys.executable, hook] if name == "pre-push" else [hook]
    env = {"PATH": str(path_bin), "HOOK_MARKER": str(marker_file)}
    for program, marker in ((shipped_program, "bundle"), (path_program, "path")):
        result = subprocess.run(
            command, input="", capture_output=True, text=True, env=env, check=False
        )
        assert result.returncode == 0, result.stderr
        assert marker_file.read_text() == f"{marker}\n"
        marker_file.unlink()
        program.unlink()
    result = subprocess.run(
        command, input="", capture_output=True, text=True, env=env, check=False
    )
    assert result.returncode == 1
    assert refusal in result.stderr
    assert not marker_file.exists()


@pytest.mark.parametrize("shipped", [False, True])
def test_run_hook_probe_uses_run_program(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, shipped: bool
) -> None:
    program = "tbhbdev"
    if shipped:
        program = str(patch_shipped_program(tmp_path, monkeypatch))
    hooks = tmp_path / ".git/hooks"
    calls: list[list[str]] = []

    def probe(command: list[str], **_options: Unpack[HostGitOptions]) -> str:
        calls.append(command)
        return str(hooks)

    monkeypatch.setattr(subprocess, "check_output", probe)
    worktree_hooks.verify_run_hooks(tmp_path, {})
    assert calls == [
        ["git", "rev-parse", "--path-format=absolute", "--git-path", "hooks"],
        [program, "identity", "trailer", "--dry-run"],
    ]


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        ("disabled", r"^effective core\.hooksPath does not select the run's hooks$"),
        ("missing", "run hook reference-transaction is missing"),
        ("mode", "run hook reference-transaction is missing or not executable"),
    ],
)
def test_run_hook_verification_refuses_invalid_git_hooks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str, message: str
) -> None:
    _, clone = repository(tmp_path)
    workspace = worktree_checkout.create(clone, "example", run_request())
    hook = workspace / ".git/hooks/reference-transaction"
    env = dict(os.environ)
    if failure == "disabled":
        env.update(
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0="core.hooksPath",
            GIT_CONFIG_VALUE_0=os.devnull,
        )
    elif failure == "missing":
        hook.parent.chmod(0o755)
        hook.unlink()
    else:
        hook.chmod(0o444)
    output = subprocess.check_output

    def probe(command: list[str], **options: Unpack[HostGitOptions]) -> str:
        assert options == {
            "cwd": workspace,
            "env": env,
            "stderr": subprocess.PIPE,
            "text": True,
            "timeout": 30,
        }
        return output(command, **options)

    monkeypatch.setattr(subprocess, "check_output", probe)
    if failure == "disabled":
        with pytest.raises(Invalid, match=message):
            worktree_hooks.verify_run_hooks(workspace, env)
    else:
        with pytest.raises(Invalid, match=message):
            worktree_hooks.verify_hook_files(workspace)


def test_hook_installation_precedes_checkout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, clone = repository(tmp_path)
    install = worktree_hooks.install_hooks

    def checked(path: Path, name: str, start: str, *, start_ref: str | None) -> None:
        assert not (path / "tracked").exists()
        assert name == "ordered"
        assert start == git(clone, "rev-parse", "HEAD")
        install(path, name, start, start_ref=start_ref)

    monkeypatch.setattr(worktree_hooks, "install_hooks", checked)
    worktree_checkout.create(clone, "ordered", run_request())


def test_run_reference_transaction(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed, clone = repository(tmp_path)
    outside = git(seed, "rev-parse", "HEAD")
    start = commit(seed, "run start")
    git(seed, "push", "origin", "main")
    path = worktree_checkout.create(clone, "example", run_request())
    branch = "refs/heads/agent/example"

    binary = tmp_path / "bin"
    binary.mkdir()
    tool = binary / "tbhbdev"
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{binary}:{os.environ['PATH']}")
    git(path, "config", "user.name", "Example")
    git(path, "config", "user.email", "example@example.test")
    git(path, "config", "commit.gpgsign", "false")

    for args, reason in (
        (("checkout", "-b", "other"), f"refs/heads/other may only update {branch}"),
        (("reset", "--hard", outside), f"{branch} must descend from {start}"),
    ):
        result = subprocess.run(
            ["git", *args], cwd=path, capture_output=True, text=True, check=False
        )
        assert result.returncode != 0
        assert f"reference-transaction: {reason}" in result.stderr
        assert git(path, "rev-parse", "HEAD") == start

    (path / "run.txt").write_text("run change\n")
    git(path, "add", "run.txt")
    git(path, "commit", "-qm", "run change")
    upstream = commit(seed, "upstream change")
    git(seed, "push", "origin", "main")
    git(path, "fetch", str(tmp_path / "origin"), "main:refs/remotes/upstream/main")
    git(path, "rebase", "upstream/main")
    assert git(path, "rev-parse", "HEAD^") == upstream

    (path / "run.txt").write_text("stashed change\n")
    git(path, "stash", "push")
    git(path, "stash", "pop")
    assert (path / "run.txt").read_text() == "stashed change\n"
    git(path, "restore", "run.txt")
    git(path, "tag", "point")
    git(path, "switch", "--detach", outside)
    git(path, "commit", "--allow-empty", "-qm", "detached change")
    git(path, "branch", "-D", "agent/example")
    assert git(path, "for-each-ref", branch) == ""
    assert git(path, "rev-parse", "point^") == upstream


def test_start_ref_run_creates_the_split_ref_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed, clone = repository(tmp_path)
    ref = "refs/heads/fix/topic"
    git(seed, "push", "origin", f"HEAD:{ref}")
    request = run_request(start_ref=ref, fetch_refs=[ref])
    path = worktree_checkout.create(clone, "example", request)
    tool = tmp_path / "bin" / "tbhbdev"
    tool.parent.mkdir()
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tool.parent}:{os.environ['PATH']}")
    split = "refs/heads/agent/example-split"

    git(path, "branch", "agent/example-split")
    head = git(path, "rev-parse", "HEAD")
    assert git(path, "rev-parse", split) == head
    git(path, "config", "user.name", "Example")
    git(path, "config", "user.email", "example@example.test")
    git(path, "config", "commit.gpgsign", "false")
    git(path, "commit", "--allow-empty", "-qm", "later")
    for args in (
        ("update-ref", split, "HEAD"),
        ("branch", "-D", "agent/example-split"),
        ("branch", "agent/example-other"),
    ):
        result = subprocess.run(
            ["git", *args], cwd=path, capture_output=True, text=True, check=False
        )
        assert result.returncode != 0
        assert "reference-transaction: refs/heads/agent/example-" in result.stderr


def test_run_without_a_start_ref_cannot_create_the_split_ref(
    tmp_path: Path,
) -> None:
    _, clone = repository(tmp_path)
    path = worktree_checkout.create(clone, "example", run_request())
    result = subprocess.run(
        ["git", "branch", "agent/example-split"],
        cwd=path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "may only be created" in result.stderr


def test_hook_lock_covers_nested_directories_and_data(tmp_path: Path) -> None:
    (tmp_path / ".git/hooks/nested").mkdir(parents=True)
    data = tmp_path / ".git/hooks/nested/data"
    data.write_text("fixture")
    data.chmod(0o644)
    worktree_hooks.install_hooks(tmp_path, "example", "a" * 40)
    assert data.stat().st_mode & 0o777 == 0o444
    assert data.parent.stat().st_mode & 0o777 == 0o555
    assert data.parent.parent.stat().st_mode & 0o777 == 0o555


@pytest.mark.parametrize("mode", [0o001, 0o010, 0o100])
def test_hook_lock_preserves_executable_type(tmp_path: Path, mode: int) -> None:
    (tmp_path / ".git/hooks").mkdir(parents=True)
    executable = tmp_path / ".git/hooks/extra-script"
    executable.write_text("#!/bin/sh\n")
    executable.chmod(mode)
    worktree_hooks.install_hooks(tmp_path, "example", "a" * 40)
    assert executable.stat().st_mode & 0o777 == 0o555


def test_missing_prek_reaches_supervisor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("PATH", host_tools.search())
    monkeypatch.setattr(host_tools, "resolve", RESOLVE)
    monkeypatch.setattr(worktree_git, "git", constant(""))
    monkeypatch.setattr(worktree_mirror, "configure_mirror", constant(None))
    monkeypatch.setattr(worktree_mirror, "fetch_commit", constant("a" * 40))
    monkeypatch.setattr(worktree_clone, "clone_run", constant(None))
    monkeypatch.setattr(host_tools.shutil, "which", constant(None))
    monkeypatch.setattr(process_group, "boot_id", constant("example-boot"))
    (tmp_path / ".worktrees" / "agent-example" / ".git").mkdir(parents=True)
    files = runfiles.RunFiles(tmp_path / "runs", "example")
    with pytest.raises(Invalid) as caught:
        process_group.prepare(
            lambda: worktree_checkout.create(tmp_path, "example", run_request()),
            files,
            time.monotonic() + 5,
            0,
        )
    assert str(caught.value) == (
        "run preparation failed at hook install: host executable prek was not found "
        "on PATH [redacted]"
    )
