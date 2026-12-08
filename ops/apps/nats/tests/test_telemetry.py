import os
import re
from pathlib import Path

import jinja2
import yaml

ROLE = next(Path(os.environ["TEST_SRCDIR"]).glob("*/ops/ansible/roles/nats"))
LOG_LINE = "[1234] 2026/12/08 10:00:00.123456 [INF] Server is ready"
VARS = {
    "ansible_managed": "managed",
    "inventory_hostname": "voter-1",
    "nats_user": "nats",
    "nats_log_dir": "/var/log/nats",
    "nats_monitor_port": 8222,
    "nats_exporter_binary": "/usr/local/bin/prometheus-nats-exporter",
    "nats_exporter_port": 7777,
    "nats_scrape_interval": "30s",
    "nats_otlp_endpoint": "http://collector.example:4318",
    "nats_alloy_binary": "/usr/bin/alloy",
    "nats_alloy_config": "/etc/nats/alloy.alloy",
    "nats_alloy_listen": "127.0.0.1:12346",
    "nats_alloy_state_name": "nats-alloy",
    "nats_alloy_state_dir": "/var/lib/nats-alloy",
}


def _render(name: str) -> str:
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(ROLE / "templates"),
        undefined=jinja2.StrictUndefined,
        trim_blocks=True,
        keep_trailing_newline=True,
    )
    return env.get_template(name).render(VARS)


def test_the_exporter_binds_loopback_and_reads_jetstream_and_health() -> None:
    unit = _render("nats-exporter.service.j2")
    (line,) = re.findall(r"^ExecStart=(.*)$", unit, re.MULTILINE)
    args = line.split()
    assert args[0] == "/usr/local/bin/prometheus-nats-exporter"
    assert args[args.index("-addr") + 1] == "127.0.0.1"
    assert {"-healthz", "-jsz=all"} <= set(args)
    assert args[-1] == "http://127.0.0.1:8222"


def test_the_alloy_unit_has_its_own_address_and_a_writable_state_folder() -> None:
    unit = _render("nats-alloy.service.j2")
    assert "User=nats\n" in unit
    assert "--server.http.listen-addr=127.0.0.1:12346 " in unit
    assert "StateDirectory=nats-alloy\n" in unit
    assert "--storage.path=/var/lib/nats-alloy " in unit


def test_the_alloy_config_scrapes_tails_and_names_the_host() -> None:
    config = _render("nats-alloy.alloy.j2")
    assert 'scrape_interval = "30s"' in config
    assert '"__address__" = "127.0.0.1:7777"' in config
    assert '__path__ = "/var/log/nats/nats.log"' in config
    assert 'endpoint = "http://collector.example:4318"' in config
    assert config.count('resource.attributes["service.name"], "nats"') == 2
    assert config.count('resource.attributes["host.name"], "voter-1"') == 2


def test_the_log_expression_parses_a_server_line() -> None:
    (expression,) = re.findall(r"expression = `(.*)`", _render("nats-alloy.alloy.j2"))
    match = re.match(expression, LOG_LINE)
    assert match is not None
    assert match.groupdict() == {
        "time": "2026/12/08 10:00:00.123456",
        "level": "INF",
        "message": "Server is ready",
    }


def test_the_voter_tasks_install_the_telemetry_after_the_service() -> None:
    main = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    assert main[-2]["ansible.builtin.include_tasks"] == "telemetry.yml"
    telemetry = yaml.safe_load((ROLE / "tasks/telemetry.yml").read_text())
    assert [t["name"] for t in telemetry if "notify" in t] == [
        "telemetry | Install the exporter binary",
        "telemetry | Write Alloy's configuration",
        "telemetry | Install the telemetry units",
    ]


def test_the_telemetry_include_needs_a_non_empty_endpoint() -> None:
    main = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    (include,) = [
        t for t in main if t.get("ansible.builtin.include_tasks") == "telemetry.yml"
    ]
    assert include["when"] == "nats_otlp_endpoint | default('') | length > 0"


def test_an_unset_endpoint_warns_instead_of_failing() -> None:
    main = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
    (include,) = [
        t for t in main if t.get("ansible.builtin.include_tasks") == "telemetry.yml"
    ]
    (warning,) = [t for t in main if "ansible.builtin.debug" in t]
    assert main[-1] is warning
    assert warning["when"] == "nats_otlp_endpoint | default('') | length == 0"
    assert "nats_otlp_endpoint" in warning["ansible.builtin.debug"]["msg"]
    assert not any("ansible.builtin.fail" in t for t in main)
    env = jinja2.Environment()
    for unset in ({}, {"nats_otlp_endpoint": ""}):
        assert env.compile_expression(include["when"])(**unset) is False
        assert env.compile_expression(warning["when"])(**unset) is True
    for task, expected in ((include, True), (warning, False)):
        assert env.compile_expression(task["when"])(**VARS) is expected


def test_the_endpoint_spec_says_an_unset_value_skips_telemetry() -> None:
    specs = yaml.safe_load((ROLE / "meta/argument_specs.yml").read_text())
    options = specs["argument_specs"]["main"]["options"]
    endpoint = options["nats_otlp_endpoint"]
    assert endpoint["required"] is False
    assert "default" not in endpoint
    assert "skips" in endpoint["description"]
