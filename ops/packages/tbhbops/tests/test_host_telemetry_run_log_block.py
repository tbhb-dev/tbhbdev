"""Check the agent run log source in the host telemetry template."""

from pathlib import Path

from jinja2 import Template

# Mutmut runs this test from a deeper copy under packages/tbhbops/mutants.
TEMPLATE_PATH = Path("ansible/roles/host_telemetry/templates/config.alloy.j2")
TEMPLATE = next(
    path / TEMPLATE_PATH
    for path in Path(__file__).parents
    if (path / TEMPLATE_PATH).is_file()
)
RUNS_DIR = "/home/agent/.local/state/tbhbdev/agent-runs"


def render(**variables: object) -> str:
    template = Template(
        TEMPLATE.read_text(encoding="utf-8"),
        trim_blocks=True,
        keep_trailing_newline=True,
    )
    return template.render(
        ansible_managed="Ansible managed",
        host_telemetry_otlp_endpoint="http://otlp.example.example.invalid:4318",
        host_telemetry_recorder_log=False,
        **{"host_telemetry_run_log_dir": RUNS_DIR, **variables},
    )


def test_every_run_log_in_the_directory_is_read() -> None:
    config = render()
    assert f'__path__     = "{RUNS_DIR}/*.log",' in config
    assert 'service_name = "tbhbdev-run-log",' in config
    assert 'loki.source.file "run_logs"' in config


def test_the_run_name_is_structured_metadata_and_not_a_label() -> None:
    config = render()
    assert 'expression = ".*/(?P<run>[^/]+)\\\\.log$"' in config
    assert "stage.structured_metadata {" in config
    assert 'values = {run = ""}' in config
    assert "stage.labels" not in config
    assert "run          =" not in config


def test_the_run_log_directory_comes_from_the_variable() -> None:
    config = render(host_telemetry_run_log_dir="/srv/runs")
    assert '__path__     = "/srv/runs/*.log",' in config
    assert RUNS_DIR not in config
