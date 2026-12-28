"""Check the Alloy of a storage host: it collects from the build cache, NATS, and Docker, and never gets its socket."""

import re
import subprocess
from itertools import pairwise
from pathlib import Path

import jinja2
import pytest
import yaml

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "host_alloy"
PLAY = ANSIBLE / "playbooks" / "host-alloy-storage.yml"
NATS = ANSIBLE / "roles" / "nats" / "templates" / "nats-alloy.alloy.j2"
CACHE = ANSIBLE.parent / "apps" / "build-cache" / "compose.yaml"
INPUTS = {
    "ansible_managed": "Ansible managed",
    "host_alloy_environment": "prd",
    "host_alloy_container_id": 473,
    "host_alloy_memory": "256m",
    "host_alloy_build_cache_instance": "build-cache-prd",
    "host_alloy_loki_otlp_endpoint": "http://192.0.2.2:4318",
    "host_alloy_mimir_otlp_endpoint": "http://192.0.2.1:4318",
    "host_alloy_nats_log_dir": "/srv/nats/log",
    "host_alloy_storage_nats_log": {"stat": {"gid": 100}},
    "inventory_hostname": "storage-1",
}
# Everything that the service may set. A new key needs a look at what it opens.
SERVICE_KEYS = {
    "cap_drop",
    "command",
    "cpu_shares",
    "environment",
    "group_add",
    "image",
    "logging",
    "mem_limit",
    "networks",
    "ports",
    "read_only",
    "restart",
    "security_opt",
    "tmpfs",
    "user",
    "volumes",
}


def _render(name: str) -> str:
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.globals["lookup"] = lambda _plugin, _name: "config"
    environment.filters["hash"] = lambda value, _algorithm: f"sha-{len(value)}"
    template = ROLE / "templates" / "storage" / f"{name}.j2"
    return environment.from_string(template.read_text(encoding="utf-8")).render(INPUTS)


def test_the_container_gets_no_socket_and_no_host_setting() -> None:
    service = yaml.safe_load(_render("compose.yaml"))["services"]["alloy"]
    assert set(service) == SERVICE_KEYS
    assert service["volumes"] == [
        "./config.alloy:/etc/alloy/config.alloy:ro",
        "alloy-data:/var/lib/alloy/data",
        "/srv/nats/log:/var/log/nats:ro",
    ]
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert service["user"] == "473:473"
    assert service["group_add"] == ["100"]
    for name in ("compose.yaml", "config.alloy"):
        assert "docker.sock" not in _render(name)


def test_only_docker_on_the_host_gets_a_port_and_the_cache_logs_to_it() -> None:
    service = yaml.safe_load(_render("compose.yaml"))["services"]["alloy"]
    assert service["ports"] == ["127.0.0.1:5514:5514/udp"]
    config = _render("config.alloy")
    listener = re.search(r"\tlistener \{\n((?:\t\t.*\n)+)\t\}", config)
    assert listener is not None
    assert dict(re.findall(r'(\w+) += "?([^"\n]+)', listener[1])) == {
        "address": "0.0.0.0:5514",
        "protocol": "udp",
        "use_incoming_timestamp": "true",
    }
    cache = yaml.safe_load(CACHE.read_text(encoding="utf-8"))["services"]["cache"]
    assert cache["logging"] == {
        "driver": "syslog",
        "options": {
            # TCP would keep the cache from starting while Alloy is down.
            "syslog-address": "udp://127.0.0.1:5514",
            "syslog-format": "rfc5424micro",
            "tag": "{{.Name}}",
            "cache-max-size": "50m",
            "cache-max-file": "5",
        },
    }


def test_a_docker_line_gets_the_labels_of_the_other_hosts() -> None:
    config = _render("config.alloy")
    rules = re.findall(r"^\trule \{\n((?:\t\t.*\n)+)\t\}$", config, re.MULTILINE)
    labels = {}
    for rule in rules:
        part = dict(re.findall(r'(\w+) += "([^"]*)"', rule))
        assert '["__syslog_message_app_name"]' in rule
        match = re.fullmatch(part.get("regex", "(.*)"), "build-cache-cache-1")
        assert match is not None
        labels[part["target_label"]] = match[int(part.get("replacement", "$1")[1:])]
    assert labels == {
        "container": "build-cache-cache-1",
        "compose_project": "build-cache",
        "compose_service": "cache",
    }
    # Loki selects by the service's name, and the README names this one.
    name = 'set(resource.attributes["service.name"], attributes["compose_project"])'
    assert name in config


