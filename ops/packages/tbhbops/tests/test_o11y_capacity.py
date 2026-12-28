"""Check capacity dashboards and alert rules against the live ops config."""

import copy

import pytest
import yaml

from tbhbops.testing.o11y_capacity import (
    AGE,
    CAPACITY_KEYS,
    CONFIG,
    DASHBOARD,
    GROUP,
    PANELS,
    RESET,
    RULES,
    SOURCE,
    UTIL,
    UTIL_FRESH,
    translate,
)
lazy from tbhbops.o11y.validate import Document


def preferred_utilization(lookback: str = "", labels: str = CAPACITY_KEYS) -> str:
    read = UTIL_FRESH
    if lookback:
        read = "last_over_time(" + read + "[" + lookback + "])"
    return (
        "(max by ("
        + labels
        + ") ("
        + read.replace(
            'agent_capacity_freshness=~"fresh|carried"',
            'agent_capacity_freshness="fresh"',
        )
        + ") or max by ("
        + labels
        + ") ("
        + read.replace(
            'agent_capacity_freshness=~"fresh|carried"',
            'agent_capacity_freshness="carried"',
        )
        + "))"
    )


def test_capacity_dashboard_identity() -> None:
    assert DASHBOARD["uid"] == "o11y-agents-capacity"
    assert DASHBOARD["title"] == "Agent capacity"
    assert [p["title"] for p in DASHBOARD["panels"] if p["type"] == "row"] == [
        "Live windows",
        "Projection",
        "Burn",
    ]
    ids = [p["id"] for p in DASHBOARD["panels"]]
    assert ids == [100, 110, 112, 114, 101, 120, 102, 130, 131, 132, 140]
    assert len(ids) == len(set(ids))
    assert any(
        link["type"] == "dashboards"
        and link["tags"] == ["agents"]
        and link["keepTime"]
        and link["includeVars"]
        for link in DASHBOARD["links"]
    )


def test_capacity_five_minute_horizon() -> None:
    for target in [*PANELS[110]["targets"][1:], PANELS[112]["targets"][0]]:
        assert target["instant"] is True
        assert ("[5m]" if target in PANELS[110]["targets"] else "[15m]") in target[
            "expr"
        ]
        assert "[24h]" not in target["expr"]
    for panel in (PANELS[110], PANELS[120]):
        for target in panel["targets"]:
            assert (
                "max by (agent_plan_vendor, agent_plan_window, agent_account)"
                in target["expr"]
            )
            assert 'agent_capacity_freshness="fresh"' in target["expr"]
            assert 'agent_capacity_freshness="carried"' in target["expr"]
    metadata = PANELS[112]
    assert metadata["type"] == metadata["targets"][0]["format"] == "table"
    assert [t["id"] for t in metadata["transformations"]] == [
        "labelsToFields",
        "merge",
        "organize",
    ]
    assert metadata["transformations"][0]["options"]["mode"] == "columns"
    options = metadata["transformations"][2]["options"]
    assert options["renameByName"]["agent_account"] == "Account"
    assert options["renameByName"]["agent_capacity_source"] == "Source"
    assert options["renameByName"]["agent_capacity_freshness"] == "Freshness"
    assert options["excludeByName"]["Value"] is True
    assert PANELS[120]["fieldConfig"]["defaults"]["noValue"] == "unknown"


