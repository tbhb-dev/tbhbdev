"""Keep the NATS role a pinned release under a supervised, drained restart."""

import json
import os
import shutil
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace

import pytest
import yaml
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "nats"
SMOKE = ANSIBLE / "playbooks/nats-smoke.yml"
SMOKE_VOTER_FILE = ANSIBLE / "tasks/nats-smoke-voter.yml"
ROTATE = ANSIBLE / "playbooks/nats-route-rotate.yml"
PLAY = ANSIBLE / "playbooks/nats.yml"
CONF = ANSIBLE.parent / "apps/nats/nats.conf.j2"
LOADER = DataLoader()


def _tasks(name: str) -> dict:
    return {
        task["name"]: task
        for task in LOADER.load_from_file(
            str(ROLE / "tasks" / name), trusted_as_template=True
        )
    }


MAIN = _tasks("main.yml")
RESTART = _tasks("restart.yml")
ROLE_VARS = LOADER.load_from_file(str(ROLE / "vars/main.yml"), trusted_as_template=True)
ROLE_DEFAULTS = LOADER.load_from_file(
    str(ROLE / "defaults/main.yml"), trusted_as_template=True
)


def _templar(**variables: object) -> Templar:
    return Templar(loader=LOADER, variables=variables)


def _render(text: str, **overrides: object) -> object:
    variables = {
        "ansible_managed": "managed",
        **ROLE_DEFAULTS,
        **ROLE_VARS,
        **overrides,
    }
    return _templar(**variables).template(trust_as_template(text))


def test_the_unit_runs_as_the_service_account_with_the_design_limits() -> None:
    unit = str(_render((ROLE / "templates/nats.service.j2").read_text()))
    assert "User=nats\n" in unit
    assert "KillSignal=SIGUSR2\n" in unit
    assert "TimeoutStopSec=160s\n" in unit
    for line in ("MemoryMax=4G", "CPUWeight=200", "IOWeight=200"):
        assert f"{line}\n" in unit


def test_the_config_is_private_and_checked_before_it_is_installed() -> None:
    task = _tasks("render_voter.yml")["render_voter | Render the server config"]
    template = task["ansible.builtin.template"]
    assert template["mode"] == "0640"
    assert (template["owner"], template["group"]) == ("root", "{{ nats_user }}")
    assert _render(template["validate"]) == "/usr/local/bin/nats-server -t -c %s"
    assert task["no_log"] is True
    assert task["diff"] is False
    assert template["src"] == "{{ role_path }}/../../../apps/nats/nats.conf.j2"


@pytest.mark.parametrize("platform", sorted(ROLE_VARS["nats_archive_sha256"]))
def test_each_archive_is_checked_against_its_pinned_checksum(platform: str) -> None:
    get_url = MAIN["Download the pinned release"]["ansible.builtin.get_url"]
    pin = ROLE_VARS["nats_archive_sha256"][platform]
    assert _render(get_url["checksum"], nats_platform=platform) == f"sha256:{pin}"
    assert _render(get_url["url"], nats_platform=platform).endswith(
        f"/v2.15.3/nats-server-v2.15.3-{platform}.tar.gz"
    )


def test_a_changed_binary_or_config_restarts_the_server() -> None:
    for name in ("Install the server binary", "Render the server config"):
        assert MAIN[name]["notify"] == "Restart NATS"


VOTERS = {"voter-a": "10.0.0.1", "voter-b": "10.0.0.2", "voter-c": "10.0.0.3"}


def _seeds(play: int, host: str) -> list[str]:
    plays = LOADER.load_from_file(str(PLAY), trusted_as_template=True)
    hostvars = {name: {"nats_bind_addr": addr} for name, addr in VOTERS.items()}
    return _templar(
        **ROLE_DEFAULTS,
        groups={"nats": list(VOTERS)},
        hostvars=hostvars,
        inventory_hostname=host,
    ).template(trust_as_template(plays[play]["vars"]["nats_routes"]))


@pytest.mark.parametrize("host", VOTERS)
def test_each_voter_lists_only_the_other_voters_as_seeds(host: str) -> None:
    seeds = _seeds(0, host)
    assert seeds == [f"{addr}:6222" for name, addr in VOTERS.items() if name != host]
    config = _render(
        CONF.read_text(),
        node_class="voter",
        routes=seeds,
        cluster_name="c",
        cluster_addr=VOTERS[host],
        cluster_port=6222,
        route_user="route",
        route_password="pw",
        route_auth_timeout=2,
        accounts={},
        server_name=host,
        client_addr=VOTERS[host],
        client_port=4222,
        lame_duck_duration="120s",
        lame_duck_grace_period="10s",
        store_dir="/s",
        operator_jwt="o",
        system_account="s",
    )
    assert "max_payload: 27262976\n" in config
    assert VOTERS[host] + ":6222" not in "".join(
        line for line in config.splitlines() if "nats-route://" in line
    )


