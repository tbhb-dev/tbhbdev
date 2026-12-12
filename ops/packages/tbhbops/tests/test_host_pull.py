"""Check the Linux pull role: its unit, wrapper, run log, own-vars rule, and entry playbook."""

# cspell:ignore flock execstart ansible-pull

import configparser
import json
import os
import subprocess
from pathlib import Path

import jinja2
import yaml

ROOT = next(path for path in Path(__file__).parents if (path / "ansible").is_dir())
ROLE = ROOT / "ansible/roles/host_pull"
ROLES = ROOT / "ansible/roles"
PLAYBOOK = ROOT / "ansible/playbooks/pull-linux.yml"
WRAPPER = ROLE / "files/host-pull.sh"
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
    template = (ROLE / "templates" / name).read_text(encoding="utf-8")
    return environment.from_string(template).render(
        DEFAULTS | {"inventory_hostname": "canary-a"} | variables
    )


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
        for role in role_names(play):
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
        "/usr/bin/flock /run/lock/host-pull.lock /usr/local/sbin/host-pull"
    )
    timer = configparser.ConfigParser()
    timer.read_string(render("host-pull.timer.j2"))
    assert dict(timer["Timer"]) == {
        "oncalendar": "hourly",
        "randomizeddelaysec": "300",
        "persistent": "true",
    }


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
    _, argv, _ = run_wrapper(tmp_path, "true", check=True)
    assert {"--check", "--diff"} <= set(argv)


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
