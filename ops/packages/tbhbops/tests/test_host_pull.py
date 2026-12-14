"""Check the host pull units, wrapper, run log, own-vars rule, and entry playbooks."""

# cspell:ignore flock lockf execstart ansible-pull

import configparser
import json
import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

import jinja2
import yaml

ROOT = next(path for path in Path(__file__).parents if (path / "ansible").is_dir())
ROLE = ROOT / "ansible/roles/host_pull"
ROLES = ROOT / "ansible/roles"
PLAYBOOK = ROOT / "ansible/playbooks/pull-linux.yml"
LINUX_BOOTSTRAP = ROOT / "ansible/playbooks/host-pull-linux.yml"
MACOS_PLAYBOOK = ROOT / "ansible/playbooks/pull-macos.yml"
MACOS_BOOTSTRAP = ROOT / "ansible/playbooks/host-pull-macos.yml"
PROOF = ROOT / "ansible/playbooks/host-pull-proof.yml"
WRAPPER = ROLE / "files/host-pull.sh"
GATE_SCRIPT = ROOT / "ansible/scripts/canary-gate.sh"
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text(encoding="utf-8"))

REBOOT_MODULES = {
    "reboot",
    "ansible.builtin.reboot",
    "ansible.windows.win_reboot",
    "ansible.builtin.shutdown",
    "community.general.shutdown",
}
CROSS_HOST_KEYS = {"delegate_to", "run_once", "serial"}


def render(name: str, **variables: object) -> str:
    environment = jinja2.Environment(
        undefined=jinja2.StrictUndefined, keep_trailing_newline=True
    )
    environment.filters["dirname"] = os.path.dirname
    template = (ROLE / "templates" / name).read_text(encoding="utf-8")
    role_vars = yaml.safe_load((ROLE / "vars/main.yml").read_text(encoding="utf-8"))
    inputs = {
        "ansible_facts": {"system": "Linux", "hostname": "canary-a"},
        "group_names": [],
    }
    values = DEFAULTS | role_vars | inputs | variables
    for key, value in values.items():
        if isinstance(value, str):
            values[key] = environment.from_string(value).render(values)
    return environment.from_string(template).render(values)


def tasks_of(node: object) -> list[dict]:
    """Every task mapping in a list of tasks, including those nested in blocks."""
    found = []
    for item in node if isinstance(node, list) else []:
        found.append(item)
        for key in ("block", "rescue", "always"):
            found.extend(tasks_of(item.get(key)))
    return found


def role_names(play: dict) -> list[str]:
    return [r if isinstance(r, str) else r["role"] for r in play.get("roles", [])]


def refusals(playbook: Path) -> list[str]:
    """Reboot modules and cross-host constructs in an entry playbook and its roles."""
    problems = []
    for play in yaml.safe_load(playbook.read_text(encoding="utf-8")):
        texts = [(playbook.name, yaml.safe_dump(play))]
        if play.get("hosts") != "all":
            problems.append(
                f"{playbook.name}: hosts must be all, not {play.get('hosts')}"
            )
        problems += [
            f"{playbook.name}: play key {key}" for key in CROSS_HOST_KEYS & play.keys()
        ]
        post_roles = [
            task["ansible.builtin.import_role"]["name"]
            for task in tasks_of(play.get("post_tasks"))
            if "ansible.builtin.import_role" in task
        ]
        for role in role_names(play) + post_roles:
            texts += [
                (str(path.relative_to(ROLES)), path.read_text(encoding="utf-8"))
                for path in sorted((ROLES / role).rglob("*.yml"))
                if path.parts[-3] != "molecule" and "meta" not in path.parts[-2:]
            ]
        for label, text in texts:
            if "hostvars" in text or "groups[" in text:
                problems.append(f"{label}: reads another host's vars")
            for task in tasks_of(yaml.safe_load(text)):
                problems += [
                    f"{label}: module {module}"
                    for module in REBOOT_MODULES & task.keys()
                ]
                problems += [
                    f"{label}: task key {key}" for key in CROSS_HOST_KEYS & task.keys()
                ]
    return problems