def test_alloy_scrapes_both_services_on_their_networks() -> None:
    cache = yaml.safe_load(CACHE.read_text(encoding="utf-8"))
    project = yaml.safe_load(_render("compose.yaml"))
    assert project["services"]["alloy"]["networks"] == list(project["networks"])
    assert project["networks"] == {
        "build-cache": {"name": f"{cache['name']}_default", "external": True},
        "nats": {"name": "natsnet", "external": True},
    }
    (service,) = cache["services"]
    config = _render("config.alloy")
    assert f'"__address__" = "{service}:9464"' in config
    assert '"instance" = "build-cache-prd"' in config
    assert 'job_name = "prometheus.scrape.build_cache"' in config
    assert '"__address__" = "nats-exporter:7777"' in config
    # The dashboard and the alerts of NATS select this job.
    assert re.search(r'job_name += "nats"', config)
    sources = ANSIBLE.parent / "o11y/config/grafana/provisioning/datasources"
    interval = re.search(
        r"timeInterval: (\w+)", (sources / "datasources.yaml").read_text()
    )
    assert interval is not None
    assert re.findall(r'scrape_interval = "(\w+)"', config) == [interval[1]] * 2


def test_every_part_forwards_to_the_next_one() -> None:
    edges = set()
    for block in re.split(
        r'^(?=[a-z.]+ ")', _render("config.alloy"), flags=re.MULTILINE
    )[1:]:
        kind, name = re.findall(r'^([a-z.]+) "(\w+)"', block)[0]
        targets = re.findall(
            r"(\w+) += \[?([a-z_.]+)\.(?:input|receiver|handler|rules)\b", block
        )
        edges |= {(f"{kind}.{name}", *target) for target in targets}
    prometheus = "otelcol.receiver.prometheus.local"
    shared = ["otelcol.processor.transform.host"]
    shared += ["otelcol.processor.attributes.environment"]
    shared += ["otelcol.processor.batch.default"]
    exporter = "otelcol.exporter.otlphttp."
    queue = ("storage", "otelcol.storage.file.queue")
    docker = "loki.source.syslog.containers"
    labels = "otelcol.processor.transform.containers"
    assert edges == {
        ("prometheus.scrape.build_cache", "forward_to", prometheus),
        ("prometheus.scrape.nats", "forward_to", prometheus),
        (prometheus, "metrics", shared[0]),
        ("loki.source.file.nats", "forward_to", "loki.process.nats"),
        ("loki.process.nats", "forward_to", "otelcol.receiver.loki.nats"),
        ("otelcol.receiver.loki.nats", "logs", shared[0]),
        (docker, "relabel_rules", "loki.relabel.containers"),
        (docker, "forward_to", "otelcol.receiver.loki.containers"),
        ("otelcol.receiver.loki.containers", "logs", labels),
        (labels, "logs", shared[1]),
        *((a, x, b) for a, b in pairwise(shared) for x in ("metrics", "logs")),
        (shared[2], "metrics", f"{exporter}mimir"),
        (shared[2], "logs", f"{exporter}loki"),
        (f"{exporter}mimir", *queue),
        (f"{exporter}loki", *queue),
    }


def test_each_signal_goes_to_its_own_endpoint_and_nothing_else_leaves() -> None:
    config = _render("config.alloy")
    exporters = (
        r'^otelcol\.exporter\.otlphttp "(\w+)" \{\n\tclient \{\n\t\tendpoint = (.*)$'
    )
    assert re.findall(exporters, config, re.MULTILINE) == [
        ("mimir", 'sys.env("ALLOY_MIMIR_OTLP_ENDPOINT")'),
        ("loki", 'sys.env("ALLOY_LOKI_OTLP_ENDPOINT")'),
    ]
    assert config.count("endpoint") == len(re.findall(exporters, config, re.MULTILINE))
    service = yaml.safe_load(_render("compose.yaml"))["services"]["alloy"]
    environment = service["environment"]
    assert environment["ALLOY_MIMIR_OTLP_ENDPOINT"] == "http://192.0.2.1:4318"
    assert environment["ALLOY_LOKI_OTLP_ENDPOINT"] == "http://192.0.2.2:4318"
    # Otherwise Alloy also sends usage statistics to its maker.
    assert "--disable-reporting" in service["command"]


def test_all_get_the_host_label_and_nats_keeps_its_log_format() -> None:
    config = _render("config.alloy")
    host = 'set(resource.attributes["host.name"], "storage-1")'
    assert config.count(host) == len(["metrics", "NATS log", "lines from Docker"])
    stages = re.compile(r"^\tstage\.\w+ \{\n(?:\t\t.*\n)+\t\}$", re.MULTILINE)
    assert stages.findall(config) == stages.findall(NATS.read_text(encoding="utf-8"))
    # Without this, the first start would send the whole log again.
    assert "tail_from_end = true" in config


