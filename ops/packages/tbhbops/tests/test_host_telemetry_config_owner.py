"""Run the host telemetry role on a host whose Alloy file another play owns."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROLE_PATH = Path("ansible/roles/host_telemetry")
ROLE = next(
    path / ROLE_PATH for path in Path(__file__).parents if (path / ROLE_PATH).is_dir()
)
CONFIG = "/etc/alloy/config.alloy"
ENDPOINT = "http://otlp.example.invalid:4318"
MESSAGE = f"Left {CONFIG} on owned-host alone, because other-play.yml owns it."

# These only decide or print, so they run as they are. Every other module would
# change the machine, so a stand-in records its call and reports a change.
REAL = {"assert", "debug", "include_tasks", "meta", "set_fact"}
ACTION = """
import json
from pathlib import Path
from ansible.plugins.action import ActionBase

class ActionModule(ActionBase):
    def run(self, tmp=None, task_vars=None):
        with Path(task_vars["fixture_root"], "calls").open("a") as calls:
            calls.write(json.dumps([self._task.get_name(), self._task.args]) + "\\n")
        return {"changed": True, "rc": 0, "stat": {"exists": True}}
"""


def _simulate(tasks: list[dict]) -> list[dict]:
    for task in tasks:
        _simulate(task.get("block", []))
        for key in [key for key in task if key.startswith("ansible.builtin.")]:
            module = key.removeprefix("ansible.builtin.")
            if module == "template" and task[key]["dest"] == CONFIG:
                task[key] = {
                    "src": task[key]["src"],
                    "dest": "{{ fixture_root }}/config.alloy",
                }
            elif module not in REAL:
                task["record"] = {"module": module, "args": task.pop(key)}
    return tasks


@pytest.mark.parametrize("system", ["Linux", "Darwin"])
def test_the_owner_keeps_its_file_and_the_rest_of_the_role_runs(
    tmp_path: Path, system: str
) -> None:
    role = tmp_path / "roles/host_telemetry"
    shutil.copytree(ROLE, role, copy_function=shutil.copyfile)
    for name in ("tasks/main.yml", "handlers/main.yml"):
        tasks = _simulate(yaml.safe_load((ROLE / name).read_text(encoding="utf-8")))
        (role / name).write_text(yaml.safe_dump(tasks), encoding="utf-8")
    (tmp_path / "actions").mkdir()
    (tmp_path / "actions/record.py").write_text(ACTION, encoding="utf-8")
    (tmp_path / "ansible.cfg").write_text(
        f"[defaults]\naction_plugins={tmp_path}/actions\nroles_path={tmp_path}/roles\n"
        f"home={tmp_path}/home\nremote_tmp={tmp_path}/remote\n",
        encoding="utf-8",
    )
    hosts: dict[str, dict[str, str]] = {
        "owned-host": {"host_telemetry_config_owner": "other-play.yml"},
        "plain-host": {},
    }
    for host, variables in hosts.items():
        (tmp_path / host).mkdir()
        (tmp_path / host / "config.alloy").write_text("before\n", encoding="utf-8")
        variables["fixture_root"] = str(tmp_path / host)
    inventory = tmp_path / "inventory.yml"
    inventory.write_text(yaml.safe_dump({"all": {"hosts": hosts}}), encoding="utf-8")
    play = {
        "hosts": "all",
        "connection": "local",
        "gather_facts": False,
        "vars": {
            "ansible_python_interpreter": sys.executable,
            "host_telemetry_otlp_endpoint": ENDPOINT,
        },
        "pre_tasks": [
            {"ansible.builtin.set_fact": {"system": system, "cacheable": True}}
        ],
        "roles": ["host_telemetry"],
    }
    (tmp_path / "play.yml").write_text(yaml.safe_dump([play]), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "ansible.cli.playbook", "-i", inventory, "play.yml"],
        cwd=tmp_path,
        env=os.environ
        | {"ANSIBLE_CONFIG": str(tmp_path / "ansible.cfg"), "ANSIBLE_NOCOLOR": "1"},
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr

    owned, plain = (tmp_path / host for host in hosts)
    assert (owned / "config.alloy").read_text(encoding="utf-8") == "before\n"
    assert ENDPOINT in (plain / "config.alloy").read_text(encoding="utf-8")
    assert result.stdout.count(MESSAGE) == 1
    assert result.stdout.count("Left /etc") == 1

    calls = (owned / "calls").read_text(encoding="utf-8")
    assert calls == (plain / "calls").read_text(encoding="utf-8")
    written = [json.loads(line)[1]["args"].get("dest") for line in calls.splitlines()]
    assert "/etc/alloy/otel-metrics.yaml" in written