def run_wrapper(
    tmp_path: Path, ansible_pull: str, check: bool = False
) -> tuple[subprocess.CompletedProcess[str], list[str], list[dict]]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    fake = bin_dir / "ansible-pull"
    fake.write_text(
        f'#!/bin/sh\nprintf "%s\\n" "$@" >"{tmp_path}/argv"\nprintf "%s" "$ANSIBLE_CONFIG" >"{tmp_path}/config"\n{ansible_pull}\n',
        encoding="utf-8",
    )
    fake.chmod(0o755)
    log = tmp_path / "host-pull.jsonl"
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "HOST_PULL_NAME": "canary-a",
        "HOST_PULL_REPO": "https://example.test/repo.git",
        "HOST_PULL_REF": "candidate",
        "HOST_PULL_PLAYBOOK": "ops/ansible/playbooks/pull-linux.yml",
        "HOST_PULL_VARS": str(tmp_path / "canary-a.yml"),
        "HOST_PULL_CHECK": "1" if check else "0",
        "HOST_PULL_CHECKOUT": str(tmp_path / "checkout"),
        "HOST_PULL_LOG": str(log),
    }
    result = subprocess.run(
        ["sh", str(WRAPPER)], env=env, capture_output=True, text=True, check=False
    )
    argv = (tmp_path / "argv").read_text(encoding="utf-8").split("\n")[:-1]
    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    return result, argv, lines


def test_timer_runs_the_wrapper_under_flock() -> None:
    service = configparser.ConfigParser(interpolation=None, strict=False)
    service.read_string(render("host-pull.service.j2"))
    assert service["Service"]["execstart"] == (
        "/usr/bin/flock /var/lib/host-pull/run.lock /usr/local/sbin/host-pull"
    )
    timer = configparser.ConfigParser()
    timer.read_string(render("host-pull.timer.j2"))
    assert dict(timer["Timer"]) == {
        "oncalendar": "hourly",
        "randomizeddelaysec": "300",
        "persistent": "true",
    }


def test_linux_timer_defaults_to_stable_and_canary_can_pull_candidate() -> None:
    assert "Environment=HOST_PULL_REF=stable\n" in render("host-pull.service.j2")
    assert "Environment=HOST_PULL_REF=candidate\n" in render(
        "host-pull.service.j2", host_pull_ref="candidate"
    )


def test_storage_timer_uses_managed_python_even_for_git_checkout() -> None:
    python = "/home/ops/.local/bin/python3.14"
    unit = render(
        "host-pull.service.j2", group_names=["nas"], ansible_python_interpreter=python
    )
    assert 'Environment="PATH=/home/ops/.local/bin:' in unit
    assert f'Environment="ANSIBLE_PYTHON_INTERPRETER={python}"' in unit


def test_storage_bootstraps_ansible_before_installing_the_schedule() -> None:
    (play,) = yaml.safe_load(LINUX_BOOTSTRAP.read_text(encoding="utf-8"))
    assert play["gather_facts"] is False
    storage, setup, schedule = play["tasks"]
    assert storage["ansible.builtin.include_role"] == {
        "name": "nas_python",
        "tasks_from": "pull.yml",
    }
    assert storage["when"] == "'nas' in group_names"
    assert "ansible.builtin.setup" in setup
    assert schedule["ansible.builtin.include_role"]["name"] == "host_pull"


def test_macos_daemon_runs_the_wrapper_hourly_as_ops() -> None:
    template = "dev.tbhb.host-pull.plist.j2"
    facts = {"system": "Darwin", "hostname": "local-mac"}
    daemon = plistlib.loads(render(template, ansible_facts=facts).encode())
    assert daemon["Label"] == "dev.tbhb.host-pull"
    assert daemon["StartInterval"] == 3600
    assert daemon["UserName"] == "ops"
    assert daemon["ProgramArguments"][0] == "/usr/bin/lockf"
    assert daemon["ProgramArguments"][-1] == "/Library/tbhb-host-pull/host-pull"
    env = daemon["EnvironmentVariables"]
    assert env["HOST_PULL_REF"] == "macos/stable"
    assert env["HOST_PULL_NAME"] == "local-mac"
    assert env["HOST_PULL_PLAYBOOK"] == "ops/ansible/playbooks/pull-macos.yml"
    candidate = plistlib.loads(
        render(template, ansible_facts=facts, host_pull_ref="macos/candidate").encode()
    )
    assert candidate["EnvironmentVariables"]["HOST_PULL_REF"] == "macos/candidate"


