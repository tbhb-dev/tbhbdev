"""Keep the host-health worker role one account, one unit, and no Schedule."""

import ast
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml
from ansible.modules.user import DarwinUser
from jinja2 import Template
from jinja2.nativetypes import NativeEnvironment

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "host_health_worker"
PLAYBOOKS = ANSIBLE / "playbooks"
# Obviously fake values: the real ones belong to the deployment repository.
CONTEXT = {
    "ansible_managed": "Ansible managed",
    "host_health_worker_account": "temporal-health",
    "host_health_worker_binary": "/usr/local/bin/host-health",
    "host_health_worker_state_dir": "/var/lib/temporal-health",
    "host_health_host": "host-a",
    "host_health_worker_address": "fake.example:7233",
    "host_health_worker_tls_ca": "/fake/ca.pem",
    "host_health_worker_health_address": "127.0.0.1:8080",
    "host_health_worker_renew_url": "https://ca.example.invalid/renew",
    "host_health_worker_renew_root": "/fake/root.pem",
    "host_health_worker_uid": 65532,
    "host_health_worker_gid": 65532,
    "host_health_worker_container": True,
    "host_health_worker_image": "registry.example.invalid/busybox@sha256:fake",
    "host_health_worker_disks": ["/volume1", "/volume2"],
    "host_health_worker_extra_hosts": {"temporal.example.invalid": "192.0.2.10"},
}


def _render(name: str, **overrides: object) -> str:
    return Template((ROLE / "templates" / name).read_text(encoding="utf-8")).render(
        **{**CONTEXT, **overrides}
    )


def test_linux_unit_is_sandboxed_and_sets_every_setting_as_a_flag() -> None:
    lines = _render("host-health-worker.service.j2").splitlines()
    assert "User=temporal-health" in lines
    assert "ProtectHome=yes" in lines
    assert "MemoryMax=64M" in lines
    assert "ReadWritePaths=/var/lib/temporal-health" in lines
    (exec_start,) = [line for line in lines if line.startswith("ExecStart=")]
    for flag in (
        "--host host-a",
        "--address fake.example:7233",
        "--tls-ca /fake/ca.pem",
        "--tls-cert /var/lib/temporal-health/client.crt",
        "--tls-key /var/lib/temporal-health/client.key",
        "--renew-url https://ca.example.invalid/renew",
        "--renew-root /fake/root.pem",
    ):
        assert flag in exec_start
    assert "Environment=" not in "\n".join(lines)


def test_macos_property_list_keeps_the_worker_alive() -> None:
    plist = _render("dev.tbhb.host-health-worker.plist.j2")
    assert "<key>UserName</key>\n    <string>temporal-health</string>" in plist
    assert "<key>KeepAlive</key>\n    <true/>" in plist
    assert "<string>--tls-key</string>\n        <string>/var/lib" in plist
    assert "<string>--host</string>\n        <string>host-a</string>" in plist


def test_role_creates_a_hidden_locked_account_and_a_private_state_folder() -> None:
    text = (ROLE / "tasks" / "main.yml").read_text(encoding="utf-8")
    tasks = yaml.safe_load(text)
    user = next(t for t in tasks if "ansible.builtin.user" in t)["ansible.builtin.user"]
    assert user["password_lock"] == "{{ ansible_facts.system == 'Linux' }}"
    assert user["hidden"] == "{{ ansible_facts.system == 'Darwin' or omit }}"
    state = next(t for t in tasks if "state folder" in t["name"])
    assert state["ansible.builtin.file"]["mode"] == "0700"


def test_macos_worker_account_resolves_the_new_groups_name() -> None:
    tasks = _tasks("main.yml")
    group_index, group = next(
        (i, t["ansible.builtin.group"])
        for i, t in enumerate(tasks)
        if "ansible.builtin.group" in t
    )
    user = next(
        t["ansible.builtin.user"]
        for t in tasks[group_index + 1 :]
        if "ansible.builtin.user" in t
    )
    env = NativeEnvironment()
    context = {
        "ansible_facts": {"system": "Darwin"},
        "host_health_worker_account": "temporal-health",
        "host_health_gid": 24402,
    }
    group_name = env.from_string(group["name"]).render(context)
    gid = env.from_string(group["gid"]).render(context)
    directory = {group_name: SimpleNamespace(gr_gid=gid)}
    account = object.__new__(DarwinUser)
    account.group = str(env.from_string(user["group"]).render(context))
    with (
        patch("ansible.modules.user.grp.getgrnam", directory.__getitem__),
        patch.object(account, "module", create=True) as module,
    ):
        module.fail_json.side_effect = AssertionError
        account._make_group_numerical()
    assert account.group == "24402"


