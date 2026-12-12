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
from urllib.parse import parse_qs, urlparse

import jinja2
import yaml

ROOT = next(path for path in Path(__file__).parents if (path / "ansible").is_dir())
ROLE = ROOT / "ansible/roles/host_pull"
ROLES = ROOT / "ansible/roles"
PLAYBOOK = ROOT / "ansible/playbooks/pull-linux.yml"
LINUX_BOOTSTRAP = ROOT / "ansible/playbooks/host-pull-linux.yml"
MACOS_PLAYBOOK = ROOT / "ansible/playbooks/pull-macos.yml"
MACOS_BOOTSTRAP = ROOT / "ansible/playbooks/host-pull-macos.yml"
CHANGE_PROOF = ROOT / "ansible/playbooks/change-proof.yml"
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
    (play,) = yaml.safe_load(MACOS_PLAYBOOK.read_text(encoding="utf-8"))
    expected = "agent_account agent_reconverge codex_cli cue_cli claude_code agy_cli agent_harness"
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


def test_wrapper_reports_completed_changes_only_for_a_successful_apply(
    tmp_path: Path,
) -> None:
    output = (
        """echo '    "msg": "host-pull change complete sample-change"'\n"""
        """echo '    "msg": "host-pull change complete second-change"'\n"""
        'echo "canary-a : ok=3 changed=1 unreachable=0 failed=0"'
    )
    for key, check, status, expected in (
        ("apply", False, 0, ["sample-change", "second-change"]),
        ("preview", True, 0, []),
        ("failure", False, 2, []),
    ):
        run_dir = tmp_path / key
        run_dir.mkdir()
        _, _, lines = run_wrapper(run_dir, f"{output}\nexit {status}", check=check)
        assert lines[0]["changes"] == expected


def test_change_retries_until_complete_and_runs_once_per_target(tmp_path: Path) -> None:
    role = tmp_path / "roles/host_changes"
    shutil.copytree(ROLES / "host_changes", role)
    (role / "vars/main.yml").write_text(
        "host_changes_queue:\n  - id: sample-change\n    targets: [canary]\n",
        encoding="utf-8",
    )
    tasks = role / "tasks/changes"
    tasks.mkdir()
    (tasks / "sample-change.yml").write_text(
        """- name: Apply the test change
  ansible.builtin.copy:
    content: applied
    dest: "{{ test_change_result }}"
    mode: '0600'
- name: Verify the test change
  ansible.builtin.assert:
    that: test_change_ready
""",
        encoding="utf-8",
    )
    playbook = tmp_path / "pull.yml"
    playbook.write_text(
        "- hosts: all\n  gather_facts: false\n  roles: [host_changes]\n",
        encoding="utf-8",
    )
    result = tmp_path / "result"
    state = tmp_path / "state"
    marker = state / "sample-change"

    def pull(target: str, *, ready: bool = True, preview: bool = False) -> str:
        extra_vars = {
            "ansible_python_interpreter": sys.executable,
            "host_changes_targets": [target],
            "host_changes_state_dir": str(state),
            "test_change_result": str(result),
            "test_change_ready": ready,
        }
        run = subprocess.run(
            [
                sys.executable,
                "-m",
                "ansible.cli.playbook",
                "-i",
                "test-host,",
                "-c",
                "local",
                "-e",
                json.dumps(extra_vars),
                *(["--check"] if preview else []),
                str(playbook),
            ],
            cwd=tmp_path,
            env=os.environ
            | {
                "ANSIBLE_CONFIG": str(ROOT / "ansible/ansible.cfg"),
                "ANSIBLE_LOCAL_TEMP": str(tmp_path / "local-tmp"),
                "ANSIBLE_REMOTE_TEMP": str(tmp_path / "remote-tmp"),
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert (run.returncode == 0) is ready, run.stdout + run.stderr
        return run.stdout

    proof = '    "msg": "host-pull change complete sample-change"'
    assert proof not in pull("stable")
    assert proof not in pull("canary", preview=True)
    assert not result.exists()
    assert proof not in pull("canary", ready=False)
    assert result.read_text(encoding="utf-8") == "applied"
    assert not marker.exists()
    assert proof in pull("canary")
    assert marker.is_file()
    result.unlink()
    assert proof in pull("canary")
    assert not result.exists()


def test_change_proof_queries_loki_for_every_target(tmp_path: Path) -> None:
    inventory = tmp_path / "inventory"
    inventory.write_text("[o11y]\nproof-host\n", encoding="utf-8")
    docker = tmp_path / "docker"
    docker.write_text(
        "#!/bin/sh\n"
        "for arg do url=$arg; done\n"
        'printf "%s\\n" "$url" >>"$PROOF_QUERIES"\n'
        'case "$url" in\n'
        '  *other-host*) printf "%s\\n" "$OTHER_HOST_RESULT";;\n'
        '  *) printf "%s\\n" "$TARGET_HOST_RESULT";;\n'
        "esac\n",
        encoding="utf-8",
    )
    docker.chmod(0o755)
    queries = tmp_path / "queries"
    start = "2026-12-12T00:00:00Z"
    response = json.dumps(
        {"data": {"result": [{"values": [["42", '{"commit":"sample-commit"}']]}]}}
    )
    extra_vars = {
        "ansible_become": False,
        "ansible_python_interpreter": sys.executable,
        "change_proof_hosts": ["target-host", "other-host"],
        "change_proof_id": "sample-change",
        "change_proof_since": start,
        "o11y_root": str(tmp_path),
    }
    (tmp_path / "current").mkdir()
    cmd = [
        sys.executable,
        "-m",
        "ansible.cli.playbook",
        "-i",
        str(inventory),
        "-c",
        "local",
        "-e",
        json.dumps(extra_vars),
        "--check",
        str(CHANGE_PROOF),
    ]
    env = os.environ | {
        "ANSIBLE_CONFIG": str(ROOT / "ansible/ansible.cfg"),
        "ANSIBLE_LOCAL_TEMP": str(tmp_path / "local-tmp"),
        "ANSIBLE_REMOTE_TEMP": str(tmp_path / "remote-tmp"),
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
        "PROOF_QUERIES": str(queries),
        "TARGET_HOST_RESULT": response,
    }
    for other_response, expected_status in (
        (response, 0),
        ('{"data":{"result":[]}}', 2),
    ):
        run = subprocess.run(
            cmd,
            env=env | {"OTHER_HOST_RESULT": other_response},
            capture_output=True,
            text=True,
            check=False,
        )
        assert run.returncode == expected_status, run.stdout + run.stderr
        assert "PROOF change PASS sample-change target-host" in run.stdout
    assert "PROOF change FAIL sample-change other-host" in run.stdout
    urls = queries.read_text(encoding="utf-8").splitlines()
    assert len(urls) == 4
    for host, url in zip(("target-host", "other-host") * 2, urls, strict=True):
        assert url.startswith("http://loki:3100/loki/api/v1/query_range?")
        params = parse_qs(urlparse(url).query)
        assert params["start"] == [start]
        (query,) = params["query"]
        assert f'| host="{host}"' in query
        assert '| pull_ok="true" | pull_check="false"' in query
        assert '| change_ids=~`.*"sample-change".*`' in query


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
    for entry in (PLAYBOOK, MACOS_PLAYBOOK):
        assert refusals(entry) == []
        (play,) = yaml.safe_load(entry.read_text(encoding="utf-8"))
        (apply_changes,) = play["post_tasks"]
        assert apply_changes["ansible.builtin.import_role"] == {"name": "host_changes"}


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
        "claude_code",
        "agy_cli",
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
