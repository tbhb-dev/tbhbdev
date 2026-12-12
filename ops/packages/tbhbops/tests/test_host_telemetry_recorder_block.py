"""Check the system-call recorder's log stream in the host telemetry template."""

import hashlib
import re
from pathlib import Path

import yaml
from jinja2 import StrictUndefined, Template, Undefined

# Mutmut runs this test from a deeper copy under packages/tbhbops/mutants.
TEMPLATE_PATH = Path("ansible/roles/host_telemetry/templates/config.alloy.j2")
TEMPLATE = next(
    path / TEMPLATE_PATH
    for path in Path(__file__).parents
    if (path / TEMPLATE_PATH).is_file()
)

BLOCK = (
    "// BEGIN agent-kcall (hotfix, see ops hotfix ledger)\n"
    'loki.source.file "agent_kcall" {\n'
    "  targets = [{\n"
    '    __path__     = "/var/log/agent-kcall/kcall.jsonl",\n'
    "    host         = constants.hostname,\n"
    '    service_name = "agent-kcall",\n'
    '    stream       = "kcall",\n'
    "  }]\n"
    "  forward_to = [otelcol.receiver.loki.default.receiver]\n"
    "}\n"
    "// END agent-kcall\n"
)
BLOCK_SHA256 = "622fb43f520f063c8a8d12d029565b712565bb3b96b02bac11f892681bc6275f"
DEFAULTS = {
    "host_telemetry_recorder_log_path": "/var/log/agent-kcall/kcall.jsonl",
    "host_telemetry_recorder_log_service_name": "agent-kcall",
    "host_telemetry_recorder_log_stream": "kcall",
}


def render(*, strict: bool = False, **variables: object) -> str:
    # Ansible's template module trims block newlines and keeps the final one.
    # Ansible also fails on an undefined variable, which strict mode copies.
    template = Template(
        TEMPLATE.read_text(encoding="utf-8"),
        trim_blocks=True,
        keep_trailing_newline=True,
        undefined=StrictUndefined if strict else Undefined,
    )
    return template.render(
        ansible_managed="Ansible managed",
        host_telemetry_otlp_endpoint="http://otlp.example.example.invalid:4318",
        **{**DEFAULTS, **variables},
    )


def test_recorder_block_is_rendered_byte_for_byte_after_the_exporter() -> None:
    config = render(host_telemetry_recorder_log=True)
    assert hashlib.sha256(BLOCK.encode()).hexdigest() == BLOCK_SHA256
    assert config.endswith("  }\n}\n\n\n" + BLOCK)
    assert config.count("// BEGIN agent-kcall") == 1


def test_recorder_block_is_absent_when_the_switch_is_off() -> None:
    config = render(host_telemetry_recorder_log=False)
    assert "agent_kcall" not in config
    assert "kcall.jsonl" not in config
    assert config.endswith("  }\n}\n")


def test_recorder_block_takes_its_path_and_labels_from_variables() -> None:
    config = render(
        host_telemetry_recorder_log=True,
        host_telemetry_recorder_log_path="/srv/other/events.jsonl",
        host_telemetry_recorder_log_service_name="other-service",
        host_telemetry_recorder_log_stream="events",
    )
    assert '__path__     = "/srv/other/events.jsonl",' in config
    assert 'service_name = "other-service",' in config
    assert 'stream       = "events",' in config
    assert "kcall.jsonl" not in config


def test_bypass_merge_audit_file_is_shipped_with_its_own_job() -> None:
    config = render(host_telemetry_recorder_log=False)
    assert config.count('loki.source.file "bypass_merge" {') == 1
    block = config.split('loki.source.file "bypass_merge" {', 1)[1].split("\n}", 1)[0]
    assert (
        '__path__     = "/home/agent/.local/state/tbhbdev/tbhbdev-state/'
        'bypass-merges.jsonl",'
    ) in block
    assert 'service_name = "bypass-merge",' in block
    assert 'job          = "bypass-merge",' in block
    assert "forward_to = [otelcol.receiver.loki.default.receiver]" in block
    assert (
        '  file_match {\n    enabled     = true\n    sync_period = "10s"\n  }'
    ) in block


def listed_block(config: str, name: str) -> str:
    return config.split(f'loki.source.file "{name}" {{', 1)[1].split("\n}", 1)[0]


