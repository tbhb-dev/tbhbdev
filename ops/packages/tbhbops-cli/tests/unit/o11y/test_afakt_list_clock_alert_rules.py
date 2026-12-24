"""Check the provisioned alert rules for afakt's release list clock."""

import re

import pytest
from tbhbops_cli.testing.metrics_fixture import RULES

# The rule, its severity, no-data state, window and threshold.
AFAKT_LIST_CLOCK_RULES = [
    ("afakt-list-clock-fault", "high", "OK", (3300, "[55m]"), ("gt", 2)),
    ("afakt-list-clock-silent", "warning", "Alerting", (3600, "[1h]"), ("lt", 1)),
]


def _rules() -> dict:
    [group] = [g for g in RULES["groups"] if g["name"] == "afakt-list-clock"]
    assert (group["folder"], group["interval"]) == ("o11y", "1m")
    return {rule["uid"]: rule for rule in group["rules"]}


def _expr(uid: str) -> str:
    return _rules()[uid]["data"][0]["model"]["expr"]


@pytest.mark.parametrize(
    ("uid", "severity", "no_data", "window", "threshold"), AFAKT_LIST_CLOCK_RULES
)
def test_afakt_list_clock_alert_rule(
    uid: str,
    severity: str,
    no_data: str,
    window: tuple[int, str],
    threshold: tuple[str, int],
) -> None:
    rule = _rules()[uid]
    assert (rule["for"], rule["noDataState"], rule["execErrState"]) == (
        "0s",
        no_data,
        "KeepLast",
    )
    assert rule["labels"]["severity"] == severity
    assert "notification_settings" not in rule

    query, condition = rule["data"]
    assert query["datasourceUid"] == "loki"
    assert query["relativeTimeRange"] == {"from": window[0], "to": 0}
    assert query["model"]["queryType"] == "instant"
    expr = query["model"]["expr"]
    assert '{service_name="afakt-list-clock"}' in expr
    assert window[1] in expr
    assert condition["refId"] == rule["condition"]
    assert condition["model"]["conditions"] == [
        {"evaluator": {"type": threshold[0], "params": [threshold[1]]}}
    ]


@pytest.mark.parametrize(
    ("line", "fault"),
    [
        ("ERROR: list not renewed: it's 421 minutes old", "list not renewed"),
        ("ERROR: renewal job not started: no token", "renewal job not started"),
        ("ERROR: releases stopped: 0123abcd9 has waited", "releases stopped"),
        ("ERROR: release check failed: no token", "release check failed"),
        ("afakt-list-clock: checked, faults: 1", None),
        ("ERROR: another fault: 1", None),
    ],
)
def test_afakt_list_clock_fault_names_each_fault(line: str, fault: str | None) -> None:
    expr = _expr("afakt-list-clock-fault")
    assert expr.startswith("sum by (host_name, fault) (")
    [keep] = re.findall(r'\|~ "([^"]+)"', expr)
    [name] = re.findall(r'\| regexp "([^"]+)"', expr)
    match = re.search(keep, line) and re.search(name, line)
    assert (match and match["fault"]) == fault
    summary = _rules()["afakt-list-clock-fault"]["annotations"]["summary"]
    assert "{{ $labels.fault }}" in summary


def test_afakt_list_clock_silence_counts_finished_runs() -> None:
    expr = _expr("afakt-list-clock-silent")
    assert '|~ "^afakt-list-clock: checked"' in expr
    assert expr.endswith("or vector(0)")
    labels = _rules()["afakt-list-clock-silent"]["labels"]
    assert labels["host_name"] == "afakt-list-clock"