def test_the_containers_log_has_a_limit() -> None:
    service = yaml.safe_load(_render("compose.yaml"))["services"]["alloy"]
    assert service["logging"] == {
        "driver": "json-file",
        "options": {"max-size": "10m", "max-file": "3"},
    }


def test_the_play_runs_only_the_storage_tasks_and_without_root() -> None:
    (play,) = yaml.safe_load(PLAY.read_text(encoding="utf-8"))
    assert play["hosts"] == "host_alloy_storage"
    assert "roles" not in play
    role = play["tasks"][0]["ansible.builtin.import_role"]
    assert role == {"name": "host_alloy", "tasks_from": "storage"}
    # Ansible checks the inputs only if the entry point has the same name.
    specs = yaml.safe_load((ROLE / "meta" / "argument_specs.yml").read_text())
    assert role["tasks_from"] in specs["argument_specs"]
    tasks = (ROLE / "tasks" / "storage.yml").read_text(encoding="utf-8")
    for text in (PLAY.read_text(encoding="utf-8"), tasks):
        assert "become" not in text
    # The old Alloy goes last, so a failed proof leaves it running.
    proof, removal = play["tasks"][1:]
    assert proof["until"] == f"{proof['register']}.rc == 0"
    assert "failed_when" not in proof
    assert "ignore_errors" not in proof
    removal = removal["ansible.builtin.command"]
    assert removal["argv"][1:] == ["rm", "--force", "nats-alloy"]


SENT = 'otelcol_exporter_sent_metric_points_total{exporter="mimir"} '
ANSWERS = {
    "cache/9464": "bazel_cache_disk_free_bytes 23e12",
    "nats-exporter/7777": 'gnatsd_healthz_status{server_id="x"} 0',
    "log": 'loki_source_file_files_active_total{component_id="x"} 1',
    "docker": 'loki_source_syslog_entries_total{component_id="x"} 1',
    "first": f"{SENT}40",
    "second": f"{SENT}80",
}


@pytest.mark.parametrize(
    ("changed", "passes"),
    [
        ({}, True),
        *(({name: ""}, False) for name in ANSWERS),
        ({"second": ANSWERS["first"]}, False),
        ({"first": f"{SENT}0"}, False),
        ({"log": ANSWERS["log"].replace(" 1", " 0")}, False),
        ({"docker": ANSWERS["docker"].replace(" 1", " 0")}, False),
    ],
)
def test_the_proof_needs_every_answer(
    tmp_path: Path, changed: dict[str, str], passes: bool
) -> None:
    (play,) = yaml.safe_load(PLAY.read_text(encoding="utf-8"))
    script = play["tasks"][1]["ansible.builtin.command"]["argv"][-1]
    request, line, checks = script.split("\n", 2)
    assert request.startswith("metrics() {")
    assert line.startswith("line() {")
    answers = ANSWERS | changed
    for turn in ("first", "second"):
        own = f"{answers['log']}\n{answers[turn]}\n"
        # The line of the proof counts only after it was sent.
        own += f"{answers['docker']}\n" if turn == "second" else ""
        for target in ("cache/9464", "nats-exporter/7777", "127.0.0.1/12345"):
            file = tmp_path / turn / target
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(answers.get(target, own), encoding="utf-8")
    # Files stand in for the network, and the wait turns to the second reading.
    stand_ins = (
        'turn=first; line() { sent=1; }; sleep() { [ -z "$sent" ] || turn=second; }; '
        'metrics() { grep -E "$2" "$turn/$1"; }'
    )
    done = subprocess.run(
        ["/bin/bash", "-c", f"{stand_ins}\n{checks}"], cwd=tmp_path, check=False
    )
    assert (done.returncode == 0) is passes


def test_the_build_cache_alerts_select_the_job_of_this_scrape() -> None:
    rules = ANSIBLE.parent / "o11y/config/grafana/provisioning/alerting/rules.yaml"
    (group,) = [
        group
        for group in yaml.safe_load(rules.read_text(encoding="utf-8"))["groups"]
        if group["name"] == "build-cache"
    ]
    assert {rule["uid"] for rule in group["rules"]} == {
        "build-cache-down",
        "build-cache-disk-low",
        "build-cache-errors",
    }
    for rule in group["rules"]:
        jobs = re.findall(r'job="([^"]+)"', rule["data"][0]["model"]["expr"])
        assert set(jobs) == {"prometheus.scrape.build_cache"}, rule["uid"]
