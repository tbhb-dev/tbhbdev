"""Verify the safe removal of the retired Temporal smoke worker."""

from pathlib import Path

import yaml

PLAYBOOK = next(
    path / "ansible/playbooks/retire-temporal-worker.yml"
    for path in Path(__file__).parents
    if (path / "ansible/playbooks").is_dir()
)


def test_retirement_stops_the_service_before_removing_its_files() -> None:
    (play,) = yaml.safe_load(PLAYBOOK.read_text(encoding="utf-8"))
    assert play["hosts"] == "temporal_worker"
    assert play["become"] is True

    probe, stop, remove, reload = play["tasks"]
    unit = "/etc/systemd/system/temporal-worker.service"
    assert probe["ansible.builtin.stat"]["path"] == unit
    assert stop["when"] == f"{probe['register']}.stat.exists"
    assert stop["ansible.builtin.systemd_service"] == {
        "name": "temporal-worker.service",
        "enabled": False,
        "state": "stopped",
    }
    assert remove["ansible.builtin.file"] == {"path": "{{ item }}", "state": "absent"}
    assert remove["loop"] == [unit, "/usr/local/bin/tbhbdev-workflow-worker"]
    assert reload["ansible.builtin.systemd_service"] == {"daemon_reload": True}