def test_macos_plays_guard_the_invoker_before_gathering_facts() -> None:
    condition = "lookup('ansible.builtin.pipe', '/usr/bin/id -un') == 'ops'"
    for playbook in (MACOS_BOOTSTRAP, MACOS_PLAYBOOK):
        (play,) = yaml.safe_load(playbook.read_text(encoding="utf-8"))
        assert play["gather_facts"] is False
        guard, setup = play["pre_tasks"]
        assert condition in guard["ansible.builtin.assert"]["that"]
        assert "ansible.builtin.setup" in setup


def test_macos_entry_playbook_limits_convergence_to_agent_and_harness() -> None:
    assert refusals(MACOS_PLAYBOOK) == []
    (play,) = yaml.safe_load(MACOS_PLAYBOOK.read_text(encoding="utf-8"))
    expected = "agent_account agent_reconverge codex_cli cue_cli gitleaks_cli claude_code agy_cli codex_acp claude_agent_acp agent_harness"
    assert role_names(play) == expected.split()


def test_wrapper_pulls_locally_with_full_clone_and_verified_commit(
    tmp_path: Path,
) -> None:
    result, argv, lines = run_wrapper(
        tmp_path, 'echo "canary-a : ok=3 changed=0 unreachable=0 failed=0 skipped=1"'
    )
    assert result.returncode == 0
    assert argv[argv.index("-c") + 1] == "local"
    assert {"--full", "--verify-commit"} <= set(argv)
    assert argv[argv.index("-C") + 1] == "candidate"
    assert "--check" not in argv
    assert argv[-1] == "ops/ansible/playbooks/pull-linux.yml"
    assert (tmp_path / "config").read_text(encoding="utf-8") == str(
        tmp_path / "checkout/ops/ansible/ansible.cfg"
    )
    assert lines[0]["ok"] is True
    assert lines[0]["check"] is False
    assert lines[0]["reason"] == ""
    assert lines[0]["changed"] == 0
    assert lines[0]["drift"] is False
    assert {
        "run",
        "commit",
        "ref",
        "ok",
        "changed",
        "failed",
        "unreachable",
        "reason",
        "duration",
        "drift",
    } <= lines[0].keys()


def test_drift_is_true_only_when_changed_gt_zero_on_same_commit(
    tmp_path: Path,
) -> None:
    log = tmp_path / "host-pull.jsonl"
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    subprocess.run(["git", "-C", str(checkout), "init", "-q"], check=True)
    subprocess.run(
        ["git", "-C", str(checkout), "config", "user.email", "a@example.test"],
        check=True,
    )
    subprocess.run(["git", "-C", str(checkout), "config", "user.name", "a"], check=True)
    (checkout / "f").write_text("1", encoding="utf-8")
    subprocess.run(["git", "-C", str(checkout), "add", "f"], check=True)
    subprocess.run(["git", "-C", str(checkout), "commit", "-q", "-m", "c1"], check=True)

    _, _, lines = run_wrapper(
        tmp_path,
        'echo "canary-a : ok=1 changed=2 unreachable=0 failed=0"',
    )
    assert lines[-1]["drift"] is False

    (checkout / "f").write_text("2", encoding="utf-8")
    subprocess.run(["git", "-C", str(checkout), "add", "f"], check=True)
    subprocess.run(["git", "-C", str(checkout), "commit", "-q", "-m", "c2"], check=True)
    bin_dir = tmp_path / "bin"
    fake = bin_dir / "ansible-pull"
    fake.write_text(
        '#!/bin/sh\necho "canary-a : ok=1 changed=2 unreachable=0 failed=0"\n',
        encoding="utf-8",
    )
    env = {
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "HOST_PULL_NAME": "canary-a",
        "HOST_PULL_REPO": "https://example.test/repo.git",
        "HOST_PULL_REF": "candidate",
        "HOST_PULL_PLAYBOOK": "ops/ansible/playbooks/pull-linux.yml",
        "HOST_PULL_VARS": str(tmp_path / "canary-a.yml"),
        "HOST_PULL_CHECK": "0",
        "HOST_PULL_CHECKOUT": str(checkout),
        "HOST_PULL_LOG": str(log),
    }
    subprocess.run(["sh", str(WRAPPER)], env=env, check=True)
    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert lines[-1]["drift"] is False

    fake.write_text(
        '#!/bin/sh\necho "canary-a : ok=1 changed=0 unreachable=0 failed=0"\n',
        encoding="utf-8",
    )
    subprocess.run(["sh", str(WRAPPER)], env=env, check=True)
    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert lines[-1]["drift"] is False

    fake.write_text(
        '#!/bin/sh\necho "canary-a : ok=1 changed=1 unreachable=0 failed=0"\n',
        encoding="utf-8",
    )
    subprocess.run(["sh", str(WRAPPER)], env=env, check=True)
    lines = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert lines[-1]["drift"] is True