def test_only_the_schedule_playbook_applies_the_schedule() -> None:
    for path in ROLE.rglob("*"):
        if path.is_file() and "molecule" not in path.parts:
            assert "schedule" not in path.read_text(encoding="utf-8").lower(), path
    worker = (PLAYBOOKS / "host-health.yml").read_text(encoding="utf-8")
    assert "schedule" not in worker.lower()
    schedule = (PLAYBOOKS / "host-health-schedule.yml").read_text(encoding="utf-8")
    (play,) = yaml.safe_load(schedule)
    (task,) = play["tasks"]
    argv = task["ansible.builtin.command"]["argv"]
    assert "'schedule', 'apply'" in argv
    assert "--tls-ca" in play["vars"]["host_health_tls_args"]
    assert not {"systemd", "launchctl", "restart", "role"} & set(schedule.split())


def _definition(**overrides: object) -> dict:
    return yaml.safe_load(_render("compose.yaml.j2", **overrides))


def test_container_joins_only_its_bridge_network_and_pins_names() -> None:
    definition = _definition()
    worker = definition["services"]["worker"]
    assert worker["networks"] == ["health"]
    assert definition["networks"] == {"health": {"driver": "bridge"}}
    assert worker["extra_hosts"] == {"temporal.example.invalid": "192.0.2.10"}
    assert "network_mode" not in worker


def test_container_runs_the_mounted_binary_with_four_mounts_and_a_list_health_check() -> (
    None
):
    worker = _definition()["services"]["worker"]
    assert worker["entrypoint"] == ["/usr/local/bin/host-health"]
    command = " ".join(worker["command"])
    for flag in (
        "--host host-a",
        "--address fake.example:7233",
        "--tls-ca /fake/ca.pem",
        "--tls-key /var/lib/temporal-health/client.key",
        "--renew-url https://ca.example.invalid/renew",
    ):
        assert flag in command
    mounts = {m["target"]: m for m in worker["volumes"]}
    assert set(mounts) == {
        "/usr/local/bin/host-health",
        "/var/lib/temporal-health",
        "/fake/ca.pem",
        "/volume1",
        "/volume2",
    }
    writable = [target for target, m in mounts.items() if not m.get("read_only")]
    assert writable == ["/var/lib/temporal-health"]
    test = worker["healthcheck"]["test"]
    assert test[0] == "CMD"
    assert test[-1] == "http://127.0.0.1:8080/readyz"


def test_container_mounts_each_disk_read_only_and_omits_the_flag_by_default() -> None:
    worker = _definition()["services"]["worker"]
    assert "--disk-mount" not in " ".join(worker["command"])
    mounts = {m["target"]: m for m in worker["volumes"]}
    for disk in ("/volume1", "/volume2"):
        assert mounts[disk] == {
            "type": "bind",
            "source": disk,
            "target": disk,
            "read_only": True,
        }


def test_container_passes_each_disk_as_a_flag_when_the_release_supports_it() -> None:
    worker = _definition(host_health_worker_disk_mount_flag=True)["services"]["worker"]
    command = " ".join(worker["command"])
    for disk in ("/volume1", "/volume2"):
        assert f"--disk-mount {disk}" in command


def test_without_a_ca_every_template_runs_plaintext_and_drops_the_ca_mount() -> None:
    plain = {"host_health_worker_tls_ca": ""}
    unit = _render("host-health-worker.service.j2", **plain)
    plist = _render("dev.tbhb.host-health-worker.plist.j2", **plain)
    worker = _definition(**plain)["services"]["worker"]
    command = " ".join(worker["command"])
    for text in (unit, plist, command):
        assert "--tls-" not in text
        assert "--host host-a" in text or "<string>--host</string>" in text
    assert [m["target"] for m in worker["volumes"]] == [
        "/usr/local/bin/host-health",
        "/var/lib/temporal-health",
        "/volume1",
        "/volume2",
    ]


