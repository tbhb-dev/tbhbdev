"""Check the host telemetry templates: journal labels and host metrics."""

import hashlib
import re
from pathlib import Path

import yaml
from jinja2 import Template

# Mutmut runs this test from a deeper copy under packages/tbhbops/mutants.
TEMPLATE_PATH = Path("ansible/roles/host_telemetry/templates/config.alloy.j2")
TEMPLATE = next(
    path / TEMPLATE_PATH
    for path in Path(__file__).parents
    if (path / TEMPLATE_PATH).is_file()
)


def test_event_gateway_tags_take_precedence_over_docker_unit() -> None:
    config = Template(TEMPLATE.read_text(encoding="utf-8")).render(
        ansible_managed="Ansible managed",
        host_telemetry_otlp_endpoint="http://otlp.example.example.invalid:4318",
    )
    tag_rule = (
        '    source_labels = ["__journal_syslog_identifier"]\n'
        '    regex         = "(event-gateway|event-gateway-gateway|event-gateway-tunnel|tbhbdev-events)"\n'
        '    target_label  = "service_name"\n'
        '    replacement   = "$1"\n'
    )
    assert (
        config.index(r'"(docker|libvirtd|tailscaled)\\.service"')
        < config.index(tag_rule)
        < config.index('action        = "keep"')
    )


ROLE = TEMPLATE.parents[1]
ENDPOINT = "http://otlp.example.example.invalid:4318"
LIVE_EXCLUDE_FS_TYPES = frozenset(
    {
        "debugfs",
        "tracefs",
        "securityfs",
        "bpf",
        "pstore",
        "fusectl",
        "configfs",
        "cgroup",
        "cgroup2",
        "proc",
        "sysfs",
        "devpts",
        "mqueue",
        "hugetlbfs",
        "autofs",
        "binfmt_misc",
        "nsfs",
        "devtmpfs",
        "selinuxfs",
        "rpc_pipefs",
        "efivarfs",
        "ramfs",
        "overlay",
    }
)


def _mapping(value: object) -> dict[str, object]:
    assert isinstance(value, dict)
    raw: dict[object, object] = value
    result: dict[str, object] = {}
    for key, item in raw.items():
        assert isinstance(key, str)
        result[key] = item
    return result


def _strings(value: object) -> list[str]:
    assert isinstance(value, list)
    raw: list[object] = value
    result: list[str] = []
    for item in raw:
        assert isinstance(item, str)
        result.append(item)
    return result


def _mappings(value: object) -> list[dict[str, object]]:
    assert isinstance(value, list)
    raw: list[object] = value
    return [_mapping(item) for item in raw]


def _load(path: Path) -> dict[str, object]:
    data: object = yaml.safe_load(path.read_text(encoding="utf-8"))
    return _mapping(data)


def _render(name: str, **extra: object) -> str:
    variables: dict[str, object] = {
        **_load(ROLE / "defaults/main.yml"),
        "ansible_managed": "Ansible managed",
        "host_telemetry_otlp_endpoint": ENDPOINT,
        **extra,
    }
    template = (ROLE / "templates" / name).read_text(encoding="utf-8")
    rendered: object = Template(
        template, trim_blocks=True, keep_trailing_newline=True
    ).render(**variables)
    assert isinstance(rendered, str)
    return rendered


def _metrics(**extra: object) -> dict[str, object]:
    data: object = yaml.safe_load(_render("otel-metrics.yaml.j2", **extra))
    return _mapping(data)


def test_metrics_pipeline_scrapes_every_family_on_the_interval() -> None:
    config = _metrics()
    receiver = _mapping(_mapping(config["receivers"])["hostmetrics"])
    assert receiver["collection_interval"] == "30s"
    scrapers = _mapping(receiver["scrapers"])
    names: str = " ".join(sorted(scrapers))
    assert names == "cpu disk filesystem load memory network paging processes"
    filesystem = _mapping(scrapers["filesystem"])
    assert filesystem["include_virtual_filesystems"] is True
    pipelines = _mapping(_mapping(config["service"])["pipelines"])
    assert _mapping(pipelines["metrics"])["receivers"] == ["hostmetrics"]


