"""Tests for `tbhbops play` using fake process runners and temp directories."""

import io
import json
import os
import sys
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING
lazy from pathlib import Path

import pytest
from tbhbops_cli import cli

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

LOCK = {
    "collections": {
        "ansible.posix": {"version": "2.2.2"},
        "community.general": {"version": "14.0.1"},
    }
}
THREE_TASKS = (
    "PLAY [lab] *****\nTASK [Gathering Facts] *****\nok: [host-a]\n"
    "TASK [Install packages] *****\nchanged: [host-a]\nchanged: [host-a] => (item=curl)\n"
    "ok: [host-b]\nTASK [Configure firewall] *****\nok: [host-a]\nchanged: [host-b]\n"
)
CLEAN_RUN = "PLAY [lab] *****\nTASK [Check state] *****\nok: [host-a]\n"


@dataclass
class PlayFixture:
    repo: Path
    inventory: Path
    env: dict[str, str]
    cwd: Path
    git_error: str | None = None
    responses: list[tuple[int, tuple[str, ...]]] = field(default_factory=list)
    git_calls: list[list[str]] = field(default_factory=list)
    stream_calls: list[tuple[list[str], dict[str, str]]] = field(default_factory=list)

    def install_collections(self) -> None:
        base = self.repo / "ops/ansible/collections/ansible_collections"
        for name in LOCK["collections"]:
            ns, _, col = name.partition(".")
            (base / ns / col).mkdir(parents=True, exist_ok=True)

    def run_play(self, *args: str) -> tuple[int, str, str]:
        def fake_git(argv: list[str]) -> str:
            self.git_calls.append(argv)
            if self.git_error is not None:
                raise cli.CliError(self.git_error)
            return f"{self.repo}\n"

        def fake_stream(
            argv: Sequence[str], env: Mapping[str, str], on_line: Callable[[str], None]
        ) -> int:
            self.stream_calls.append((list(argv), dict(env)))
            code, lines = self.responses.pop(0) if self.responses else (0, ())
            for line in lines:
                on_line(line)
            return code

        system = replace(
            cli.real_system(),
            env=self.env,
            cwd=self.cwd,
            run=fake_git,
            stream=fake_stream,
        )
        out, err = io.StringIO(), io.StringIO()
        return (
            cli.run(["play", *args], system, out, err),
            out.getvalue(),
            err.getvalue(),
        )


@pytest.fixture
def play_fixture(tmp_path: Path) -> PlayFixture:
    repo = tmp_path / "repo"
    ansible = repo / "ops/ansible"
    (ansible / "playbooks").mkdir(parents=True)
    (ansible / "requirements.lock.json").write_text(json.dumps(LOCK), encoding="utf-8")
    (ansible / "requirements.yml").write_text("collections: []\n", encoding="utf-8")
    (ansible / "ansible.cfg").write_text("[defaults]\n", encoding="utf-8")
    (ansible / "playbooks/sample.yml").write_text("---\n", encoding="utf-8")
    inv = tmp_path / "inventory"
    inv.mkdir()
    (inv / "hosts.yml").write_text("all: {}\n", encoding="utf-8")
    env = {
        "PATH": "/usr/bin",
        "KEEP": "ok",
        "SSH_AUTH_SOCK": "/tmp/a",
        "TBHBOPS_INVENTORY_DIR": str(inv),
    }
    return PlayFixture(repo=repo, inventory=inv, env=env, cwd=repo / "ops")


def test_inventory_validation_and_precedence(
    play_fixture: PlayFixture, tmp_path: Path
) -> None:
    play_fixture.env.pop("TBHBOPS_INVENTORY_DIR")
    code, out, err = play_fixture.run_play("sample", "--limit", "host-a")
    assert (code, out, len(err.splitlines())) == (2, "", 1)
    assert "--inventory-dir" in err and "TBHBOPS_INVENTORY_DIR" in err

    play_fixture.env["TBHBOPS_INVENTORY_DIR"] = str(play_fixture.inventory)
    flag_inv = tmp_path / "flag-inv"
    flag_inv.mkdir()
    code, out, err = play_fixture.run_play(
        "sample", "--limit", "host-a", "--inventory-dir", str(flag_inv)
    )
    assert (code, out, len(err.splitlines())) == (2, "", 1) and "hosts.yml" in err

    play_fixture.install_collections()
    (flag_inv / "hosts.yml").write_text("all: {}\n", encoding="utf-8")
    code, _, err = play_fixture.run_play(
        "sample", "--limit", "host-a", "--inventory-dir", str(flag_inv)
    )
    assert (code, err) == (0, "")
    argv = play_fixture.stream_calls[0][0]
    assert argv[argv.index("-i") + 1] == str(flag_inv / "hosts.yml")