def test_with_a_ca_every_template_keeps_the_certificate_flags() -> None:
    unit = _render("host-health-worker.service.j2")
    plist = _render("dev.tbhb.host-health-worker.plist.j2")
    command = " ".join(_definition()["services"]["worker"]["command"])
    for flag in ("--tls-ca /fake/ca.pem", "--tls-cert /var", "--tls-key /var"):
        assert flag in unit
        assert flag in command
    for flag in ("--tls-ca", "/fake/ca.pem", "--tls-cert", "--tls-key"):
        assert f"<string>{flag}</string>" in plist


def test_container_is_unprivileged_with_a_read_only_root() -> None:
    worker = _definition()["services"]["worker"]
    assert worker["user"] == "65532:65532"
    assert worker["cap_drop"] == ["ALL"]
    assert worker["read_only"] is True
    assert "no-new-privileges:true" in worker["security_opt"]


def test_container_runs_as_the_account_ids_that_own_the_state_folder() -> None:
    worker = _definition(host_health_worker_uid=1038, host_health_worker_gid=65538)
    assert worker["services"]["worker"]["user"] == "1038:65538"


def _tasks(name: str) -> list[dict]:
    return yaml.safe_load((ROLE / "tasks" / name).read_text(encoding="utf-8"))


def _dsm_vars(dsm: bool, **overrides: object) -> dict:
    """Render the role's vars the way Ansible does, on or off DSM."""
    context = {
        **CONTEXT,
        "host_health_uid": 24401,
        "host_health_gid": 24401,
        "host_health_worker_container": False,
        "host_health_worker_dsm": dsm,
        "ansible_facts": {"system": "Linux"},
        **overrides,
    }
    env = NativeEnvironment()
    context.pop("host_health_worker_uid"), context.pop("host_health_worker_gid")
    vars_ = yaml.safe_load((ROLE / "vars" / "main.yml").read_text(encoding="utf-8"))
    for name in (
        "host_health_worker_uid",
        "host_health_worker_gid",
        "host_health_worker_environment",
        "host_health_worker_restart_handler",
    ):
        context[name] = env.from_string(vars_[name]).render(**context)
    return context


def test_off_dsm_the_role_keeps_the_inventory_ids_the_path_and_the_linux_handler() -> (
    None
):
    context = _dsm_vars(False)
    assert (context["host_health_worker_uid"], context["host_health_worker_gid"]) == (
        24401,
        24401,
    )
    assert context["host_health_worker_environment"] == {}
    assert context["host_health_worker_restart_handler"].strip() == (
        "Restart host-health worker on Linux"
    )


def test_on_dsm_the_role_uses_the_ids_dsm_picked_a_docker_path_and_the_dsm_handler() -> (
    None
):
    before = _dsm_vars(True)
    assert before["host_health_worker_uid"] == 24401  # check mode, no account yet
    context = _dsm_vars(
        True, host_health_worker_dsm_uid=1038, host_health_worker_dsm_gid=65538
    )
    assert (context["host_health_worker_uid"], context["host_health_worker_gid"]) == (
        1038,
        65538,
    )
    assert context["host_health_worker_environment"]["PATH"].startswith(
        "/usr/local/bin:"
    )
    assert context["host_health_worker_restart_handler"].strip() == (
        "Restart host-health worker on DSM"
    )
    handlers = yaml.safe_load((ROLE / "handlers" / "main.yml").read_text())
    assert "Restart host-health worker on DSM" in [h["name"] for h in handlers]


def test_dsm_hosts_make_the_group_and_user_with_synogroup_and_synouser() -> None:
    main = _tasks("main.yml")
    by_name = {t["name"]: t for t in main}
    for name in ("Create the worker group", "Create the worker account"):
        assert by_name[name]["when"] == "not host_health_worker_dsm"
    include = by_name["Create the worker account on DSM"]
    assert include["ansible.builtin.include_tasks"] == "dsm_account.yml"
    assert include["when"] == "host_health_worker_dsm"
    names = list(by_name)
    assert (
        names.index("Fetch the released worker on the controller")
        < names.index(include["name"])
        < names.index("Create the private state folder")
    )
    text = (ROLE / "tasks" / "dsm_account.yml").read_text(encoding="utf-8")
    assert "ansible.builtin.group:" not in text and "ansible.builtin.user:" not in text


