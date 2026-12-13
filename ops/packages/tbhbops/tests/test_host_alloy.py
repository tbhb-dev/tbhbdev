"""Check the host Alloy role: the alloy Compose project, its scrape and its signal paths."""

import re
from pathlib import Path
from urllib.parse import urlsplit

import jinja2
import yaml

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
TEMPORAL_COMPOSE = ANSIBLE.parent / "apps" / "temporal" / "compose.yaml"
ROLE = ANSIBLE / "roles" / "host_alloy"
INPUTS = {
    "ansible_managed": "Ansible managed",
    "host_alloy_docker_socket": {"stat": {"gid": 989}},
    "host_alloy_environment": "prd",
    "host_alloy_container_id": 473,
    "host_alloy_memory": "256m",
    "host_alloy_temporal_instance": "temporal-prd",
    "host_alloy_postgres_instance": "postgres-prd",
    "host_alloy_mimir_otlp_endpoint": "https://mimir.example.invalid/otlp",
    "host_alloy_loki_otlp_endpoint": "https://loki.example.invalid/otlp",
    "host_alloy_tempo_otlp_endpoint": "https://tempo.example.invalid",
}


def _render(name: str, **overrides: object) -> str:
    environment = jinja2.Environment(undefined=jinja2.StrictUndefined)
    environment.globals["lookup"] = lambda _plugin, _name: "config"
    environment.filters["hash"] = lambda value, _algorithm: f"sha-{len(value)}"
    template = (ROLE / "templates" / name).read_text(encoding="utf-8")
    return environment.from_string(template).render(**{**INPUTS, **overrides})


def test_project_joins_the_data_networks_without_publishing_a_port() -> None:
    project = yaml.safe_load(_render("compose.yaml.j2"))
    service = project["services"]["alloy"]
    assert project["name"] == "alloy"
    assert service["networks"] == ["temporal", "postgres_default"]
    assert project["networks"]["temporal"] == {"external": True}
    assert project["networks"]["postgres_default"] == {"external": True}
    assert "ports" not in service
    assert "ALLOY_CONFIG_SHA256" in service["environment"]


def test_container_is_hardened() -> None:
    service = yaml.safe_load(_render("compose.yaml.j2"))["services"]["alloy"]
    assert service["cap_drop"] == ["ALL"]
    assert service["user"] == "473:473"
    assert service["mem_limit"] == "256m"
    assert service["cpus"] == 1
    assert service["security_opt"] == ["no-new-privileges:true"]


def test_container_joins_the_group_of_the_docker_socket() -> None:
    service = yaml.safe_load(_render("compose.yaml.j2"))["services"]["alloy"]
    assert service["group_add"] == ["989"]
    assert "/var/run/docker.sock:/var/run/docker.sock:ro" in service["volumes"]


def test_temporal_is_scraped_with_the_production_instance() -> None:
    config = _render("config.alloy.j2")
    assert '"__address__" = "temporal:8000"' in config
    assert '"instance" = "temporal-prd"' in config


def test_dqt_inputs_tag_every_signal_and_scrape_temporal_without_a_port() -> None:
    overrides = {
        "host_alloy_environment": "dqt",
        "host_alloy_temporal_instance": "temporal-dqt",
    }
    config = _render("config.alloy.j2", **overrides)
    assert '"__address__" = "temporal:8000", "instance" = "temporal-dqt"' in config
    service = yaml.safe_load(_render("compose.yaml.j2", **overrides))["services"][
        "alloy"
    ]
    assert service["environment"]["ALLOY_ENVIRONMENT"] == "dqt"
    assert "ports" not in service


def test_postgres_and_pgbouncer_exporters_are_scraped() -> None:
    config = _render("config.alloy.j2")
    assert '"__address__" = "pg-exporter:9187"' in config
    assert '"__address__" = "pgbouncer-exporter:9127"' in config
    assert config.count('"instance" = "postgres-prd"') == 2


def test_scrapes_keep_the_job_names_the_alerts_and_dashboard_select() -> None:
    config = _render("config.alloy.j2")
    for name in ("temporal", "postgres", "pgbouncer"):
        assert f'job_name   = "prometheus.scrape.{name}"' in config
    selectors = set(
        re.findall(
            r'job="(prometheus\.scrape\.[a-z]+)"',
            (
                ANSIBLE.parent
                / "o11y"
                / "config"
                / "grafana"
                / "provisioning"
                / "alerting"
                / "rules.yaml"
            ).read_text(encoding="utf-8"),
        )
    )
    assert selectors == {"prometheus.scrape.temporal"}
    assert f'job_name   = "{next(iter(selectors))}"' in config