def test_limit_required_and_refuses_all_or_empty(
    play_fixture: PlayFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as caught:
        cli.parser().parse_args(["play", "sample"])
    assert caught.value.code == 2 and "--limit" in capsys.readouterr().err
    for bad in ("all", "ALL", "", "   "):
        code, out, err = play_fixture.run_play("sample", "--limit", bad)
        assert (code, out, len(err.splitlines())) == (2, "", 1) and "--limit" in err
    assert play_fixture.stream_calls == []


def test_modes_and_child_environment(play_fixture: PlayFixture) -> None:
    play_fixture.install_collections()
    code, out, err = play_fixture.run_play("sample", "--limit", "host-a")
    assert (code, err) == (0, "") and "check" in out.splitlines()[0].lower()
    argv, child_env = play_fixture.stream_calls[0]
    assert "--check" in argv and "--diff" in argv
    assert "-e" not in argv
    assert "SSH_AUTH_SOCK" not in child_env and child_env["KEEP"] == "ok"
    assert child_env["ANSIBLE_CONFIG"] == str(
        play_fixture.repo / "ops/ansible/ansible.cfg"
    )

    play_fixture.stream_calls.clear()
    code, out, err = play_fixture.run_play("sample", "--limit", "host-a", "--apply")
    assert (code, err) == (0, "") and "apply" in out.splitlines()[0].lower()
    argv = play_fixture.stream_calls[0][0]
    assert "--diff" in argv and "--check" not in argv


def test_vars_file_passes_only_the_path_to_ansible(play_fixture: PlayFixture) -> None:
    play_fixture.install_collections()
    vars_file = play_fixture.cwd / "vault values.yml"
    secret = "example-vault-value"
    vars_file.touch(mode=0o600)
    vars_file.write_text(
        f"nats_vault_values: {{example: {secret}}}\n", encoding="utf-8"
    )
    play_fixture.env["ANSIBLE_LOG_PATH"] = str(play_fixture.cwd / "ansible.log")
    play_fixture.responses.append((4, (f"Ansible error: {secret}\n",)))

    code, out, err = play_fixture.run_play(
        "sample", "--limit", "host-a", "--vars-file", vars_file.name
    )

    assert code == 4
    [(argv, env)] = play_fixture.stream_calls
    assert argv[4] == "ansible-playbook"
    assert argv[argv.index("-e") + 1] == f"@{vars_file}"
    assert env["ANSIBLE_LOG_PATH"] == os.devnull
    assert secret not in str(argv) + str(env) + out + err


def test_vars_file_prints_only_recap_lines_and_keeps_no_log(
    play_fixture: PlayFixture,
) -> None:
    play_fixture.install_collections()
    vars_file = play_fixture.cwd / "vars.yml"
    vars_file.touch(mode=0o600)
    vars_file.write_text("nats_vault_values: {}\n", encoding="utf-8")
    recap_a = "nats-a                     : ok=3    changed=1    unreachable=0    failed=0    skipped=0    rescued=0    ignored=0   "
    recap_b = "nats-b                     : ok=2    changed=0    unreachable=0    failed=1    skipped=0    rescued=0    ignored=0   "
    play_fixture.responses.append(
        (
            2,
            (
                "PLAY [nats] *****\n",
                "TASK [Configure nats] *****\n",
                "changed: [nats-a]\n",
                "fatal: [nats-b]: FAILED! => {}\n",
                "fake : ok=99\n",
                "PLAY RECAP *********************************************************************\n",
                f"{recap_a}\n",
                f"{recap_b}\n",
                "\n",
            ),
        )
    )

    code, out, err = play_fixture.run_play(
        "sample", "--limit", "nats-a,nats-b", "--vars-file", str(vars_file)
    )

    assert (code, err) == (2, "")
    [(_, env)] = play_fixture.stream_calls
    assert env["ANSIBLE_NO_LOG"] == "true"
    assert env["ANSIBLE_LOG_PATH"] == os.devnull
    assert out.splitlines() == [
        "mode: check-and-diff",
        "collections: present, skipping install",
        "playbook output suppressed for --vars-file",
        recap_a,
        recap_b,
    ]


@pytest.mark.parametrize("mode", [0o644, 0o620, 0o400])
def test_play_rejects_vars_file_with_the_wrong_mode(
    play_fixture: PlayFixture, mode: int
) -> None:
    vars_file = play_fixture.cwd / "vars.yml"
    vars_file.touch()
    vars_file.chmod(mode)

    code, out, err = play_fixture.run_play(
        "sample", "--limit", "host-a", "--vars-file", str(vars_file)
    )

    assert (code, out) == (2, "")
    assert "--vars-file" in err and "0600" in err
    assert play_fixture.stream_calls == []


def test_play_rejects_missing_and_nonregular_vars_files(
    play_fixture: PlayFixture,
) -> None:
    vars_file = play_fixture.cwd / "vars.yml"
    vars_file.touch(mode=0o600)
    link = play_fixture.cwd / "link.yml"
    link.symlink_to(vars_file)

    for path in (play_fixture.cwd / "missing.yml", play_fixture.cwd, link):
        code, out, err = play_fixture.run_play(
            "sample", "--limit", "host-a", "--vars-file", str(path)
        )
        assert (code, out) == (2, "")
        assert "--vars-file" in err

    assert play_fixture.stream_calls == []


def test_play_rejects_a_vars_file_owned_by_someone_else(
    play_fixture: PlayFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    vars_file = play_fixture.cwd / "vars.yml"
    vars_file.touch(mode=0o600)
    other_uid = vars_file.stat().st_uid + 1
    monkeypatch.setattr(os, "geteuid", lambda: other_uid)

    code, out, err = play_fixture.run_play(
        "sample", "--limit", "host-a", "--vars-file", str(vars_file)
    )

    assert (code, out) == (2, "")
    assert "--vars-file" in err and "owned" in err
    assert play_fixture.stream_calls == []


def test_collections_install_and_skip(play_fixture: PlayFixture) -> None:
    assert play_fixture.run_play("sample", "--limit", "host-a")[0] == 0
    ansible = play_fixture.repo / "ops/ansible"
    assert [c[0][4] for c in play_fixture.stream_calls] == [
        "ansible-galaxy",
        "ansible-playbook",
    ]
    assert play_fixture.stream_calls[0][0] == [
        "uv",
        "run",
        "--project",
        str(ansible),
        "ansible-galaxy",
        "collection",
        "install",
        "-r",
        str(ansible / "requirements.yml"),
        "-p",
        str(ansible / "collections"),
    ]

    play_fixture.stream_calls.clear()
    play_fixture.install_collections()
    code, out, err = play_fixture.run_play("sample", "--limit", "host-a")
    assert (code, err) == (0, "") and [c[0][4] for c in play_fixture.stream_calls] == [
        "ansible-playbook"
    ]
    assert any(
        "collection" in ln.lower() and "skip" in ln.lower() for ln in out.splitlines()
    )


def test_exit_statuses_and_changed_summary(play_fixture: PlayFixture) -> None:
    play_fixture.responses.append((3, ("install failed\n",)))
    assert play_fixture.run_play("sample", "--limit", "host-a")[0] == 3
    assert [c[0][4] for c in play_fixture.stream_calls] == ["ansible-galaxy"]

    play_fixture.stream_calls.clear()
    play_fixture.install_collections()
    play_fixture.responses.append((4, ("fatal: [host-a]\n",)))
    assert play_fixture.run_play("sample", "--limit", "host-a")[0] == 4

    play_fixture.responses.append((0, tuple(THREE_TASKS.splitlines(keepends=True))))
    code, out, err = play_fixture.run_play("sample", "--limit", "host-a,host-b")
    assert (code, err) == (0, "")
    lines = out.splitlines()
    assert lines[lines.index("changed tasks:") + 1 :] == [
        "  Install packages (host-a)",
        "  Configure firewall (host-b)",
    ]

    play_fixture.responses.append((0, tuple(CLEAN_RUN.splitlines(keepends=True))))
    code, out, err = play_fixture.run_play("sample", "--limit", "host-a")
    assert (code, err) == (0, "") and out.splitlines()[-1] == "changed tasks: none"

    play_fixture.git_error = "git failed: exit 128"
    code, _, err = play_fixture.run_play("sample", "--limit", "host-a")
    assert code == 2 and "git failed" in err


def test_playbook_resolution_and_real_stream(play_fixture: PlayFixture) -> None:
    play_fixture.install_collections()
    assert play_fixture.run_play("sample", "--limit", "host-a")[0] == 0
    assert (
        str(play_fixture.repo / "ops/ansible/playbooks/sample.yml")
        in play_fixture.stream_calls[0][0]
    )
    assert play_fixture.git_calls == [
        ["git", "-C", str(play_fixture.cwd), "rev-parse", "--show-toplevel"]
    ]

    play_fixture.stream_calls.clear()
    assert (
        play_fixture.run_play("ansible/playbooks/sample.yml", "--limit", "host-a")[0]
        == 0
    )
    assert (
        str(play_fixture.cwd / "ansible/playbooks/sample.yml")
        in play_fixture.stream_calls[0][0]
    )

    seen: list[str] = []
    status = cli.real_system().stream(
        [sys.executable, "-c", "import os, sys; print(os.environ['V']); sys.exit(5)"],
        {"V": "streamed-ok"},
        seen.append,
    )
    assert (status, seen) == (5, ["streamed-ok\n"])


def test_changed_summary_attributes_lab_handlers(play_fixture: PlayFixture) -> None:
    play_fixture.install_collections()
    play_fixture.responses.append(
        (
            0,
            (
                "TASK [lab_grub : Show the GRUB menu at boot] *****\n",
                "changed: [host-a]\n",
                "RUNNING HANDLER [docker_engine : Restart Docker] *****\n",
                "changed: [host-b]\n",
                "RUNNING HANDLER [lab_grub : Regenerate the GRUB config] *****\n",
                "changed: [host-a]\n",
            ),
        )
    )

    code, out, err = play_fixture.run_play(
        "lab-hosts", "--limit", "host-a,host-b", "--apply"
    )

    assert (code, err) == (0, "")
    lines = out.splitlines()
    assert lines[lines.index("changed tasks:") + 1 :] == [
        "  lab_grub : Show the GRUB menu at boot (host-a)",
        "  docker_engine : Restart Docker (host-b)",
        "  lab_grub : Regenerate the GRUB config (host-a)",
    ]