TOOLS = "{{ host_health_worker_dsm_tools }}"


def test_every_dsm_tool_call_uses_the_full_path_and_become() -> None:
    defaults = yaml.safe_load((ROLE / "defaults" / "main.yml").read_text("utf-8"))
    assert defaults["host_health_worker_dsm_tools"] == "/usr/syno/sbin"
    calls = 0
    for task in _tasks("dsm_account.yml") + _tasks("dsm_account_read.yml"):
        command = task.get("ansible.builtin.command")
        if command is None:
            continue
        calls += 1
        assert command["argv"][0] in (f"{TOOLS}/synogroup", f"{TOOLS}/synouser")
        assert task["become"] is True
    assert calls == 5
    # Check mode only prints predictions, so no task names a bare tool there.
    for task in _tasks("dsm_account.yml"):
        if "ansible.builtin.debug" in task:
            assert "ansible.builtin.command" not in task


def test_dsm_account_creation_checks_first_and_reports_changes_accurately() -> None:
    tasks = {t["name"]: t for t in _tasks("dsm_account.yml")}
    for name, tool, flag, missing in (
        ("dsm_account | Create the DSM group", "synogroup", "--add", "group_gids"),
        ("dsm_account | Create the DSM user", "synouser", "--add", "user_uids"),
    ):
        task = tasks[name]
        argv = task["ansible.builtin.command"]["argv"]
        assert argv[:2] == [f"{TOOLS}/{tool}", flag]
        assert task["become"] is True
        assert f"host_health_worker_dsm_{missing} | length == 0" in task["when"]
        assert "not ansible_check_mode" in task["when"]
        assert ".rc == 0" in task["changed_when"]
    assert tasks["dsm_account | Create the DSM user"]["no_log"] is True
    member = tasks["dsm_account | Add the user to its group"]
    assert member["ansible.builtin.command"]["argv"][:2] == [
        f"{TOOLS}/synogroup",
        "--memberadd",
    ]
    assert member["become"] is True
    assert "host_health_worker_dsm_member_needed" in member["when"]
    read = tasks["dsm_account | Read the group membership"]
    assert read["ansible.builtin.command"]["argv"][0] == f"{TOOLS}/synogroup"
    assert read["become"] is True
    assert read["changed_when"] is False
    assert read["check_mode"] is False
    # Check mode reports each change that a real run would make.
    predicted = [t for t in tasks.values() if "ansible.builtin.debug" in t]
    assert len(predicted) == 3
    assert all(t["changed_when"] is True for t in predicted)


def test_dsm_unit_is_driven_with_systemctl_and_every_docker_task_gets_the_path() -> (
    None
):
    main = _tasks("main.yml")
    block = next(t for t in main if "block" in t)["block"]
    for task in block:
        if "ansible.builtin.systemd_service" in task:
            assert "not host_health_worker_dsm" in task["when"]
    dsm = next(t for t in block if t["name"] == "Enable and start the unit on DSM")
    assert dsm["ansible.builtin.include_tasks"] == "dsm_unit.yml"
    argvs = [
        t["ansible.builtin.command"]["argv"]
        for t in _tasks("dsm_unit.yml")
        if "ansible.builtin.command" in t
    ]
    assert all(argv[0] == "/usr/bin/systemctl" for argv in argvs)
    probe = next(t for t in main if t["name"] == "Probe docker compose")
    compose = next(t for t in block if "community.docker.docker_compose_v2" in t)
    handlers = yaml.safe_load((ROLE / "handlers" / "main.yml").read_text())
    container = next(h for h in handlers if h["name"].endswith("container"))
    enroll = _tasks("enroll.yml")
    commands = [
        enroll[0],
        *(
            t
            for t in enroll[1]["block"]
            if "ansible.builtin.command" in t
            and "--state-dir" in t["ansible.builtin.command"]["argv"]
        ),
    ]
    for task in (probe, compose, container, *commands):
        assert task["environment"] == "{{ host_health_worker_environment }}"