def test_log_discovery_drops_the_host_alloy_compose_service() -> None:
    config = _render("config.alloy.j2")
    discovery = re.search(r'discovery\.relabel "logs" \{(.*?)\n\}', config, re.DOTALL)
    assert discovery is not None
    assert "targets = discovery.docker.local.targets" in discovery[1]
    assert re.search(
        r'rule \{\s+source_labels\s*= \["__meta_docker_container_label_com_docker_compose_project", '
        r'"__meta_docker_container_label_com_docker_compose_service"\]\s+'
        r'regex\s*= "alloy;alloy"\s+action\s*= "drop"\s+\}',
        discovery[1],
    )
    assert re.search(
        r'loki\.source\.docker "local" \{[^}]*targets\s*= discovery\.relabel\.logs\.output',
        config,
    )


def test_container_logs_keep_the_compose_labels_and_the_volume_keeps_its_name() -> None:
    config = _render("config.alloy.j2")
    for label, source in (
        ("compose_service", "service"),
        ("compose_project", "project"),
    ):
        assert (
            f'source_labels = ["__meta_docker_container_label_com_docker_compose_{source}"]'
            in config
        )
        assert f'target_label  = "{label}"' in config
    project = yaml.safe_load(_render("compose.yaml.j2"))
    assert "alloy-data:/var/lib/alloy/data" in project["services"]["alloy"]["volumes"]
    assert project["volumes"] == {"alloy-data": None}


def test_otlp_and_container_logs_reach_the_stack_with_the_environment() -> None:
    project = yaml.safe_load(_render("compose.yaml.j2"))
    service = project["services"]["alloy"]
    config = _render("config.alloy.j2")
    assert 'endpoint = "0.0.0.0:4317"' in config
    assert 'endpoint = "0.0.0.0:4318"' in config
    assert 'discovery.docker "local"' in config
    assert 'loki.source.docker "local"' in config
    assert "/var/run/docker.sock:/var/run/docker.sock:ro" in service["volumes"]
    assert service["environment"]["ALLOY_ENVIRONMENT"] == "prd"
    environment = re.search(
        r'otelcol\.processor\.attributes "environment" \{(.*?)\n\}', config, re.DOTALL
    )
    assert environment is not None
    assert 'key    = "environment"' in environment[1]
    batch = re.search(
        r'otelcol\.processor\.batch "default" \{(.*?)\n\}', config, re.DOTALL
    )
    assert batch is not None, "OTLP HTTP exports need a batch processor"
    exporters = set(
        re.findall(r'^otelcol\.exporter\.otlphttp "(\w+)" \{', config, re.MULTILINE)
    )
    exporter_input = r"\botelcol\.exporter\.otlphttp\.(\w+)\.input\b"
    batched = re.findall(exporter_input, batch[1])
    assert set(batched) == exporters, (
        "Every OTLP HTTP exporter needs input from the batch processor"
    )
    assert re.findall(exporter_input, config) == batched, (
        "Every OTLP HTTP exporter input must be wired from the batch processor"
    )
    for signal, backend in (
        ("metrics", "mimir"),
        ("logs", "loki"),
        ("traces", "tempo"),
    ):
        assert re.search(
            rf"{signal}\s*= \[otelcol\.processor\.batch\.default\.input\]",
            environment[1],
        )
        assert re.search(
            rf"{signal}\s*= \[otelcol\.exporter\.otlphttp\.{backend}\.input\]",
            batch[1],
        )
        assert service["environment"][f"ALLOY_{backend.upper()}_OTLP_ENDPOINT"]


def test_play_runs_the_role_on_the_placeholder_group() -> None:
    play = yaml.safe_load((ANSIBLE / "playbooks" / "host-alloy.yml").read_text())[0]
    assert play["hosts"] == "host_alloy"
    assert play["roles"] == ["host_alloy"]


def test_play_proves_alloy_readiness_and_loki_logs() -> None:
    play = yaml.safe_load((ANSIBLE / "playbooks" / "host-alloy.yml").read_text())[0]
    post_tasks = play["post_tasks"]
    assert len(post_tasks) == 1
    proof_block = post_tasks[0]
    assert proof_block["when"] == "not ansible_check_mode"
    tasks = proof_block["block"]
    assert "/-/ready" in " ".join(tasks[0]["ansible.builtin.command"]["argv"])
    assert "host_alloy_loki_query_url" in tasks[1]["vars"]["host_alloy_loki_base"]
    assert (
        "host_alloy_loki_otlp_endpoint" not in tasks[1]["vars"]["host_alloy_loki_base"]
    )
    assert "/loki/api/v1/query_range" in tasks[1]["ansible.builtin.uri"]["url"]
    assert tasks[1]["failed_when"] is False
    assert tasks[1]["ignore_errors"] is True
    assert tasks[1]["retries"] * tasks[1]["delay"] == 120
    assert len(tasks[1]["until"]) == 3
    assert tasks[1]["no_log"] is True
    assert "http_status=" in tasks[2]["ansible.builtin.assert"]["fail_msg"]
    assert "result_count=" in tasks[2]["ansible.builtin.assert"]["fail_msg"]
    assert tasks[3]["ansible.builtin.debug"]["msg"] == (
        "proof: host alloy ok: ready and logs in loki"
    )
    assert "no_log" not in tasks[3]