def test_first_runs_use_check_mode(tmp_path: Path) -> None:
    _, argv, lines = run_wrapper(tmp_path, "true", check=True)
    assert {"--check", "--diff"} <= set(argv)
    assert lines[0]["check"] is True


def test_unsigned_commit_aborts_and_logs_verify(tmp_path: Path) -> None:
    result, _, lines = run_wrapper(
        tmp_path, 'echo "Failed to verify GPG signature of commit/tag" >&2; exit 1'
    )
    assert result.returncode == 1
    assert len(lines) == 1
    assert (lines[0]["ok"], lines[0]["reason"]) == (False, "verify")


def test_failed_play_logs_play_counts(tmp_path: Path) -> None:
    _, _, lines = run_wrapper(
        tmp_path,
        'echo "canary-a : ok=2 changed=1 unreachable=0 failed=1 skipped=0"; exit 2',
    )
    assert (lines[0]["reason"], lines[0]["changed"], lines[0]["failed"]) == (
        "play",
        1,
        1,
    )


def test_wrapper_reports_completed_change_ids(tmp_path: Path) -> None:
    _, _, lines = run_wrapper(
        tmp_path,
        """cat <<'EOF'
ok: [canary-a] => {
    "msg": "host-pull applied first-change"
}
ok: [canary-a] => {
    "msg": "host-pull applied second-change"
}
canary-a : ok=2 changed=1 unreachable=0 failed=0
EOF""",
    )
    assert lines[0]["changes"] == ["first-change", "second-change"]


def play_locally(
    playbook: Path, host: str, variables: dict, *flags: str, env: dict | None = None
) -> subprocess.CompletedProcess[str]:
    variables = {
        "ansible_remote_tmp": str(playbook.parent / "ansible-tmp"),
        "ansible_python_interpreter": sys.executable,
    } | variables
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "ansible.cli.playbook",
            "-i",
            f"{host},",
            str(playbook),
            "-e",
            json.dumps(variables),
            *flags,
        ],
        cwd=playbook.parent,
        env=os.environ | {"ANSIBLE_NOCOLOR": "1"} | (env or {}),
        text=True,
        capture_output=True,
        check=False,
        timeout=60,
    )


def test_only_eligible_apply_runs_complete_and_report_a_change(tmp_path: Path) -> None:
    role = tmp_path / "roles/host_pull_changes"
    shutil.copytree(ROLES / "host_pull_changes", role)
    state = tmp_path / "applied"
    role_vars = role / "vars/main.yml"
    role_vars.write_text(
        yaml.safe_dump(
            yaml.safe_load(role_vars.read_text())
            | {
                "host_pull_changes_state": str(state),
                "host_pull_changes_plan": [{"id": "canary-test", "group": "canary"}],
            }
        )
    )
    tasks = role / "tasks/changes/canary-test.yml"
    tasks.parent.mkdir()
    destination = tmp_path / "changed"
    tasks.write_text(
        yaml.safe_dump(
            [
                {
                    "name": "Check the fixture is ready",
                    "ansible.builtin.assert": {"that": "fixture_ready | bool"},
                },
                {
                    "name": "Write the Change result",
                    "ansible.builtin.copy": {
                        "content": "applied",
                        "dest": str(destination),
                        "mode": "0600",
                    },
                },
            ]
        )
    )
    playbook = tmp_path / "pull.yml"
    playbook.write_text(
        "- hosts: all\n  connection: local\n  gather_facts: false\n"
        "  roles: [host_pull_changes]\n"
    )

    def pull(
        *flags: str, group: str = "canary", ready: bool = True
    ) -> subprocess.CompletedProcess[str]:
        return play_locally(
            playbook,
            "canary-a",
            {"host_pull_changes_groups": [group], "fixture_ready": ready},
            *flags,
        )

    receipt = "host-pull applied canary-test"
    for skipped in (pull(group="other"), pull("--check")):
        assert skipped.returncode == 0, skipped.stdout + skipped.stderr
        assert receipt not in skipped.stdout
    failed = pull(ready=False)
    assert failed.returncode != 0
    assert receipt not in failed.stdout
    assert not (state / "canary-test").exists()
    assert not destination.exists()

    applied = pull()
    assert applied.returncode == 0, applied.stdout + applied.stderr
    assert receipt in applied.stdout
    assert destination.read_text() == "applied"
    assert (state / "canary-test").is_file()
    output = tmp_path / "apply.stdout"
    output.write_text(applied.stdout)
    _, _, lines = run_wrapper(tmp_path, 'cat "' + str(output) + '"')
    assert lines[0]["changes"] == ["canary-test"]

    destination.unlink()
    repeated = pull(ready=False)
    assert repeated.returncode == 0, repeated.stdout + repeated.stderr
    assert receipt in repeated.stdout
    assert "changed=0" in repeated.stdout
    assert not destination.exists()


