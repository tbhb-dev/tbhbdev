"""Check the provisioned host-pull alert rules in Grafana."""

import pytest
from tbhbops_cli.testing.metrics_fixture import RULES

HOST_PULL_RULES = [
    "host-pull-failed",
    "host-pull-drift",
    "host-pull-missing",
]


def _group() -> dict:
    groups = [group for group in RULES["groups"] if group["name"] == "host-pull"]
    assert len(groups) == 1
    return groups[0]


def test_host_pull_alert_group() -> None:
    group = _group()
    assert group["folder"] == "o11y"
    assert group["interval"] == "1m"
    assert sorted(rule["uid"] for rule in group["rules"]) == sorted(HOST_PULL_RULES)


@pytest.mark.parametrize("uid", HOST_PULL_RULES)
def test_host_pull_alert_rule(uid: str) -> None:
    [rule] = [rule for rule in _group()["rules"] if rule["uid"] == uid]
    assert rule["noDataState"] == "OK"
    assert "notification_settings" not in rule
    assert rule["labels"]["service"] == "host-pull"

    [query] = [entry for entry in rule["data"] if entry["datasourceUid"] == "loki"]
    assert query["model"]["queryType"] == "instant"
    expr = query["model"]["expr"]
    assert '{service_name="host-pull"}' in expr

    [condition] = [
        entry for entry in rule["data"] if entry["refId"] == rule["condition"]
    ]
    assert condition["datasourceUid"] == "__expr__"
    assert condition["model"]["type"] == "threshold"
    assert condition["model"]["conditions"] == [
        {"evaluator": {"type": "gt", "params": [0]}}
    ]

    if uid == "host-pull-failed":
        assert 'ok="false"' in expr
        assert "failed > 0" in expr
    elif uid == "host-pull-drift":
        assert 'drift="true"' in expr
    elif uid == "host-pull-missing":
        assert "[3h]" in expr
        assert "unless" in expr
