"""Check the Alloy of a storage host: it scrapes the build cache and never gets the Docker socket."""

import re
from pathlib import Path

import jinja2
import yaml

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "host_alloy"
PLAY = ANSIBLE / "playbooks" / "host-alloy-storage.yml"
CACHE = ANSIBLE.parent / "apps" / "build-cache" / "compose.yaml"
INPUTS = {
    "ansible_managed": "Ansible managed",
    "host_alloy_environment": "prd",
    "host_alloy_container_id": 473,
    "host_alloy_memory": "256m",
    "host_alloy_build_cache_instance": "build-cache-prd",
    "host_alloy_mimir_otlp_endpoint": "http://192.0.2.1:4318",
}
# Everything that the service may set. A new key needs a look at what it opens.
SERVICE_KEYS = {
    "cap_drop",
    "command",
    "cpu_shares",
    "environment",
    "image",
    "logging",
    "mem_limit",
    "networks",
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


def test_the_container_gets_no_socket_no_port_and_no_host_setting() -> None:
    service = yaml.safe_load(_render("compose.yaml"))["services"]["alloy"]
    assert set(service) == SERVICE_KEYS
    assert service["volumes"] == [
        "./config.alloy:/etc/alloy/config.alloy:ro",
        "alloy-data:/var/lib/alloy/data",
    ]
    assert service["read_only"] is True
    assert service["cap_drop"] == ["ALL"]
    assert service["security_opt"] == ["no-new-privileges:true"]
    assert service["user"] == "473:473"
    for name in ("compose.yaml", "config.alloy"):
        assert "docker.sock" not in _render(name)


def test_alloy_scrapes_the_build_cache_on_the_cache_projects_network() -> None:
    cache = yaml.safe_load(CACHE.read_text(encoding="utf-8"))
    project = yaml.safe_load(_render("compose.yaml"))
    assert project["networks"]["build-cache"] == {
        "name": f"{cache['name']}_default",
        "external": True,
    }
    (service,) = cache["services"]
    config = _render("config.alloy")
    assert f'"__address__" = "{service}:9464"' in config
    assert '"instance" = "build-cache-prd"' in config
    assert 'job_name = "prometheus.scrape.build_cache"' in config
    sources = ANSIBLE.parent / "o11y/config/grafana/provisioning/datasources"
    interval = re.search(
        r"timeInterval: (\w+)", (sources / "datasources.yaml").read_text()
    )
    assert interval is not None
    assert f'scrape_interval = "{interval[1]}"' in config


def test_only_metrics_leave_and_only_for_the_metrics_endpoint() -> None:
    config = _render("config.alloy")
    assert set(re.findall(r'^([a-z.]+) "', config, re.MULTILINE)) == {
        "otelcol.exporter.otlphttp",
        "otelcol.processor.attributes",
        "otelcol.processor.batch",
        "otelcol.receiver.prometheus",
        "otelcol.storage.file",
        "prometheus.scrape",
    }
    assert "logs" not in config
    service = yaml.safe_load(_render("compose.yaml"))["services"]["alloy"]
    endpoint = service["environment"]["ALLOY_MIMIR_OTLP_ENDPOINT"]
    assert endpoint == "http://192.0.2.1:4318"
    # Otherwise Alloy also sends usage statistics to its maker.
    assert "--disable-reporting" in service["command"]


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