def test_change_proof_requires_a_loki_receipt_for_each_target(tmp_path: Path) -> None:
    playbook = tmp_path / PROOF.name
    shutil.copyfile(PROOF, playbook)
    (tmp_path / "current").mkdir()
    docker = tmp_path / "docker"
    docker.write_text('#!/bin/sh\nexec "$PROOF_PYTHON" "$PROOF_DOCKER" "$@"\n')
    docker.chmod(0o755)
    fixture = tmp_path / "docker_fixture.py"
    fixture.write_text(
        "import json, sys\n"
        "from urllib.parse import parse_qs, urlparse\n"
        "url = urlparse(sys.argv[-1])\n"
        "assert url.path == '/loki/api/v1/query_range'\n"
        "query, = parse_qs(url.query)['query']\n"
        "assert 'service_name=\"host-pull\"' in query\n"
        "assert 'pull_ok=\"true\"' in query and 'pull_check=\"false\"' in query\n"
        "assert '\"canary-test\"' in query\n"
        "assert 'host=\"canary-a\"' in query or 'host=\"other\"' in query\n"
        "result = [{'values': [['123', 'fixture receipt']]}] if 'host=\"canary-a\"' in query else []\n"
        "print(json.dumps({'status': 'success', 'data': {'result': result}}))\n"
    )
    variables = {
        "ansible_connection": "local",
        "ansible_become": False,
        "o11y_root": str(tmp_path),
        "host_pull_proof_change": "canary-test",
    }
    env = {
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "PROOF_PYTHON": sys.executable,
        "PROOF_DOCKER": str(fixture),
    }
    proved = play_locally(
        playbook,
        "o11y",
        variables | {"host_pull_proof_hosts": ["canary-a"]},
        "--check",
        env=env,
    )
    assert proved.returncode == 0, proved.stdout + proved.stderr
    assert "PROOF host-pull PASS canary-test on canary-a" in proved.stdout

    missing = play_locally(
        playbook,
        "o11y",
        variables | {"host_pull_proof_hosts": ["canary-a", "other"]},
        env=env,
    )
    assert missing.returncode != 0
    assert "PROOF host-pull FAIL canary-test on other" in missing.stdout


def test_host_reads_only_its_own_vars_file(tmp_path: Path) -> None:
    _, argv, _ = run_wrapper(tmp_path, "true")
    extra_vars = [argv[i + 1] for i, arg in enumerate(argv) if arg == "-e"]
    assert extra_vars == [f"@{tmp_path / 'canary-a.yml'}"]
    assert argv[argv.index("-i") + 1] == "canary-a,"
    text = "\n".join(
        [render("host-pull.service.j2"), WRAPPER.read_text(encoding="utf-8")]
    )
    assert "group_vars" not in text
    assert "host_vars" not in text


def test_other_hosts_values_stay_out_of_the_run(tmp_path: Path) -> None:
    (tmp_path / "canary-a.yml").write_text("token: own-value\n", encoding="utf-8")
    (tmp_path / "other-host.yml").write_text("token: other-value\n", encoding="utf-8")
    result, argv, lines = run_wrapper(
        tmp_path,
        f'cat "{tmp_path}/canary-a.yml"; echo "x : ok=1 changed=0 unreachable=0 failed=0"',
    )
    seen = result.stdout + result.stderr + " ".join(argv) + json.dumps(lines)
    assert "own-value" in seen
    assert "other-value" not in seen
    assert "other-host" not in seen