def test_metrics_pipeline_detects_the_host_and_sets_the_class() -> None:
    config = _metrics()
    processors = _mapping(config["processors"])
    detection = _mapping(processors["resourcedetection"])
    assert detection["detectors"] == ["system"]
    system = _mapping(detection["system"])
    assert system["hostname_sources"] == ["os"]
    assert system["resource_attributes"] == {
        "host.id": {"enabled": True},
        "os.type": {"enabled": True},
    }
    attributes = _mappings(_mapping(processors["resource"])["attributes"])
    assert [a["value"] for a in attributes] == ["agent-host"]
    lab = _metrics(host_telemetry_host_class="lab-node")
    lab_resource = _mapping(_mapping(lab["processors"])["resource"])
    assert _mappings(lab_resource["attributes"])[0]["value"] == "lab-node"


def test_metrics_exporter_queues_to_disk_and_retries_forever() -> None:
    config = _metrics()
    exporter = _mapping(_mapping(config["exporters"])["otlphttp"])
    assert exporter["endpoint"] == ENDPOINT
    assert _mapping(exporter["retry_on_failure"])["max_elapsed_time"] == "0s"
    queue = _mapping(exporter["sending_queue"])
    assert queue["enabled"] is True
    storage = queue["storage"]
    assert isinstance(storage, str)
    assert _mapping(config["service"])["extensions"] == [storage]
    directory = _mapping(_mapping(config["extensions"])[storage])["directory"]
    assert isinstance(directory, str)
    assert directory.startswith("/var/lib/alloy/")
    assert directory != "/var/lib/alloy/data/queue"


def test_filesystem_filters_keep_tmp_and_root_and_drop_noise() -> None:
    receiver = _mapping(_mapping(_metrics()["receivers"])["hostmetrics"])
    filesystem = _mapping(_mapping(receiver["scrapers"])["filesystem"])
    assert filesystem["include_virtual_filesystems"] is True
    exclude_mounts = _mapping(filesystem["exclude_mount_points"])
    assert exclude_mounts["match_type"] == "regexp"
    patterns = [re.compile(p) for p in _strings(exclude_mounts["mount_points"])]

    def excluded(mount: str) -> bool:
        return any(p.search(mount) for p in patterns)

    for kept in ("/", "/tmp", "/run", "/boot/efi", "/var/lib/docker", "/srv/data"):
        assert not excluded(kept), kept
    noise = (
        "/proc/sys",
        "/sys/fs/cgroup",
        "/run/user/1000",
        "/dev/shm",
        "/snap/core/1",
    )
    for mount in (*noise, "/var/lib/docker/overlay2/x/merged"):
        assert excluded(mount), mount
    types = _mapping(filesystem["exclude_fs_types"])
    assert types["match_type"] == "strict"
    excluded_types = set(_strings(types["fs_types"]))
    assert not {"tmpfs", "ext4", "xfs", "btrfs"} & excluded_types
    assert excluded_types == LIVE_EXCLUDE_FS_TYPES


def test_metrics_unit_runs_as_alloy_and_hides_no_mount() -> None:
    unit = _render("alloy-otel-metrics.service.j2")
    assert "User=alloy" in unit
    assert "alloy otel" in unit
    assert not re.search(r"ProtectSystem|PrivateTmp|ProtectHome|PrivateMounts", unit)


def test_role_retires_the_hand_made_unit_and_config() -> None:
    tasks = (ROLE / "tasks/main.yml").read_text(encoding="utf-8")
    for path in (
        "/etc/systemd/system/alloy-hostmetrics.service",
        "/etc/alloy/hostmetrics.yaml",
    ):
        assert re.search(rf"path: {re.escape(path)}\n\s+state: absent", tasks), path
    assert re.search(
        r"name: alloy-hostmetrics\n\s+state: stopped\n\s+enabled: false", tasks
    )
    assert "daemon_reload: true" in (ROLE / "handlers/main.yml").read_text(
        encoding="utf-8"
    )


def test_role_declares_the_metrics_variables() -> None:
    spec = (ROLE / "meta/argument_specs.yml").read_text(encoding="utf-8")
    defaults = _load(ROLE / "defaults/main.yml")
    for name in ("interval", "exclude_mount_points", "exclude_fs_types"):
        assert f"host_telemetry_metrics_{name}" in spec
        assert f"host_telemetry_metrics_{name}" in defaults
    assert "host_telemetry_host_class" in spec
    assert defaults["host_telemetry_host_class"] == ""