def test_one_shot_tasks_reuse_the_definition_through_compose_run() -> None:
    vars_ = yaml.safe_load((ROLE / "vars" / "main.yml").read_text(encoding="utf-8"))
    expression = vars_["host_health_worker_one_shot"]
    prefix = ast.literal_eval(Template(expression).render(**CONTEXT))
    assert prefix == [
        "docker", "compose", "--file", "-", "run", "--rm", "-T", "--no-deps", "worker",
    ]  # fmt: skip
    host = ast.literal_eval(
        Template(expression).render(
            **{**CONTEXT, "host_health_worker_container": False}
        )
    )
    assert host == ["/usr/local/bin/host-health"]
    tasks = yaml.safe_load((ROLE / "tasks" / "enroll.yml").read_text(encoding="utf-8"))
    runs = [
        t["ansible.builtin.command"]
        for t in tasks[:1] + tasks[1]["block"]
        if "ansible.builtin.command" in t
        and "--state-dir" in t["ansible.builtin.command"]["argv"]
    ]
    assert len(runs) == 2
    for run in runs:
        assert run["argv"].startswith("{{ host_health_worker_one_shot + [")
        assert "host_health_worker_definition" in run["stdin"]


def test_missing_docker_compose_stops_the_role_with_a_named_error() -> None:
    text = (ROLE / "tasks" / "main.yml").read_text(encoding="utf-8")
    tasks = yaml.safe_load(text)
    probe = next(
        t
        for t in tasks
        if "docker compose" in t["name"] and "ansible.builtin.command" in t
    )
    assert probe["ansible.builtin.command"]["argv"] == ["docker", "compose", "version"]
    check = next(
        t
        for t in tasks
        if "ansible.builtin.assert" in t and "docker compose" in t["name"]
    )
    assert (
        "host_health_worker: docker compose is missing"
        in check["ansible.builtin.assert"]["fail_msg"]
    )


def _stamp_proof_line(
    stdout: str, rc: int = 0, hosts: tuple[str, ...] = ("h0", "h1")
) -> str:
    """Render the proof play's debug message against a fake Mimir answer."""
    (play,) = yaml.safe_load((PLAYBOOKS / "host-health-proof.yml").read_text())
    env = NativeEnvironment()
    env.filters["from_json"] = json.loads
    env.filters["extract"] = lambda key, mapping, attr: mapping[key][attr]
    context = dict(play["vars"]) | {
        "host_health_proof_read": {"rc": rc, "stdout": stdout},
        "inventory_hostname": "o11y-a",
        "groups": {"host_health": [f"inv{n}" for n in range(len(hosts))]},
        "hostvars": {
            f"inv{n}": {"host_health_host": host} for n, host in enumerate(hosts)
        },
    }
    task = play["tasks"][1]
    for name, template in task["vars"].items():
        context[name] = env.from_string(template).render(**context)
    return " ".join(
        env.from_string(task["ansible.builtin.debug"]["msg"]).render(**context).split()
    )


def _ages(*ages: str) -> str:
    """Self-reported stamps of h0, h1, ...: each worker probes its own host."""
    result = [
        {"metric": {"host": f"h{n}", "instance": f"h{n}"}, "value": [0, age]}
        for n, age in enumerate(ages)
    ]
    return json.dumps({"status": "success", "data": {"result": result}})


def _series(*pairs: tuple[str, str, str]) -> str:
    """Stamps as (instance, host, age): the worker `instance` probed `host`."""
    result = [
        {"metric": {"host": host, "instance": instance}, "value": [0, age]}
        for instance, host, age in pairs
    ]
    return json.dumps({"status": "success", "data": {"result": result}})


def test_stamp_proof_passes_only_when_every_stamp_is_under_105_seconds() -> None:
    assert _stamp_proof_line(_ages("3.5", "104.9")).startswith(
        "PROOF host-health PASS o11y-a: 2 stamps"
    )
    assert _stamp_proof_line(_ages("3.5", "105")).startswith("PROOF host-health FAIL")


def test_stamp_proof_fails_unless_every_host_has_a_reachable_stamp() -> None:
    hosts = tuple(f"h{n}" for n in range(7))
    assert _stamp_proof_line(_ages("3.5")).startswith("PROOF host-health FAIL")
    assert _stamp_proof_line(_ages("3.5", "4"), hosts=hosts).startswith(
        "PROOF host-health FAIL"
    )
    assert "of 7 hosts" in _stamp_proof_line(_ages("3.5"), hosts=hosts)


