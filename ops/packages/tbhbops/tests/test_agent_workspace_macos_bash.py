"""Check macOS bash 5 installation, symlinking, and login PATH management."""

# cspell:ignore blockinfile

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

ROOT = next(path for path in Path(__file__).parents if (path / "ansible").is_dir())
ROLE = ROOT / "ansible/roles/agent_workspace"
CA_ROLE = ROOT / "ansible/roles/ca_client_trust"
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text(encoding="utf-8"))
MAIN = yaml.safe_load((ROLE / "tasks/main.yml").read_text(encoding="utf-8"))
MACOS_BASH = yaml.safe_load((ROLE / "tasks/macos-bash.yml").read_text(encoding="utf-8"))
INCLUDE_TASK = next(
    t for t in MAIN if t.get("ansible.builtin.include_tasks") == "macos-bash.yml"
)
REQUIRED_LOCKFILE_PLATFORMS = "macos-arm64,linux-arm64,linux-x64"


def _templar(**variables: object) -> Templar:
    return Templar(loader=DataLoader(), variables=DEFAULTS | variables)


def _find_task(module: str) -> dict[str, object]:
    [task] = [t for t in MACOS_BASH[0]["block"] if module in t]
    return task


def _find_blockinfile(filename: str) -> dict[str, object]:
    [task] = [
        t["ansible.builtin.blockinfile"]
        for t in MACOS_BASH[0]["block"]
        if "ansible.builtin.blockinfile" in t
        and Path(t["ansible.builtin.blockinfile"]["path"]).name == filename
    ]
    return task


def _write_fake_mise(bin_dir: Path, real_bash: str) -> None:
    mise = bin_dir / "mise"
    mise.write_text(
        f"""#!/usr/bin/env bash
set -euo pipefail
config="$HOME/.config/mise/config.toml"
install_root="$HOME/.local/share/mise/installs/conda-bash"
case "${{1:-}}" in
  ls)
    if [[ -f "$config" ]]; then
      v=$(sed -n 's/^"conda:bash" = "\\([^"]*\\)"$/\\1/p' "$config" | head -n 1)
      if [[ -n $v && -x "$install_root/$v/bin/bash" ]]; then
        printf 'conda:bash  %s  ~/.config/mise/config.toml  %s\\n' "$v" "$v"
      fi
    fi ;;
  where)
    v="${{2#conda:bash@}}"
    [[ -d "$install_root/$v" ]] && printf '%s\\n' "$install_root/$v" || exit 1 ;;
  use)
    [[ ${{2:-}} == --global && ${{3:-}} == conda:bash@* ]] || exit 2
    [[ ${{MISE_LOCKFILE_PLATFORMS:-}} == {REQUIRED_LOCKFILE_PLATFORMS} ]] || exit 1
    v="${{3#conda:bash@}}"
    mkdir -p "$HOME/.config/mise" "$install_root/$v/bin"
    printf '[tools]\\n"conda:bash" = "%s"\\n' "$v" > "$config"
    printf '#!/bin/sh\\nexec "{real_bash}" "$@"\\n' > "$install_root/$v/bin/bash"
    chmod 0755 "$install_root/$v/bin/bash" ;;
  *) exit 2 ;;
esac
""",
        encoding="utf-8",
    )
    mise.chmod(0o755)