BASELINE_OTEL_METRICS_SHA256 = (
    "b99768778e7e6e4ca189cc33cf206aae6dcbb73e47a9013d1930cdfad80ace15"
)
TEMPORAL_ROLE = ROLE.parent / "temporal_dev"


def test_temporal_dev_unit_exports_metrics_on_its_own_address() -> None:
    role_vars = _load(TEMPORAL_ROLE / "vars/main.yml")
    port = role_vars["temporal_dev_metrics_port"]
    assert type(port) is int
    assert 1024 <= port <= 65535
    assert port not in {7233, 8233}
    unit = Template(
        (TEMPORAL_ROLE / "templates/temporal-dev.service.j2").read_text(
            encoding="utf-8"
        ),
        trim_blocks=True,
        keep_trailing_newline=True,
    ).render(
        **role_vars,
        ansible_managed="Ansible managed",
        temporal_dev_address={"stdout": "192.0.2.10"},
    )
    exec_line = next(
        line for line in unit.splitlines() if line.startswith("ExecStart=")
    )
    assert "--ip 192.0.2.10" in exec_line
    assert "--port 7233" in exec_line
    assert "--ui-port 8233" in exec_line
    assert f"--metrics-port {port}" in exec_line
    assert "IPAddressDeny=any" in unit
    assert "IPAddressAllow=localhost 192.0.2.10/32" in unit


def test_temporal_scrape_is_off_by_default_and_byte_identical_to_baseline() -> None:
    rendered = _render("otel-metrics.yaml.j2")
    assert hashlib.sha256(rendered.encode("utf-8")).hexdigest() == (
        BASELINE_OTEL_METRICS_SHA256
    )
    assert "temporal" not in rendered


def test_temporal_scrape_configures_prometheus_receiver_and_service_name() -> None:
    config = _metrics(
        host_telemetry_scrape_temporal=True,
        host_telemetry_temporal_metrics_host="192.0.2.10",
    )
    receivers = _mapping(config["receivers"])
    prom = _mapping(receivers["prometheus/temporal"])
    scrapes = _mappings(_mapping(prom["config"])["scrape_configs"])
    assert len(scrapes) == 1
    assert scrapes[0]["job_name"] == "temporal-dev"
    assert scrapes[0]["scrape_interval"] == "30s"
    assert scrapes[0]["static_configs"] == [{"targets": ["192.0.2.10:9233"]}]
    processors = _mapping(config["processors"])
    temporal_attrs = _mappings(_mapping(processors["resource/temporal"])["attributes"])
    assert temporal_attrs == [
        {"key": "service.name", "value": "temporal-dev", "action": "upsert"},
        {"key": "host.class", "value": "agent-host", "action": "upsert"},
    ]
    pipelines = _mapping(_mapping(config["service"])["pipelines"])
    assert _mapping(pipelines["metrics"])["receivers"] == ["hostmetrics"]
    assert _mapping(pipelines["metrics/temporal"]) == {
        "receivers": ["prometheus/temporal"],
        "processors": ["resourcedetection", "resource/temporal", "batch"],
        "exporters": ["otlphttp"],
    }


def test_role_declares_temporal_scrape_variables_and_group_var() -> None:
    spec = (ROLE / "meta/argument_specs.yml").read_text(encoding="utf-8")
    defaults = _load(ROLE / "defaults/main.yml")
    temporal_vars = _load(TEMPORAL_ROLE / "vars/main.yml")
    for name in (
        "host_telemetry_scrape_temporal",
        "host_telemetry_temporal_metrics_host",
        "host_telemetry_temporal_metrics_port",
    ):
        assert name in spec
        assert name in defaults
    assert defaults["host_telemetry_scrape_temporal"] is False
    assert defaults["host_telemetry_temporal_metrics_host"] == ""
    assert (
        defaults["host_telemetry_temporal_metrics_port"]
        == temporal_vars["temporal_dev_metrics_port"]
    )
    group_vars = _load(ROLE.parents[1] / "playbooks/group_vars/temporal_dev.yml")
    assert group_vars["host_telemetry_scrape_temporal"] is True