def test_entry_playbook_has_no_reboots_or_cross_host_plays() -> None:
    assert refusals(PLAYBOOK) == []


def test_linux_and_macos_entry_playbooks_apply_changes_after_converging() -> None:
    for playbook in (PLAYBOOK, MACOS_PLAYBOOK):
        (play,) = yaml.safe_load(playbook.read_text(encoding="utf-8"))
        (task,) = play["post_tasks"]
        assert task["ansible.builtin.import_role"]["name"] == "host_pull_changes"


def test_linux_entry_uses_local_python_and_limits_roles_to_ubuntu() -> None:
    (play,) = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))
    assert play["connection"] == "local"
    assert play["vars"]["ansible_python_interpreter"] == "{{ ansible_playbook_python }}"
    assert play["gather_facts"] is False
    (setup,) = play["pre_tasks"]
    assert "ansible.builtin.setup" in setup
    assert setup["become"] is False
    assert role_names(play) == [
        "agent_account",
        "agent_reconverge",
        "codex_cli",
        "cue_cli",
        "gitleaks_cli",
        "claude_code",
        "agy_cli",
        "codex_acp",
        "claude_agent_acp",
        "agent_harness",
    ]
    assert {role["when"] for role in play["roles"]} == {
        "ansible_facts.distribution == 'Ubuntu'"
    }


