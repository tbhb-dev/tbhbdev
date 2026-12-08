"""Tests for tbhbdev.userconfig_model, which does no IO: every input is a value."""

import ast
import inspect

import pytest

from tbhbdev import userconfig_model as model

URL = "https://connect-a.example.ts.net"


def test_the_model_imports_nothing_that_does_io() -> None:
    tree = ast.parse(inspect.getsource(model))
    imported = {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    } | {
        (node.module or "").split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
    }

    assert not imported & {"os", "pathlib", "tomllib"}


def test_issue_settings_come_from_the_given_environment() -> None:
    config = model.parse_issue({"TBHBDEV_ISSUE_WRITER": "github"})

    assert config == model.IssueConfig("github", None)


@pytest.mark.parametrize(
    ("env", "message"),
    [
        (
            {"TBHBDEV_ISSUE_WRITER": "unknown"},
            "TBHBDEV_ISSUE_WRITER must be vault or github",
        ),
        (
            {"TBHBDEV_ISSUE_STORE": " "},
            "TBHBDEV_ISSUE_STORE must be a non-blank path",
        ),
    ],
)
def test_issue_settings_refuse_bad_values(env: dict[str, str], message: str) -> None:
    with pytest.raises(model.ConfigError, match=message):
        model.parse_issue(env)


def test_telemetry_prefers_the_endpoint_and_names_its_source() -> None:
    env = {"OTEL_EXPORTER_OTLP_ENDPOINT": URL, "CLAUDE_CONFIG_DIR": "/claude"}

    config = model.parse_telemetry(env, lambda _: True)

    assert config.endpoint_override is None
    assert config.sources == {"OTEL_EXPORTER_OTLP_ENDPOINT": "environment"}
    assert not config.disabled
    assert config.claude_config_dir == "/claude"


def test_telemetry_refuses_an_endpoint_that_is_not_http() -> None:
    with pytest.raises(model.ConfigError, match="TBHB_TELEMETRY_ENDPOINT must be"):
        model.parse_telemetry(
            {"TBHB_TELEMETRY_ENDPOINT": "ftp://example"}, lambda _: False
        )


def test_a_string_must_be_non_empty() -> None:
    with pytest.raises(model.ConfigError) as caught:
        model.check_string("", "f.toml", "op", "account")

    assert str(caught.value) == "f.toml: [op] account must be a non-empty string"


def test_strings_must_be_a_non_empty_list_of_strings() -> None:
    assert model.check_strings([URL], "f.toml", "connect", "endpoints") == [URL]
    with pytest.raises(model.ConfigError, match="must be a non-empty list"):
        model.check_strings([URL, ""], "f.toml", "connect", "endpoints")


def test_render_sets_the_key_and_keeps_the_other_tables() -> None:
    data: dict[str, object] = {"op": {"account": "a"}}

    text = model.render_toml(data, "connect", "endpoints", [URL], "f.toml")

    assert text == f'[op]\naccount = "a"\n\n[connect]\nendpoints = ["{URL}"]\n'


def test_render_names_the_file_for_a_value_outside_a_table() -> None:
    with pytest.raises(model.ConfigError, match=r"f\.toml: stray must be a table"):
        model.render_toml({"stray": "x"}, "connect", "endpoints", [URL], "f.toml")
