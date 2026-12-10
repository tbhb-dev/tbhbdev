"""Check the provisioned host alert group and its query selectors."""

import re

import pytest
from tbhbops_cli.testing.metrics_fixture import RULES

HOST_RULES = [
    "host-fs-space-high",
    "host-fs-inodes-high",
    "host-memory-low",
    "host-load-high",
    "host-metrics-absent",
]

FILESYSTEM_TYPES = "squashfs|iso9660|overlay|9p|drvfs|rootfs|devfs|devicefs|autofs"


def test_host_alert_group() -> None:
    groups = [group for group in RULES["groups"] if group["name"] == "host-basics"]
    assert len(groups) == 1
    [group] = groups
    assert group["folder"] == "o11y"
    assert group["interval"] == "1m"
    assert sorted(rule["uid"] for rule in group["rules"]) == sorted(HOST_RULES)


def check_expression(uid: str, expr: str) -> None:
    if uid in {"host-fs-space-high", "host-fs-inodes-high"}:
        selectors = re.findall(r"\{([^{}]+)\}", expr)
        assert len(selectors) == 2
        for selector in selectors:
            matchers = {matcher.strip() for matcher in selector.split(",")}
            assert f'type!~"{FILESYSTEM_TYPES}"' in matchers
            assert 'mode="rw"' in matchers
    if uid == "host-memory-low":
        available = re.search(r'state=~"([^"]+)"', expr)
        assert available and "inactive" in available[1].split("|")


@pytest.mark.parametrize("uid", HOST_RULES)
def test_host_alert_rule(uid: str) -> None:
    rules = [
        rule
        for group in RULES["groups"]
        if group["name"] == "host-basics"
        for rule in group["rules"]
        if rule["uid"] == uid
    ]
    assert len(rules) == 1, f"{uid} must appear once in host-basics"
    [rule] = rules
    assert rule["for"]
    assert rule["labels"]["severity"] == "warning"

    [query] = [entry for entry in rule["data"] if entry["datasourceUid"] == "mimir"]
    [condition] = [
        entry for entry in rule["data"] if entry["refId"] == rule["condition"]
    ]
    assert condition["datasourceUid"] == "__expr__"
    assert condition["model"]["type"] == "threshold"
    assert condition["model"]["conditions"]

    expr = query["model"]["expr"]
    assert expr
    check_expression(uid, expr)