def test_refusals_catch_reboots_and_cross_host_plays(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yml"
    bad.write_text(
        yaml.safe_dump([{"hosts": "web", "serial": 1, "roles": ["host_pull"]}]),
        encoding="utf-8",
    )
    assert refusals(bad) == [
        "bad.yml: hosts must be all, not web",
        "bad.yml: play key serial",
    ]
    for bad_task in (
        {"ansible.builtin.reboot": {}},
        {"delegate_to": "db", "ansible.builtin.ping": {}},
    ):
        found = [
            task
            for task in tasks_of([{"block": [bad_task]}])
            if REBOOT_MODULES & task.keys() or CROSS_HOST_KEYS & task.keys()
        ]
        assert found == [bad_task]


def _run(
    cmd: list[str],
    env: dict[str, str],
    check: bool = True,
    input_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd, env=env, input=input_text, capture_output=True, text=True, check=check
    )


def _git(repo: Path, *args: str, env: dict[str, str]) -> str:
    return _run(["git", "-C", str(repo), *args], env).stdout.strip()


def _commit_main(work: Path, text: str, msg: str, env: dict[str, str]) -> str:
    (work / "file.txt").write_text(text, encoding="utf-8")
    _git(work, "add", "file.txt", env=env)
    _git(work, "commit", "--no-gpg-sign", "-m", msg, env=env)
    _git(work, "push", "-u", "origin", "main", env=env)
    return _git(work, "rev-parse", "HEAD", env=env)


def _init_signing_repo(tmp_path: Path) -> tuple[Path, Path, dict[str, str]]:
    gnupg = tmp_path / "gnupg"
    gnupg.mkdir(mode=0o700)
    env = os.environ | {"GNUPGHOME": str(gnupg)}
    key_cmd = ["gpg", "--batch", "--passphrase", "", "--quick-generate-key"]
    _run(
        [
            *key_cmd,
            "tbhbdev-test <test@example.invalid>",
            "default",
            "default",
            "never",
        ],
        env,
    )
    fpr = _run(["gpg", "--list-secret-keys", "--with-colons"], env).stdout
    key_id = next(
        line.split(":")[9] for line in fpr.splitlines() if line.startswith("fpr:")
    )
    remote, work = tmp_path / "origin.git", tmp_path / "work"
    _run(["git", "init", "--bare", "-b", "main", str(remote)], env)
    _run(["git", "clone", str(remote), str(work)], env)
    for key, val in [
        ("user.name", "github-actions[bot]"),
        ("user.email", "41898282+github-actions[bot]@users.noreply.github.com"),
        ("user.signingkey", key_id),
        ("gpg.format", "openpgp"),
    ]:
        _git(work, "config", key, val, env=env)
    _commit_main(work, "v1\n", "init", env)
    return remote, work, env


def _gate(
    work: Path, env: dict[str, str], *args: str, input_text: str | None = None
) -> None:
    _run(
        [
            str(GATE_SCRIPT),
            *args[0:1],
            "--repo",
            str(work),
            "--class",
            "linux",
            *args[1:],
        ],
        env,
        input_text=input_text,
    )


def _entry(
    run: int,
    commit: str,
    *,
    ok: bool = True,
    changed: int = 0,
    failed: int = 0,
    check: bool | None = False,
) -> str:
    payload: dict[str, object] = {
        "run": run,
        "commit": commit,
        "ok": ok,
        "changed": changed,
        "failed": failed,
        "unreachable": 0,
    }
    if check is not None:
        payload["check"] = check
    return json.dumps(payload)


def test_canary_gate_advances_candidate_forward_only_and_signed(tmp_path: Path) -> None:
    remote, work, env = _init_signing_repo(tmp_path)
    m1 = _git(work, "rev-parse", "HEAD", env=env)
    _gate(work, env, "candidate", "--source", m1)
    c1 = _git(remote, "rev-parse", "refs/heads/candidate", env=env)
    _git(work, "fetch", "origin", "refs/heads/candidate", env=env)
    _git(work, "verify-commit", c1, env=env)
    assert _git(work, "show", f"{c1}:file.txt", env=env) == "v1"

    m2 = _commit_main(work, "v2\n", "v2", env)
    _gate(work, env, "candidate", "--source", m2)
    c2 = _git(remote, "rev-parse", "refs/heads/candidate", env=env)
    assert c2 != c1
    _git(work, "fetch", "origin", "refs/heads/candidate", env=env)
    _git(work, "verify-commit", c2, env=env)
    _git(work, "merge-base", "--is-ancestor", c1, c2, env=env)
    assert _git(work, "show", f"{c2}:file.txt", env=env) == "v2"

    _gate(work, env, "candidate", "--source", m2)
    assert _git(remote, "rev-parse", "refs/heads/candidate", env=env) == c2


def test_canary_gate_promotes_stable_only_after_two_passing_runs(
    tmp_path: Path,
) -> None:
    remote, work, env = _init_signing_repo(tmp_path)
    m1 = _git(work, "rev-parse", "HEAD", env=env)
    _gate(work, env, "candidate", "--source", m1)
    c1 = _git(remote, "rev-parse", "refs/heads/candidate", env=env)
    log = tmp_path / "host-pull.jsonl"

    def promote(*lines: str, via_stdin: bool = False) -> str | None:
        payload = "\n".join(lines) + "\n"
        if via_stdin:
            _gate(work, env, "stable", "--log", "-", input_text=payload)
        else:
            log.write_text(payload, encoding="utf-8")
            _gate(work, env, "stable", "--log", str(log))
        res = _run(
            [
                "git",
                "-C",
                str(remote),
                "rev-parse",
                "--verify",
                "refs/heads/stable",
            ],
            env,
            check=False,
        )
        return res.stdout.strip() if res.returncode == 0 else None

    assert promote(_entry(1, c1)) is None
    assert promote(_entry(1, c1, check=True), _entry(2, c1, check=True)) is None
    assert promote(_entry(1, c1, changed=2), _entry(2, c1, check=True)) is None
    assert promote(_entry(1, c1, check=None), _entry(2, c1, check=None)) is None
    assert promote(_entry(1, c1, changed=2), _entry(2, c1, changed=1)) is None
    assert promote(_entry(1, c1, changed=2), _entry(2, c1, ok=False, failed=1)) is None
    assert (
        promote(
            _entry(1, c1, changed=2), _entry(2, c1, ok=False, failed=1), _entry(3, c1)
        )
        is None
    )
    assert promote(_entry(1, c1, changed=2), _entry(2, c1)) == c1

    m2 = _commit_main(work, "v2\n", "v2", env)
    _gate(work, env, "candidate", "--source", m2)
    c2 = _git(remote, "rev-parse", "refs/heads/candidate", env=env)
    assert promote(_entry(3, c2, changed=1), _entry(4, c2, ok=False, failed=1)) == c1
    assert promote(_entry(5, c2, changed=1), _entry(6, c2), via_stdin=True) == c2
