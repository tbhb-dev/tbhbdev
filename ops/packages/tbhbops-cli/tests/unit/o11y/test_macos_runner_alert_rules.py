"""Check the provisioned macOS runner alert rules in Grafana."""

import pytest
from tbhbops_cli.testing.metrics_fixture import RULES

# The rule, its query window in seconds, and the value it must exceed.
MACOS_RUNNER_RULES = [
    ("macos-runner-refusing", 900, 2),
    ("macos-runner-silent", 2700, 0),
]


def _rules() -> dict:
    [group] = [group for group in RULES["groups"] if group["name"] == "macos-runner"]
    assert (group["folder"], group["interval"]) == ("o11y", "1m")
    return {rule["uid"]: rule for rule in group["rules"]}


@pytest.mark.parametrize(("uid", "window", "above"), MACOS_RUNNER_RULES)
def test_macos_runner_alert_rule(uid: str, window: int, above: int) -> None:
    rule = _rules()[uid]
    assert (rule["for"], rule["noDataState"], rule["execErrState"]) == (
        "0s",
        "OK",
        "KeepLast",
    )
    assert "notification_settings" not in rule

    query, condition = rule["data"]
    assert query["datasourceUid"] == "loki"
    assert query["relativeTimeRange"] == {"from": window, "to": 0}
    assert query["model"]["queryType"] == "instant"
    assert '{service_name="macos-runner"}' in query["model"]["expr"]
    assert f"[{window // 60}m]" in query["model"]["expr"]
    assert condition["refId"] == rule["condition"]
    assert condition["model"]["conditions"] == [
        {"evaluator": {"type": "gt", "params": [above]}}
    ]


def test_macos_runner_alerts_carry_the_host_name_the_gateway_needs() -> None:
    rules = _rules()
    [refusing, _] = rules["macos-runner-refusing"]["data"]
    assert refusing["model"]["expr"].startswith("max by (host_name) (")
    assert rules["macos-runner-silent"]["labels"]["host_name"] == "macos-runner"


def test_macos_runner_silence_counts_heartbeats_and_registrations() -> None:
    [query, _] = _rules()["macos-runner-silent"]["data"]
    expr = query["model"]["expr"]
    assert expr.startswith("absent_over_time(")
    assert '|~ "^event=(registered|listening)"' in expr