def test_loki_query_url_has_example_default_and_validation() -> None:
    defaults = yaml.safe_load(
        (ROLE / "defaults" / "main.yml").read_text(encoding="utf-8")
    )
    specs = yaml.safe_load(
        (ROLE / "meta" / "argument_specs.yml").read_text(encoding="utf-8")
    )
    option = specs["argument_specs"]["main"]["options"]["host_alloy_loki_query_url"]
    assert defaults["host_alloy_loki_query_url"] == "https://loki.example.invalid"
    assert option["default"] == "https://loki.example.invalid"
    assert "required" not in option
    tasks_text = (ROLE / "tasks" / "main.yml").read_text(encoding="utf-8")
    assert "host_alloy_loki_query_url is match(" in tasks_text
    assert "host_alloy_loki_query_url | urlsplit('hostname')" in tasks_text


def test_exporter_endpoints_pin_ipv4_and_avoid_container_loopback() -> None:
    config = _render("config.alloy.j2")
    for backend in ("mimir", "loki", "tempo"):
        assert re.search(
            rf'otelcol\.exporter\.otlphttp "{backend}" \{{\s*client \{{\s*endpoint = sys\.env\("ALLOY_{backend.upper()}_OTLP_ENDPOINT"\)',
            config,
        )

    compose = yaml.safe_load(
        _render(
            "compose.yaml.j2",
            host_alloy_extra_hosts={
                "loki.example.invalid": "100.64.0.10",
                "host.docker.internal": "host-gateway",
            },
            host_alloy_container_loki_otlp_endpoint="https://loki.example.invalid/otlp",
            host_alloy_container_mimir_otlp_endpoint="http://host.docker.internal:8080/otlp",
        )
    )
    service = compose["services"]["alloy"]
    assert service["extra_hosts"] == {
        "loki.example.invalid": "100.64.0.10",
        "host.docker.internal": "host-gateway",
    }
    for key in (
        "ALLOY_MIMIR_OTLP_ENDPOINT",
        "ALLOY_LOKI_OTLP_ENDPOINT",
        "ALLOY_TEMPO_OTLP_ENDPOINT",
    ):
        parsed = urlsplit(service["environment"][key])
        assert parsed.scheme in {"http", "https"}
        assert parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
        assert ":" not in (parsed.hostname or "")

    tasks_text = (ROLE / "tasks" / "main.yml").read_text(encoding="utf-8")
    assert "getent, ahostsv4" in tasks_text
    assert "host.docker.internal" in tasks_text
    assert "':' not in" in tasks_text


def test_every_temporal_signal_reaches_the_host_alloy_and_its_backend() -> None:
    temporal = yaml.safe_load(TEMPORAL_COMPOSE.read_text(encoding="utf-8"))
    server = temporal["services"]["temporal"]
    alloy = yaml.safe_load(_render("compose.yaml.j2"))["services"]["alloy"]
    config = _render("config.alloy.j2")
    shared = set(server["networks"]) & set(alloy["networks"])
    assert shared == {"temporal"}

    # V1: the metrics port that Temporal serves is the address Alloy scrapes, and the
    # scrape carries the instance label and the environment into Mimir.
    metrics_port = server["environment"]["PROMETHEUS_ENDPOINT"].rsplit(":", 1)[1]
    assert metrics_port in server["expose"]
    assert (
        f'"__address__" = "temporal:{metrics_port}", "instance" = "temporal-prd"'
        in config
    )
    assert re.search(
        r'prometheus\.scrape "temporal" \{.*?forward_to = \[otelcol\.receiver\.prometheus\.local\.receiver\]',
        config,
        re.DOTALL,
    )
    assert "metrics = [otelcol.exporter.otlphttp.mimir.input]" in config

    # V2: Temporal sends traces over gRPC to the Alloy receiver on the shared network.
    traces = urlsplit(server["environment"]["OTEL_EXPORTER_OTLP_TRACES_ENDPOINT"])
    assert (traces.hostname, traces.port) == ("alloy", 4317)
    assert server["environment"]["OTEL_EXPORTER_OTLP_TRACES_PROTOCOL"] == "grpc"
    assert re.search(r'grpc \{\s*endpoint = "0\.0\.0\.0:4317"', config)
    assert "traces  = [otelcol.processor.attributes.environment.input]" in config
    assert "traces  = [otelcol.exporter.otlphttp.tempo.input]" in config

    # V3: Temporal's container logs reach Loki with the environment attribute.
    assert "loki.process" not in config
    assert "logs    = [otelcol.exporter.otlphttp.loki.input]" in config
    assert alloy["environment"]["ALLOY_ENVIRONMENT"] == "prd"