def test_stamp_proof_needs_seven_distinct_stamps_for_seven_hosts() -> None:
    hosts = tuple(f"h{n}" for n in range(7))
    stamps = ("4",) * len(hosts)
    assert _stamp_proof_line(_ages(*stamps), hosts=hosts).startswith(
        "PROOF host-health PASS o11y-a: 7 stamps of 7 hosts"
    )
    duplicate = (*hosts[:-1], hosts[0])
    assert _stamp_proof_line(_ages(*stamps[:-1]), hosts=duplicate).startswith(
        "PROOF host-health FAIL o11y-a: 6 stamps of 7 hosts"
    )


def test_stamp_proof_passes_a_healthy_fleet_whose_workers_probe_every_host() -> None:
    hosts = ("h0", "h1", "h2")
    every_pair = tuple((i, h, "3") for i in hosts for h in hosts)
    line = _stamp_proof_line(_series(*every_pair), hosts=hosts)
    assert line.startswith("PROOF host-health PASS o11y-a: 3 stamps of 3 hosts")


def test_stamp_proof_ignores_peer_stamps_that_mask_a_stopped_worker() -> None:
    peers = (("h0", "h0", "3"), ("h0", "h1", "3"), ("h1", "h0", "3"))
    assert _stamp_proof_line(_series(*peers)).startswith("PROOF host-health FAIL")
    stale = (("h0", "h0", "3"), ("h1", "h1", "300"), ("h0", "h1", "3"))
    assert _stamp_proof_line(_series(*stale)).startswith("PROOF host-health FAIL")


def test_stamp_proof_counts_each_host_once_when_extra_labels_split_series() -> None:
    stamps = _series(
        ("h0", "h0", "3"), ("h0", "h0", "4"), ("h0", "h0", "300"), ("h1", "h1", "5")
    )
    response = json.loads(stamps)
    series = response["data"]["result"]
    for replica, sample in enumerate(series):
        sample["metric"]["replica"] = str(replica)
    assert _stamp_proof_line(json.dumps(response)).startswith(
        "PROOF host-health PASS o11y-a: 2 stamps of 2 hosts"
    )
    response["data"]["result"] = series[:2]
    assert _stamp_proof_line(json.dumps(response)).startswith(
        "PROOF host-health FAIL o11y-a: 1 stamps of 2 hosts"
    )


def test_stamp_proof_reads_only_the_reachable_stamps() -> None:
    (play,) = yaml.safe_load((PLAYBOOKS / "host-health-proof.yml").read_text())
    assert 'check="reachable"' in play["vars"]["host_health_proof_query"]


def test_stamp_proof_fails_without_stamps_or_when_mimir_is_unreachable() -> None:
    assert _stamp_proof_line(_ages()).startswith("PROOF host-health FAIL")
    assert _stamp_proof_line("", rc=1).startswith("PROOF host-health FAIL")


def test_stamp_proof_reads_in_check_mode_and_changes_nothing() -> None:
    (play,) = yaml.safe_load((PLAYBOOKS / "host-health-proof.yml").read_text())
    read = play["tasks"][0]
    assert read["check_mode"] is False
    assert read["changed_when"] is False
    assert read["failed_when"] is False
    assert "ansible.builtin.command" in read


def _worker_plays() -> list[dict]:
    plays = []
    for name in ("host-health.yml", "host-health-schedule.yml"):
        plays += yaml.safe_load((PLAYBOOKS / name).read_text(encoding="utf-8"))
    return plays


def _strings(node: object) -> list[str]:
    if isinstance(node, str):
        return [node]
    if isinstance(node, dict):
        node = list(node.values())
    if isinstance(node, list):
        return [s for item in node for s in _strings(item)]
    return []


def test_worker_plays_target_the_host_health_group() -> None:
    assert {play["hosts"] for play in _worker_plays()} == {"host_health"}


def test_worker_plays_read_only_variables_the_role_defines() -> None:
    specs = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())
    known = set(specs["argument_specs"]["main"]["options"])
    for play in _worker_plays():
        known |= set(play.get("vars", {}))
        known |= {t["register"] for t in play.get("tasks", []) if "register" in t}
        text = " ".join(_strings([play.get("tasks", []), play.get("become_user")]))
        read = set(re.findall(r"host_health_\w+", text))
        assert read <= known, sorted(read - known)