def test_a_storage_server_seeds_from_every_voter() -> None:
    assert _seeds(1, "storage-a") == [f"{addr}:6222" for addr in VOTERS.values()]


def test_the_shared_host_slice_covers_the_server_and_the_backup() -> None:
    places = {
        "nats.service": MAIN["Place the server in the shared-host slice"],
        "nats-backup.service": _tasks("backup.yml")[
            "backup | Place the backup in the shared-host slice"
        ],
    }
    for unit, task in places.items():
        assert task["vars"]["nats_slice_unit"] == unit
        assert "when" not in task
    slice_tasks = _tasks("slice.yml")
    directory = slice_tasks["slice | Create the drop-in directory"]
    path = _render(
        directory["ansible.builtin.file"]["path"], nats_slice_unit="nats.service"
    )
    assert path == "/etc/systemd/system/nats.service.d"
    drop_in = slice_tasks["slice | Write the drop-in"]["ansible.builtin.copy"]
    content = drop_in["content"]
    assert str(_render(content, nats_slice="prod.slice")).endswith(
        "[Service]\nSlice=prod.slice\n"
    )
    assert slice_tasks["slice | Write the drop-in"]["when"] == (
        "nats_slice | length > 0"
    )
    removal = slice_tasks["slice | Remove the drop-in"]
    assert removal["ansible.builtin.file"]["state"] == "absent"
    assert _render(
        removal["ansible.builtin.file"]["path"], nats_slice_unit="nats-backup.service"
    ) == ("/etc/systemd/system/nats-backup.service.d/slice.conf")
    assert removal["notify"] == "Restart NATS"
    assert ROLE_DEFAULTS["nats_slice"] == ""


def test_the_restart_waits_for_the_old_process_when_the_stop_command_returns_early() -> (
    None
):
    names = list(RESTART)
    signal, wait, start, health = (
        names.index(f"restart | {step}")
        for step in (
            "Put the old server in lame duck mode",
            "Wait for the old server to exit",
            "Start the server",
            "Check the server health",
        )
    )
    assert signal < wait < start < health
    old = SimpleNamespace(stdout_lines=["4242"])
    task = RESTART[names[wait]]
    assert _render(task["ansible.builtin.command"]["argv"][-1], nats_old=old) == "4242"
    # The old process is still there while kill -0 succeeds, so the task keeps waiting.
    until = task["until"]
    assert (
        _templar(nats_old_alive=SimpleNamespace(rc=0)).evaluate_expression(until)
        is False
    )
    assert _templar(nats_old_alive=SimpleNamespace(rc=1)).evaluate_expression(until)
    assert int(_render(task["retries"])) * task["delay"] >= 130
    assert task["failed_when"] == "nats_old_alive.rc == 0"


def _flatten(tasks: list[dict]) -> list[dict]:
    flat = []
    for task in tasks:
        flat.append(task)
        for key in ("block", "rescue", "always"):
            flat.extend(_flatten(task.get(key, [])))
    return flat


SMOKE_TASKS = _flatten(
    [t for play in LOADER.load_from_file(str(SMOKE)) for t in play.get("tasks", [])]
)
SMOKE_VOTER = _flatten(
    LOADER.load_from_file(str(SMOKE_VOTER_FILE), trusted_as_template=True)
)


def _smoke_task(tasks: list[dict], name: str) -> dict:
    return next(task for task in tasks if task["name"] == name)


def test_the_smoke_play_always_restarts_a_voter_and_deletes_its_stream() -> None:
    start = _smoke_task(SMOKE_VOTER, "nats-smoke-voter | Start the voter again")
    assert start["ansible.builtin.systemd_service"]["state"] == "started"
    assert any(start in task.get("always", []) for task in SMOKE_VOTER)
    names = [task["name"] for task in SMOKE_TASKS]
    assert names.index("Delete the smoke stream") > names.index("Back up the stream")
    delete = _smoke_task(SMOKE_TASKS, "Delete the smoke stream")
    assert delete["ansible.builtin.command"]["argv"][-2:] == [
        "{{ nats_smoke_stream }}",
        "--force",
    ]
    assert any(delete in task.get("always", []) for task in SMOKE_TASKS)