def test_capacity_six_hour_inventory_join() -> None:
    panel = PANELS[110]
    assert panel["title"] == "Live windows"
    assert panel["type"] == "table"
    assert [t["refId"] for t in panel["targets"]] == ["A", "B", "C", "D"]
    suffix = (
        ', "capacity_key", "|", "agent_plan_vendor", '
        '"agent_plan_window", "agent_account")'
    )
    for target in panel["targets"]:
        assert target["instant"] is True
        assert target["range"] is False
        assert target["format"] == "table"
        assert target["expr"].startswith("label_join(")
        assert target["expr"].endswith(suffix)
    assert (
        panel["targets"][0]["expr"]
        == ("label_join(max by (agent_plan_vendor, agent_plan_window, agent_account) (")
        + preferred_utilization("6h")
        + ")"
        + suffix
    )
    assert 'agent_capacity_freshness="fresh"}[5m])' in panel["targets"][1]["expr"]
    reset = panel["targets"][2]["expr"]
    assert "agent_plan_bucket" in reset
    assert "last_over_time(" + RESET in reset
    assert "last_over_time(" + UTIL in reset
    assert ")) - time()" in reset
    projection = panel["targets"][3]["expr"]
    assert "[3h:5m]) > 0" in projection
    assert "[3h:5m]) == 0" in projection
    assert "[3h:5m]) >= 36" in projection
    assert "[24h:5m]" not in projection
    assert [t["id"] for t in panel["transformations"]] == ["joinByField", "organize"]
    assert panel["transformations"][0]["options"] == {
        "byField": "capacity_key",
        "mode": "outerTabular",
    }
    options = panel["transformations"][1]["options"]
    assert options["excludeByName"]["Value #A"] is True
    assert options["excludeByName"]["capacity_key"] is True
    assert options["renameByName"]["agent_account"] == "Account"
    for key in (
        "agent_plan_vendor",
        "agent_plan_vendor 1",
        "agent_plan_window",
        "agent_plan_window 1",
    ):
        assert not options["excludeByName"].get(key, False)
        assert options["renameByName"][key] == (
            "Vendor" if "vendor" in key else "Window"
        )
    for ref, name in (
        ("B", "Utilization"),
        ("C", "Time to reset"),
        ("D", "Projected at reset"),
    ):
        assert options["renameByName"]["Value #" + ref] == name
    assert "noValue" not in panel["fieldConfig"]["defaults"]
    assert [
        o["matcher"]
        for o in panel["fieldConfig"]["overrides"]
        if {"id": "noValue", "value": "unknown"} in o["properties"]
    ] == [
        {"id": "byName", "options": name}
        for name in ("Utilization", "Time to reset", "Projected at reset")
    ]


def test_capacity_snapshot_age_contract() -> None:
    panel = PANELS[114]
    assert panel["type"] == "stat"
    assert panel["fieldConfig"]["defaults"] == {"unit": "s", "noValue": "unknown"}
    target = panel["targets"][0]
    assert target["instant"] is True
    assert target["range"] is False
    assert target["legendFormat"] == "{{agent_plan_vendor}} / {{agent_account}}"
    assert target["expr"] == (
        "min by (agent_plan_vendor, agent_account) (" + AGE + "{" + SOURCE + "})"
    )
    assert AGE in panel["description"]
    assert "min by (" in panel["description"]
    assert "max by (" not in panel["description"]
    assert DASHBOARD["version"] == 6
    for panel in DASHBOARD["panels"]:
        for target in panel.get("targets", []):
            assert all(label not in target["expr"] for label in ("instance", "job"))
            projected = (panel["id"], target["refId"]) in {(110, "D"), (120, "A")}
            assert ("host_name" in target["expr"]) == (projected or panel["id"] == 132)


def test_capacity_history_contract() -> None:
    panel = PANELS[140]
    assert panel["title"] == "Utilization history by account and window"
    assert panel["type"] == "timeseries"
    assert panel["timeFrom"] == "7d"
    assert panel["targets"] == [
        {
            "refId": "A",
            "datasource": {"type": "prometheus", "uid": "mimir"},
            "expr": (
                "max by (agent_plan_vendor, agent_account, agent_plan_window, "
                "agent_plan_bucket) (" + preferred_utilization() + ")"
            ),
            "legendFormat": (
                "{{agent_plan_vendor}} {{agent_account}} {{agent_plan_window}} "
                "{{agent_plan_bucket}}"
            ),
        }
    ]