def _fetch(tmp_path: Path, pin: str) -> tuple[subprocess.CompletedProcess, Path]:
    """Run the role's build.yml on the controller against a fake release file."""
    release = tmp_path / "release" / "host-health"
    release.parent.mkdir(exist_ok=True)
    release.write_bytes(b"fake host-health binary\n")
    cache = tmp_path / "cache"
    play = tmp_path / "play.yml"
    play.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "gather_facts": False,
                    "tasks": [
                        {
                            "ansible.builtin.include_tasks": str(
                                ROLE / "tasks" / "build.yml"
                            )
                        }
                    ],
                }
            ]
        ),
        encoding="utf-8",
    )
    extra = {
        "host_health_worker_cache": str(cache),
        "host_health_worker_release_url": release.as_uri(),
        "host_health_worker_platform": "linux-amd64",
        "ansible_python_interpreter": sys.executable,
        "host_health_worker_sha256": {"linux-amd64": pin},
    }
    env = {
        "HOME": str(tmp_path),
        "PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin",
        "ANSIBLE_HOME": str(tmp_path / "home"),
        "ANSIBLE_REMOTE_TMP": str(tmp_path / "tmp"),
        "ANSIBLE_LOCAL_TEMP": str(tmp_path / "tmp"),
        "PYTHONPATH": os.pathsep.join(sys.path),
    }
    run = subprocess.run(
        [sys.executable, "-m", "ansible", "playbook", "-i", "localhost,", "-c", "local", "-e", json.dumps(extra), str(play)],
        cwd=tmp_path, env=env, capture_output=True, text=True, check=False,
    )  # fmt: skip
    return run, cache / "host-health"


def test_the_role_compiles_nothing_on_the_controller() -> None:
    for path in (ROLE / "tasks").glob("*.yml"):
        text = path.read_text(encoding="utf-8")
        assert "go, build" not in text, path
        assert "GOOS" not in text, path
    assert "host_health_worker_repo" not in (ROLE / "defaults" / "main.yml").read_text()


def test_the_release_binary_is_fetched_before_any_host_change() -> None:
    tasks = yaml.safe_load((ROLE / "tasks" / "main.yml").read_text(encoding="utf-8"))
    names = [t["name"] for t in tasks]
    fetch = tasks[names.index("Fetch the released worker on the controller")]
    assert fetch["ansible.builtin.include_tasks"] == "build.yml"
    assert names.index(fetch["name"]) < names.index("Create the worker group")


def test_a_matching_checksum_keeps_the_binary_in_the_cache(tmp_path: Path) -> None:
    pin = hashlib.sha256(b"fake host-health binary\n").hexdigest()
    run, binary = _fetch(tmp_path, pin)
    assert run.returncode == 0, run.stdout + run.stderr
    assert binary.read_bytes() == b"fake host-health binary\n"


def test_a_wrong_checksum_fails_and_leaves_no_binary(tmp_path: Path) -> None:
    run, binary = _fetch(tmp_path, "0" * 64)
    assert run.returncode != 0
    assert "checksum" in (run.stdout + run.stderr).lower()
    assert not binary.exists()


_DSM_ACTION = """
import base64
import json
from pathlib import Path
from ansible.plugins.action import ActionBase

class ActionModule(ActionBase):
    def run(self, tmp=None, task_vars=None):
        path = Path(task_vars["dsm_fixture_state"])
        state = json.loads(path.read_text())
        kind = self._task.args["kind"]
        params = self._task.args["params"]
        if kind == "slurp":
            src = params["src"]
            line = (
                "temporal-health:x:1038:65538::/var/lib/temporal-health:/usr/sbin/nologin\\n"
                if src == "/etc/passwd"
                else "temporal-health:x:65538:\\n"
            )
            return {"content": base64.b64encode(line.encode()).decode(), "changed": False}
        assert self._task.become is True
        argv = params["argv"]
        event = argv[1]
        state["events"].append(event)
        if event == "--get":
            members = "".join(f"{i}:[{m}]\\n" for i, m in enumerate(state["members"]))
            result = {
                "rc": state.get("get_rc", 0),
                "stdout": (
                    "Group Name: [temporal-health]\\n"
                    "Group Type: [AUTH_LOCAL]\\n"
                    "Group ID:   [65538]\\n"
                    "Group Members: \\n" + members
                ),
                "stderr": "",
                "changed": False,
            }
        elif event == "--memberadd":
            assert not self._task.check_mode
            if state["add_succeeds"] and "temporal-health" not in state["members"]:
                state["members"].append("temporal-health")
            result = {"rc": state["add_rc"], "stdout": "", "stderr": "", "changed": True}
        else:
            raise AssertionError(f"unexpected DSM command: {argv}")
        path.write_text(json.dumps(state))
        return result
"""


