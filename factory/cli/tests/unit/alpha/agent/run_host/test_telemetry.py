"""Test telemetry formatting with explicit run metadata and argv values."""

# gazelle:include_pytest_conftest false

import tomllib

import pytest
from agent_host_example import run_request

from tbhbdev.alpha.agent.model import Harness
from tbhbdev.alpha.agent.run_host import telemetry


@pytest.mark.parametrize("scheme", ["http", "https"])
@pytest.mark.parametrize("suffix", ["", "/"])
def test_otel_config_derives_signal_paths_from_the_base(
    scheme: str, suffix: str
) -> None:
    base = f"{scheme}://otlp.example.net"
    table = tomllib.loads(telemetry.otel_config(base + suffix))["otel"]
    assert table["trace_exporter"]["otlp-http"]["endpoint"] == (f"{base}/v1/traces")
    assert table["metrics_exporter"]["otlp-http"]["endpoint"] == (f"{base}/v1/metrics")


@pytest.mark.parametrize("scheme", ["http", "https"])
def test_resource_attributes_name_host_account_run_and_harness(scheme: str) -> None:
    request = run_request(harness="codex", model="example-model")
    assert telemetry.resource_attributes(
        f"{scheme}://otlp.example.net",
        request,
        host="example-linux",
        run_name="example",
    ) == {
        "OTEL_RESOURCE_ATTRIBUTES": (
            f"host.name=example-linux,tbhb.account={request.account},"
            "tbhb.run.id=example,tbhb.repo=tbhb-dev/example-repo,"
            "tbhb.run.kind=exec,tbhb.harness=codex,tbhb.model=example-model"
        )
    }


def test_resource_attributes_carry_the_launch_attributes() -> None:
    request = run_request(
        attributes={"tbhb.brief.template": "ci-fix", "tbhb.run.loop": "7"}
    )
    value = telemetry.resource_attributes(
        "http://otlp.example.net", request, host="example-linux", run_name="example"
    )["OTEL_RESOURCE_ATTRIBUTES"]
    assert value.endswith(",tbhb.brief.template=ci-fix,tbhb.run.loop=7")
    assert "tbhb.model=" in value


def test_resource_attributes_need_an_endpoint() -> None:
    assert (
        telemetry.resource_attributes(
            None, run_request(), host="example-linux", run_name="example"
        )
        == {}
    )


@pytest.mark.parametrize("suffix", ["", "/"])
def test_claude_export_sends_metrics_and_events_to_the_endpoint(suffix: str) -> None:
    env = telemetry.claude_export("http://otlp.example.net" + suffix, Harness.CLAUDE)
    assert env["CLAUDE_CODE_ENABLE_TELEMETRY"] == "1"
    assert env["OTEL_METRICS_EXPORTER"] == "otlp"
    assert env["OTEL_LOGS_EXPORTER"] == "otlp"
    assert env["OTEL_EXPORTER_OTLP_PROTOCOL"] == "http/protobuf"
    assert env["OTEL_EXPORTER_OTLP_ENDPOINT"] == "http://otlp.example.net"


def test_claude_export_keeps_prompt_text_and_tool_arguments_off() -> None:
    env = telemetry.claude_export("http://otlp.example.net", Harness.CLAUDE)
    assert env["OTEL_LOG_USER_PROMPTS"] == "0"
    assert env["OTEL_LOG_TOOL_DETAILS"] == "0"


@pytest.mark.parametrize(
    ("endpoint", "harness"),
    [
        (None, Harness.CLAUDE),
        ("http://otlp.example.net", Harness.CODEX),
        ("http://otlp.example.net", Harness.AGY),
    ],
)
def test_claude_export_is_only_for_a_claude_run_with_an_endpoint(
    endpoint: str | None, harness: Harness
) -> None:
    assert telemetry.claude_export(endpoint, harness) == {}


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ((), "argv: "),
        (
            ("shell_environment_policy.set.EXAMPLE=one",),
            "argv: shell_environment_policy.set.EXAMPLE=one",
        ),
        (("-c", "shell_environment_policy.set.EXAMPLE=one"), "argv: "),
        (
            ("codex", "shell_environment_policy.set.EXAMPLE=one"),
            "argv: codex shell_environment_policy.set.EXAMPLE=one",
        ),
        (
            (
                "-c",
                "-c",
                "shell_environment_policy.set.EXAMPLE=one",
                "shell_environment_policy.set.EXAMPLE=two",
            ),
            "argv: -c shell_environment_policy.set.EXAMPLE=two",
        ),
    ],
)
def test_argv_log_line_drops_only_environment_override_pairs(
    command: tuple[str, ...], expected: str
) -> None:
    assert telemetry.argv_log_line(command) == expected


def test_argv_log_line_keeps_other_overrides() -> None:
    command = (
        "codex",
        "-c",
        "shell_environment_policy.set.HOME='x y'",
        "-c",
        "model_reasoning_effort='high'",
        "-c",
        "shell_environment_policy.set.PATH='p'",
        "-m",
        "-c",
    )
    assert telemetry.argv_log_line(command) == (
        "argv: codex -c 'model_reasoning_effort='\"'\"'high'\"'\"'' -m -c"
    )


@pytest.mark.parametrize("suffix", ["", "/"])
def test_refusal_endpoint_is_the_plain_endpoint_without_a_trailing_slash(
    suffix: str,
) -> None:
    # The run host merges it for every harness, so a Codex run gets it too.
    assert telemetry.refusal_endpoint("http://otlp.example.net" + suffix) == {
        "TBHB_TELEMETRY_ENDPOINT": "http://otlp.example.net"
    }


def test_refusal_endpoint_needs_an_endpoint() -> None:
    assert telemetry.refusal_endpoint(None) == {}