def test_the_smoke_play_fails_when_an_acknowledged_message_is_missing() -> None:
    check = _smoke_task(
        SMOKE_VOTER, "nats-smoke-voter | Check no acknowledged message is missing"
    )["ansible.builtin.assert"]["that"]
    for stored, expected in ((99, False), (100, True), (101, True)):
        info = {"state": {"messages": stored}}
        templar = _templar(nats_smoke_info=info, nats_smoke_acked=100)
        assert templar.evaluate_expression(check) is expected


def test_no_credential_reaches_the_arguments_or_logs() -> None:
    for task in [*SMOKE_TASKS, *SMOKE_VOTER]:
        if "block" in task:
            continue
        if "creds_content" in str(task):
            assert task["no_log"] is True, task["name"]
        argv = task.get("ansible.builtin.command", {}).get("argv", [])
        assert "creds_content" not in str(argv)


def test_the_health_checks_read_the_loopback_port() -> None:
    urls = [
        _smoke_task(SMOKE_TASKS, "Check the server health"),
        _smoke_task(SMOKE_VOTER, "nats-smoke-voter | Check the voter health"),
    ]
    for task in urls:
        assert task["ansible.builtin.uri"]["url"].startswith("http://127.0.0.1:8222/")


def test_the_macos_voter_restarts_and_proves_a_new_process() -> None:
    names = [task["name"] for task in SMOKE_VOTER]
    before, restart, proof = (
        names.index(f"nats-smoke-voter | {step}")
        for step in (
            "Read the macOS voter process",
            "Restart the macOS voter",
            "Prove the macOS voter runs a new process",
        )
    )
    assert before < restart < proof
    label = "dev.tbhb.nats"
    assert (
        _render(
            SMOKE_VOTER[restart]["ansible.builtin.command"]["argv"][-1],
            nats_smoke_voter_label=label,
        )
        == f"system/{label}"
    )
    until = SMOKE_VOTER[proof]["until"]
    for old, new, expected in ((41, 42, True), (41, 41, False), (41, None, False)):
        new_process = (
            f"state = running\n\tpid = {new}\n" if new else "state = waiting\n"
        )
        templar = _templar(
            nats_smoke_voter_before=SimpleNamespace(stdout=f"pid = {old}\n"),
            nats_smoke_voter_after=SimpleNamespace(stdout=new_process),
        )
        assert templar.evaluate_expression(until) is expected


def test_each_voter_restarts_with_its_own_service_manager() -> None:
    darwin = {"nats_smoke_voter_darwin": True}
    for name in (
        "Restart the voter",
        "Start the voter again",
    ):
        systemd = _smoke_task(SMOKE_VOTER, f"nats-smoke-voter | {name}")
        assert _templar(**darwin).evaluate_expression(systemd["when"]) is False
        assert _templar(nats_smoke_voter_darwin=False).evaluate_expression(
            systemd["when"]
        )
    for name in ("Restart the macOS voter", "Start the macOS voter again"):
        launchd = _smoke_task(SMOKE_VOTER, f"nats-smoke-voter | {name}")
        assert _templar(**darwin).evaluate_expression(launchd["when"])
        assert launchd["ansible.builtin.command"]["argv"][0] == "/bin/launchctl"
    start = _smoke_task(SMOKE_VOTER, "nats-smoke-voter | Start the macOS voter again")
    assert any(start in task.get("always", []) for task in SMOKE_VOTER)


def test_the_credentials_are_read_through_the_controller_secret_route() -> None:
    read = _smoke_task(SMOKE_TASKS, "Read the credentials from 1Password")
    assert read["no_log"] is True
    for fact in read["ansible.builtin.set_fact"].values():
        assert "nats_smoke_lookup_command" in fact
        assert "op read" not in fact
        assert "--account" not in fact
    assert "nats_smoke_op_account" not in SMOKE.read_text()


def test_a_passing_smoke_run_ends_with_the_proof_line() -> None:
    last = SMOKE_TASKS[-1]
    assert last["name"] == "Report the smoke proof"
    assert last["ansible.builtin.debug"]["msg"] == "smoke proof OK"


def test_route_rotation_restarts_storage_before_voters_and_stops_on_failure() -> None:
    plays = LOADER.load_from_file(str(ROTATE))
    rollout = [play for play in plays if play.get("serial") == 1]
    assert [play["hosts"] for play in rollout] == ["nats_storage", "nats"]
    assert all(play["any_errors_fatal"] for play in plays)