def _run_dsm_account(
    tmp_path: Path, *, members: list[str], add_rc: int, add_succeeds: bool
) -> tuple[subprocess.CompletedProcess[str], dict]:
    """Run dsm_account.yml with simulated slurp and synogroup calls."""
    actions = tmp_path / "actions"
    actions.mkdir(exist_ok=True)
    (actions / "dsm_fixture.py").write_text(_DSM_ACTION, encoding="utf-8")
    for filename in ("dsm_account.yml", "dsm_account_read.yml"):
        tasks = _tasks(filename)
        for task in tasks:
            for kind in ("command", "slurp"):
                module = f"ansible.builtin.{kind}"
                if module in task:
                    task["dsm_fixture"] = {"kind": kind, "params": task.pop(module)}
        (tmp_path / filename).write_text(yaml.safe_dump(tasks), encoding="utf-8")
    config = tmp_path / "ansible.cfg"
    config.write_text(
        f"[defaults]\naction_plugins={actions}\n"
        f"local_tmp={tmp_path / 'local'}\nretry_files_enabled=False\n",
        encoding="utf-8",
    )
    state_path = tmp_path / "state.json"
    state_path.write_text(
        json.dumps(
            {
                "members": list(members),
                "events": [],
                "add_rc": add_rc,
                "add_succeeds": add_succeeds,
            }
        ),
        encoding="utf-8",
    )
    play = tmp_path / "play.yml"
    play.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "connection": "local",
                    "gather_facts": False,
                    "vars": {
                        "host_health_worker_account": "temporal-health",
                        "host_health_worker_dsm_tools": "/usr/syno/sbin",
                        "dsm_fixture_state": str(state_path),
                    },
                    "tasks": [{"ansible.builtin.include_tasks": "dsm_account.yml"}],
                }
            ]
        ),
        encoding="utf-8",
    )
    env = {
        "HOME": str(tmp_path),
        "PATH": f"{Path(sys.executable).parent}:/usr/bin:/bin",
        "ANSIBLE_CONFIG": str(config),
        "ANSIBLE_HOME": str(tmp_path / "home"),
        "ANSIBLE_REMOTE_TMP": str(tmp_path / "tmp"),
        "ANSIBLE_LOCAL_TEMP": str(tmp_path / "tmp"),
        "PYTHONPATH": os.pathsep.join(sys.path),
    }
    run = subprocess.run(
        [sys.executable, "-m", "ansible", "playbook", "-i", "localhost,", str(play)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    return run, json.loads(state_path.read_text(encoding="utf-8"))


def test_dsm_memberadd_succeeds_when_synogroup_exits_one_and_read_back_lists_member(
    tmp_path: Path,
) -> None:
    run, state = _run_dsm_account(tmp_path, members=[], add_rc=1, add_succeeds=True)
    assert run.returncode == 0, run.stdout + run.stderr
    assert "changed=1" in run.stdout
    assert state["events"] == ["--get", "--memberadd", "--get"]
    assert "temporal-health" in state["members"]


def test_dsm_memberadd_fails_when_read_back_omits_member(tmp_path: Path) -> None:
    run, state = _run_dsm_account(tmp_path, members=[], add_rc=1, add_succeeds=False)
    assert run.returncode != 0
    assert state["events"] == ["--get", "--memberadd", "--get"]


def test_dsm_memberadd_second_apply_reports_no_changes(tmp_path: Path) -> None:
    run, state = _run_dsm_account(
        tmp_path, members=["temporal-health"], add_rc=0, add_succeeds=True
    )
    assert run.returncode == 0, run.stdout + run.stderr
    assert state["events"] == ["--get"]
    assert "changed=0" in run.stdout