def test_capacity_alert_contract() -> None:
    assert [r["title"] for r in GROUP["rules"]] == [
        "AgentPlanWindowWarn",
        "AgentPlanWindowShed",
        "AgentPlanWindowStop",
        "Weekly capacity exhaustion",
        "AgentPlanCaptureStale",
    ]
    for rule in GROUP["rules"]:
        identity = {"agent_plan_vendor", "agent_account"}
        if rule["uid"] != "o11y-capacity-stale":
            identity.add("agent_plan_window")
        expr = rule["data"][0]["model"]["expr"]
        assert all(label in expr for label in identity)
        assert set(rule["labels"]) | identity | {"alertname"} == {
            "alertname",
            "service",
            "severity",
            "env",
            "agent_plan_vendor",
            "agent_plan_window",
            "agent_account",
        }
        values = {
            "used_share": "{{ $values.U.Value }}",
            "reset_time_seconds": "{{ $values.R.Value }}",
            "snapshot_age_seconds": "{{ $values.S.Value }}",
        }
        annotations = dict(rule["annotations"])
        if rule["uid"] == "o11y-capacity-stale":
            # The stale alert tells the operator which account and how to recover.
            text = {k: annotations.pop(k) for k in ("summary", "description")}
            assert "{{ $labels.agent_account }}" in text["summary"]
            description = " ".join(text["description"].split())
            assert (
                "signs in again with the capacity login script for this account, "
                "{{ $labels.agent_account }}" in description
            )
        assert annotations == values
        for node in rule["data"][:-1]:
            assert all(
                label not in node["model"]["expr"]
                for label in ("host_name", "instance", "job")
            )


def test_capacity_queries_pin_source() -> None:
    exprs: list[str] = [
        t["expr"] for panel in DASHBOARD["panels"] for t in panel.get("targets", [])
    ]
    exprs += [n["model"]["expr"] for r in GROUP["rules"] for n in r["data"][:-1]]
    selectors = 0
    for expr in exprs:
        flat: str = " ".join(expr.split())
        for metric in (UTIL, RESET, AGE):
            parts: list[str] = flat.split(metric)[1:]
            for part in parts:
                selectors += 1
                assert part.startswith("{"), flat
                assert SOURCE in part.split("}")[0], flat
    assert selectors > len(exprs)


def test_capacity_codex_burn_total_only() -> None:
    assert (
        'codex_turn_token_usage_sum{token_type="total"}'
        in PANELS[132]["targets"][0]["expr"]
    )


def test_capacity_burn_legends() -> None:
    for identifier in (130, 131):
        target = PANELS[identifier]["targets"][0]
        assert target["legendFormat"] == "fleet total"
        assert target["expr"].startswith("sum(rate(")
    target = PANELS[132]["targets"][0]
    assert target["legendFormat"] == "Codex tokens / {{agent_account}}"
    assert target["expr"].startswith(
        "max by (agent_account) (sum by (host_name, agent_account) (rate("
    )


def test_capacity_inventory_nan_unknown() -> None:
    fallback = (
        "or on (agent_plan_vendor, agent_plan_window, agent_account) (max by "
        "(agent_plan_vendor, agent_plan_window, agent_account) ("
        + preferred_utilization("6h")
        + ") * NaN)"
    )
    assert all(fallback in t["expr"] for t in PANELS[110]["targets"][1:])
    unknown = {"text": "unknown"}
    nan = {"type": "special", "options": {"match": "nan", "result": unknown}}
    # A reset time of 0 makes "reset - now" about -1.8e9 seconds.
    zero_reset = {
        "type": "range",
        "options": {"from": -1e12, "to": -1e9, "result": unknown},
    }
    for override in PANELS[110]["fieldConfig"]["overrides"]:
        extra = (
            [zero_reset] if override["matcher"]["options"] == "Time to reset" else []
        )
        assert {"id": "mappings", "value": [nan, *extra]} in override["properties"]


