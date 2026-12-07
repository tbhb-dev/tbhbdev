"""Check the system-call recorder's log stream in the host telemetry template."""

import hashlib
from pathlib import Path

from jinja2 import Template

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


def render(**variables: object) -> str:
    # Ansible's template module trims block newlines and keeps the final one.
    template = Template(
        TEMPLATE.read_text(encoding="utf-8"),
        trim_blocks=True,
        keep_trailing_newline=True,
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