def test_route_rotation_resumes_and_replays_without_printing_the_secret(
    tmp_path: Path,
) -> None:
    roles = tmp_path / "ops/ansible/roles"
    tasks = shutil.copytree(ROLE, roles / "nats") / "tasks"
    app = tmp_path / "ops/apps/nats"
    app.mkdir(parents=True)
    shutil.copy(ANSIBLE.parent / "apps/nats/nats.conf.j2", app)
    for kind in ("voter", "storage"):
        render = tasks / f"render_{kind}.yml"
        config = yaml.safe_load(render.read_text())
        template = config[0]["ansible.builtin.template"]
        for key in ("owner", "group"):
            del template[key]
        render.write_text(yaml.safe_dump(config))

    timeline = tmp_path / "restarts"
    restart = [
        {
            "name": "Check the restart fixture",
            "ansible.builtin.assert": {
                "that": "inventory_hostname != fixture_failing_host",
            },
        },
        {
            "name": "Record a restart",
            "ansible.builtin.lineinfile": {
                "path": str(timeline),
                "line": "{{ inventory_hostname }}",
                "create": True,
                "mode": "0600",
            },
            "changed_when": True,
        },
    ]
    for file in ("restart.yml", "restart_storage.yml"):
        (tasks / file).write_text(yaml.safe_dump(restart))

    storage = ["storage-a", "storage-b"]
    voters = ["voter-a", "voter-b", "voter-c"]
    hosts = storage + voters
    old, new = "previous-fixture-secret", "next-fixture-secret"
    for host in hosts:
        (tmp_path / f"{host}.conf").write_text(f'password: "{old}"\n')
    inventory = tmp_path / "inventory.yml"
    inventory.write_text(
        yaml.safe_dump(
            {
                "all": {
                    "vars": {
                        "ansible_connection": "local",
                        "ansible_become": False,
                        "ansible_python_interpreter": sys.executable,
                        "ansible_remote_tmp": str(tmp_path / "ansible"),
                    },
                    "children": {
                        "nats_storage": {"hosts": dict.fromkeys(storage)},
                        "nats": {"hosts": dict.fromkeys(voters)},
                    },
                }
            }
        )
    )
    extra = tmp_path / "vars.json"
    extra.touch(mode=0o600)

    class Health(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            ready = (
                self.path == "/healthz"
                and voters[1] in timeline.read_text().splitlines()
            )
            self.send_response(200 if ready else 503)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Health)
    serving = Thread(target=server.serve_forever, daemon=True)
    serving.start()

    def run(failing_host: str = "") -> subprocess.CompletedProcess[str]:
        extra.write_text(
            json.dumps(
                {
                    "nats_route_rotation_password": new,
                    "nats_routes": ["127.0.0.1:6222"],
                    "nats_bind_addr": "127.0.0.1",
                    "nats_monitor_port": server.server_port,
                    "nats_cluster_name": "fixture",
                    "nats_operator_jwt": "fixture",
                    "nats_system_account": "fixture",
                    "nats_accounts": {},
                    "nats_config": str(tmp_path / "{{ inventory_hostname }}.conf"),
                    "nats_binary": "/bin/true",
                    "fixture_failing_host": failing_host,
                }
            )
        )
        argv = [
            sys.executable,
            "-m",
            "ansible.cli.playbook",
            "-i",
            str(inventory),
            str(ROTATE),
            "--extra-vars",
            f"@{extra}",
            "--diff",
            "--verbose",
        ]
        result = subprocess.run(
            argv,
            env=os.environ
            | {
                "ANSIBLE_NOCOLOR": "1",
                "ANSIBLE_PIPELINING": "true",
                "ANSIBLE_ROLES_PATH": str(roles),
            },
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        assert all(
            value not in result.stdout + result.stderr + str(argv)
            for value in (old, new)
        )
        return result

    try:
        interrupted = run(storage[1])
        assert interrupted.returncode != 0
        assert timeline.is_file(), interrupted.stdout + interrupted.stderr
        assert timeline.read_text().splitlines() == storage[:1], interrupted.stdout
        resumed = run()
        assert resumed.returncode == 0, resumed.stdout + resumed.stderr
        assert timeline.read_text().splitlines() == hosts
        for host in hosts:
            config = (tmp_path / f"{host}.conf").read_text()
            assert f'password: "{new}"' in config
            assert f"nats-route://route:{new}@" in config
        replay = run()
        assert replay.returncode == 0, replay.stdout + replay.stderr
        assert replay.stdout.count("changed=0") == len(hosts), replay.stdout
    finally:
        server.shutdown()
        serving.join()
        server.server_close()