def _run_bash_script(
    home: Path, bin_dir: Path, mode: str
) -> subprocess.CompletedProcess[str]:
    script = (ROLE / "files/bash.sh").read_text(encoding="utf-8")
    return subprocess.run(
        ["/bin/bash", "-c", script, "workspace-bash", mode],
        cwd=home,
        env={
            "HOME": str(home),
            "PATH": f"{home / '.local/bin'}:{bin_dir}:/usr/bin:/bin",
        },
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


@pytest.mark.parametrize(("system", "expected"), [("Darwin", True), ("Linux", False)])
def test_macos_bash_tasks_gated_on_darwin(system: str, expected: bool) -> None:
    templar = _templar(ansible_facts={"system": system})
    assert (
        templar.evaluate_conditional(trust_as_template(INCLUDE_TASK["when"]))
        is expected
    )


@pytest.mark.parametrize(
    ("workspace_user", "expected_accounts"),
    [("agent", ["agent", "ops"]), ("ops", ["ops"])],
)
def test_macos_bash_targets_workspace_user_and_ops(
    workspace_user: str, expected_accounts: list[str]
) -> None:
    accounts = _templar(
        ansible_facts={"system": "Darwin"},
        agent_workspace_user=workspace_user,
    ).template(trust_as_template(INCLUDE_TASK["loop"]))
    assert accounts == expected_accounts


def test_macos_bash_block_runs_as_each_account_with_distinct_marker() -> None:
    outer = MACOS_BASH[0]
    assert outer["become"] is True
    assert outer["become_user"] == "{{ agent_workspace_bash_account }}"
    assert outer["environment"]["HOME"] == "{{ agent_workspace_bash_home }}"
    assert "/opt/homebrew/bin" in outer["environment"]["PATH"]

    ca_account = yaml.safe_load(
        (CA_ROLE / "tasks/macos-account.yml").read_text(encoding="utf-8")
    )
    ca_marker = next(
        t["ansible.builtin.blockinfile"]["marker"]
        for t in ca_account[-1]["block"]
        if "ansible.builtin.blockinfile" in t
    )
    bash_marker = _find_blockinfile(".zprofile")["marker"]
    assert bash_marker != ca_marker
    assert "{mark}" in bash_marker


def test_bash_script_installs_links_and_is_idempotent(tmp_path: Path) -> None:
    real_bash = shutil.which("bash")
    assert real_bash is not None
    home = tmp_path / "Users" / "agent"
    home.mkdir(parents=True)
    bin_dir = tmp_path / "tools-bin"
    bin_dir.mkdir()
    _write_fake_mise(bin_dir, real_bash)

    preview = _run_bash_script(home, bin_dir, "check")
    assert preview.returncode == 0, preview.stderr
    assert preview.stdout.strip() == "changed"
    assert not (home / ".local/bin/bash").exists()
    assert not (home / ".config/mise/config.toml").exists()

    first = _run_bash_script(home, bin_dir, "apply")
    assert first.returncode == 0, first.stderr
    assert first.stdout.strip() == "changed"
    link = home / ".local/bin/bash"
    expected_target = home / ".local/share/mise/installs/conda-bash/5.3/bin/bash"
    assert link.is_symlink()
    assert os.readlink(link) == str(expected_target)
    assert '"conda:bash" = "5.3"' in (home / ".config/mise/config.toml").read_text(
        encoding="utf-8"
    )

    for mode in ("apply", "check"):
        repeat = _run_bash_script(home, bin_dir, mode)
        assert repeat.returncode == 0, repeat.stderr
        assert repeat.stdout.strip() == "ok"

    link.unlink()
    link.symlink_to("/bin/bash")
    repair = _run_bash_script(home, bin_dir, "apply")
    assert repair.returncode == 0, repair.stderr
    assert repair.stdout.strip() == "changed"
    assert os.readlink(link) == str(expected_target)


def test_zsh_login_puts_local_bin_first_and_runs_bash_5(tmp_path: Path) -> None:
    real_bash = shutil.which("bash")
    assert real_bash is not None
    home = tmp_path / "Users" / "ops"
    home.mkdir(parents=True)
    bin_dir = tmp_path / "tools-bin"
    bin_dir.mkdir()
    _write_fake_mise(bin_dir, real_bash)
    assert _run_bash_script(home, bin_dir, "apply").returncode == 0

    for name in (".zshenv", ".zprofile"):
        (home / name).write_text(_find_blockinfile(name)["block"], encoding="utf-8")
    # Model macOS path_helper putting the system directories ahead of inherited entries.
    system_profile = tmp_path / "zprofile"
    system_profile.write_text('export PATH="/bin:/usr/bin:$PATH"\n', encoding="utf-8")

    probe_cmd = (
        '. "$HOME/.zshenv"; . "$1"; . "$HOME/.zprofile"; '
        'printf "%s\\n" "$PATH"; '
        '. "$HOME/.zprofile"; '
        'printf "%s\\n" "$PATH"; '
        "command -v bash; "
        "bash -c 'declare -A x; x[a]=1; echo ${x[a]}'"
    )
    probe = subprocess.run(
        ["/bin/sh", "-c", probe_cmd, "zsh-login", str(system_profile)],
        env={"HOME": str(home), "PATH": str(bin_dir)},
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert probe.returncode == 0, probe.stderr
    first_path, path_line, bash_path, assoc_output = probe.stdout.splitlines()
    assert path_line == first_path
    assert path_line.split(":")[0] == str(home / ".local/bin")
    assert bash_path == str(home / ".local/bin/bash")
    assert assoc_output == "1"


def test_zshenv_convergence_removes_hand_edit_without_touching_managed_block() -> None:
    task = _find_task("ansible.builtin.lineinfile")
    variables: dict[str, object] = {"agent_workspace_bash_home": "/Users/agent"}
    for key, value in task["vars"].items():
        variables[key] = _templar(**variables).template(trust_as_template(value))
    regexp = _templar(**variables).template(
        trust_as_template(task["ansible.builtin.lineinfile"]["regexp"])
    )
    pattern = re.compile(regexp)

    for hand_line in (
        'export PATH="$HOME/.local/bin:$PATH"',
        'export PATH="$HOME/.local/bin:${PATH}"',
        'export PATH="$HOME/.local/bin${PATH:+:$PATH}"',
        "export PATH=$HOME/.local/bin:$PATH",
        "export PATH=~/.local/bin:$PATH",
        'export PATH="/Users/agent/.local/bin:$PATH"',
        'PATH="$HOME/.local/bin:$PATH"',
    ):
        assert pattern.search(hand_line), f"expected match for {hand_line!r}"

    for preserved in (
        'export PATH="$HOME/.local/bin:/opt/homebrew/bin:$PATH"',
        "export SSL_CERT_FILE='/Users/agent/.config/tbhb/ca-bundle.pem'",
        "# BEGIN ANSIBLE MANAGED ca_client_trust",
    ):
        assert not pattern.search(preserved), f"unexpected match for {preserved!r}"

    for name in (".zshenv", ".zprofile"):
        for line in str(_find_blockinfile(name)["block"]).splitlines():
            assert not pattern.search(line)


def test_zshenv_and_zprofile_both_carry_the_managed_local_bin_guard() -> None:
    zshenv = _find_blockinfile(".zshenv")
    zprofile = _find_blockinfile(".zprofile")
    for task in (zshenv, zprofile):
        assert task["marker"] == "# {mark} ANSIBLE MANAGED agent_workspace"
        assert 'export PATH="$HOME/.local/bin${PATH:+:$PATH}"' in task["block"]
        assert '"$HOME/.local/bin"|"$HOME/.local/bin:"*) ;;' in task["block"]
    assert zshenv["mode"] == "{{ agent_workspace_zshenv.stat.mode | default('0600') }}"
    assert zprofile["block"] == zshenv["block"]


def test_zshenv_managed_block_follows_unmanaged_line_removal() -> None:
    tasks = MACOS_BASH[0]["block"]
    removal = next(i for i, t in enumerate(tasks) if "ansible.builtin.lineinfile" in t)
    managed = next(
        i
        for i, t in enumerate(tasks)
        if "ansible.builtin.blockinfile" in t
        and Path(t["ansible.builtin.blockinfile"]["path"]).name == ".zshenv"
    )
    assert removal < managed