def test_two_listed_files_become_two_blocks_with_their_service_names() -> None:
    config = render(
        host_telemetry_recorder_log=False,
        host_telemetry_log_files=[
            {"path": "/var/log/first.log", "service_name": "first-service"},
            {"path": "/var/log/second.log", "service_name": "second-service"},
        ],
    )
    first, second = listed_block(config, "listed_1"), listed_block(config, "listed_2")
    assert '__path__     = "/var/log/first.log",' in first
    assert 'service_name = "first-service",' in first
    assert "host         = constants.hostname," in first
    assert '__path__     = "/var/log/second.log",' in second
    assert 'service_name = "second-service",' in second
    assert "host         = constants.hostname," in second
    assert "forward_to = [otelcol.receiver.loki.default.receiver]" in first
    assert 'loki.process "listed_' not in config
    assert config.count('loki.source.file "listed_') == 2


def test_a_plain_entry_without_a_format_renders_under_strict_undefined() -> None:
    config = render(
        strict=True,
        host_telemetry_recorder_log=False,
        host_telemetry_log_files=[
            {"path": "/var/log/plain.log", "service_name": "plain-service"},
        ],
    )
    assert config.count('loki.source.file "listed_') == 1
    assert "service.namespace" not in config


def test_the_default_list_renders_the_same_as_no_list() -> None:
    assert render(host_telemetry_log_files=[]) == render()
    assert "listed_" not in render(host_telemetry_log_files=[])
    assert "service.namespace" not in render(host_telemetry_log_files=[])


def test_an_otel_json_record_maps_to_time_severity_service_namespace_and_body() -> None:
    config = render(
        host_telemetry_log_files=[
            {
                "path": "/var/log/settings.jsonl",
                "service_name": "fallback",
                "format": "otel-json",
            }
        ],
    )
    assert "forward_to = [loki.process.listed_1.receiver]" in listed_block(
        config, "listed_1"
    )
    process = config.split('loki.process "listed_1" {', 1)[1].split("\n}\n", 1)[0]

    record = {
        "time": "2026-12-11T10:20:30.123456789Z",
        "severity": "ERROR",
        "service_name": "settings-job",
        "namespace": "agent-config",
        "body": "fetch failed",
        "extra": "ignored",
    }
    # Read the JSON stage's expressions the way Alloy does: each extracted
    # name takes the record key its expression names.
    expressions = re.findall(
        r'^\s+(\w+)\s+= "(\w+)",$',
        process.split("stage.json {", 1)[1].split("\n  }", 1)[0],
        re.MULTILINE,
    )
    extracted = {name: record[key] for name, key in expressions}
    assert set(extracted) == {"time", "severity", "service_name", "namespace", "body"}

    timestamp = process.split("stage.timestamp {", 1)[1].split("}", 1)[0]
    assert 'source = "time"' in timestamp
    assert 'format = "RFC3339Nano"' in timestamp
    assert extracted["time"] == record["time"]

    labels = dict(
        re.findall(
            r'^\s+(\w+)\s+= "(\w*)",$',
            process.split("stage.labels {", 1)[1].split("\n  }", 1)[0],
            re.MULTILINE,
        )
    )
    assert {name: extracted[source or name] for name, source in labels.items()} == {
        "severity": "ERROR",
        "service_name": "settings-job",
        "service_namespace": "agent-config",
    }
    assert 'source = "body"' in process.split("stage.output {", 1)[1]
    assert extracted["body"] == "fetch failed"

    # The shared transform moves the labels to their OpenTelemetry fields.
    assert (
        'set(resource.attributes["service.namespace"], attributes["service_namespace"])'
    ) in config
    assert 'set(severity_text, attributes["severity"])' in config


def test_host_pull_log_file_ships_as_host_pull_service() -> None:
    config = render(
        host_telemetry_recorder_log=False,
        host_telemetry_log_files=[
            {
                "path": "/var/log/host-pull/host-pull.jsonl",
                "service_name": "host-pull",
            }
        ],
    )
    block = listed_block(config, "listed_1")
    assert '__path__     = "/var/log/host-pull/host-pull.jsonl",' in block
    assert 'service_name = "host-pull",' in block
    assert "host         = constants.hostname," in block
    assert "forward_to = [otelcol.receiver.loki.default.receiver]" in block


def test_linux_agent_hosts_group_vars_ship_host_pull_log_file() -> None:
    group_vars_path = TEMPLATE.parents[3] / "playbooks/group_vars/linux_agent_hosts.yml"
    group_vars = yaml.safe_load(group_vars_path.read_text(encoding="utf-8"))
    assert {
        "path": "/var/log/host-pull/host-pull.jsonl",
        "service_name": "host-pull",
    } in group_vars["host_telemetry_log_files"]

    config = render(**group_vars)
    assert '__path__     = "/var/log/host-pull/host-pull.jsonl",' in config
    assert 'service_name = "host-pull",' in config