@pytest.mark.parametrize(
    "mutation",
    [
        "extra",
        "instant",
        "range",
        "empty",
        "condition",
        "reduce",
        "math",
        "expression",
        "compound",
        "evaluator",
    ],
)
def test_capacity_unsupported_graphs(mutation: str) -> None:
    rule = copy.deepcopy(GROUP["rules"][0])
    a, *_, c = rule["data"]
    if mutation == "extra":
        rule["data"].insert(
            1,
            {
                "refId": "B",
                "datasourceUid": "__expr__",
                "model": {"refId": "B", "type": "reduce", "expression": "A"},
            },
        )
    elif mutation == "instant":
        a["model"]["instant"] = False
    elif mutation == "range":
        a["model"]["range"] = True
    elif mutation == "empty":
        a["model"]["expr"] = "   "
    elif mutation == "condition":
        rule["condition"] = "B"
    elif mutation in {"reduce", "math"}:
        c["model"]["type"] = mutation
    elif mutation == "expression":
        c["model"]["expression"] = "B"
    elif mutation == "compound":
        c["model"]["conditions"].append({"evaluator": {}})
    else:
        c["model"]["conditions"][0]["evaluator"]["type"] = "outside_range"
    with pytest.raises(ValueError, match=r"unsupported"):
        translate(rule)


@pytest.mark.parametrize("rule", GROUP["rules"], ids=lambda r: r["uid"])
def test_capacity_query_failure_policy(rule: Document) -> None:
    # Promtool cannot execute Grafana's evaluation-error state machine.
    assert (rule["noDataState"], rule["execErrState"]) == ("OK", "OK")


def test_translate_rule_keys_and_paused() -> None:
    for key, value in (
        ("futureKey", False),
        ("isPaused", True),
        ("keep_firing_for", "1m"),
    ):
        rule = {**GROUP["rules"][0], key: value}
        with pytest.raises(AssertionError):
            translate(rule)
    rule = GROUP["rules"][0]
    assert translate({**rule, "isPaused": False}) == translate(rule)


class TestCapacitySeriesHaveOsUserLabel:
    """The os.user resource attribute reaches capacity series as os_user."""

    def test_alloy_keeps_os_user_resource_attribute(self) -> None:
        config = (CONFIG.parent / "alloy/config.alloy").read_text()
        block = config.split('otelcol.processor.transform "resource" {')[1]
        statement = next(
            line
            for line in block.splitlines()
            if line.lstrip().startswith("statements = [`keep_keys(")
        )
        assert '"host.name", "os.user"]' in statement

    def test_mimir_promotes_os_user_resource_attribute(self) -> None:
        limits = yaml.safe_load((CONFIG.parent / "mimir/config.yaml").read_text())[
            "limits"
        ]
        promoted = limits["promote_otel_resource_attributes"].split(",")
        assert [name.strip() for name in promoted] == ["host.name", "os.user"]


def test_capacity_projection_rules_provisioned() -> None:
    group = next(g for g in RULES["groups"] if g["name"] == "agent-capacity-projection")
    assert (group["folder"], group["interval"], group["orgId"]) == ("o11y", "3m", 1)
    assert [r["uid"] for r in group["rules"]] == [
        "ac-proj-reset-hours",
        "ac-proj-full-3h",
        "ac-proj-full-6h",
        "ac-projection-6h",
    ]
    assert [r["record"]["metric"] for r in group["rules"][:3]] == [
        "agent_capacity:window_hours_to_reset",
        "agent_capacity:window_projected_hours_to_full:3h",
        "agent_capacity:window_projected_hours_to_full:6h",
    ]
    records = [r["record"] for r in group["rules"][:3]]
    assert [rec["targetDatasourceUid"] for rec in records] == ["mimir"] * 3
    assert all("target_datasource_uid" not in rec for rec in records)
