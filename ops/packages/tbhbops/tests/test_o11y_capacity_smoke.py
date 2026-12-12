"""Evaluate smoke OTLP histories and fresh-vs-carried preference with promtool."""

import json
from pathlib import Path

import pytest

from tbhbops.o11y import smoke_capacity
from tbhbops.testing.o11y_capacity import (
    AGE,
    GROUP,
    PANELS,
    RESET,
    UTIL,
    UTIL_FRESH,
    assertion,
    check_promtool,
    series,
    translate,
)
lazy from tbhbops.o11y.validate import Document


def smoke_points(metric: Document) -> dict[tuple[tuple[str, str], ...], list[str]]:
    grouped: dict[tuple[tuple[str, str], ...], list[str]] = {}
    for point in metric["gauge"]["dataPoints"]:
        labels = {a["key"]: a["value"]["stringValue"] for a in point["attributes"]}
        samples = grouped.setdefault(tuple(labels.items()), ["_"] * 1441)
        timestamp = int(point["timeUnixNano"]) // 1000000000
        samples[timestamp // 60] = str(point["asDouble"])
    return grouped


def smoke_inputs() -> list[Document]:
    inputs = []
    for resource in smoke_capacity.histories(86400)["resourceMetrics"]:
        host = resource["resource"]["attributes"][1]["value"]["stringValue"]
        for metric in resource["scopeMetrics"][0]["metrics"]:
            if metric["name"] not in {UTIL, RESET, AGE}:
                continue
            inputs.extend(
                series(
                    metric["name"], " ".join(samples), host_name=host, **dict(identity)
                )
                for identity, samples in smoke_points(metric).items()
            )
    return inputs


def smoke_sample(vendor: str, window: str | None) -> Document:
    labels = {"agent_plan_vendor": vendor, "agent_account": "primary"}
    if window:
        labels["agent_plan_window"] = window
    rendered = ",".join(f"{k}={json.dumps(v)}" for k, v in labels.items())
    return {"labels": "{" + rendered + "}", "value": 1}


def test_capacity_smoke_conditions(tmp_path: Path) -> None:
    """Evaluate the smoke's actual OTLP histories against the live rule queries."""
    expected: list[list[tuple[str, str | None]]] = [
        [("anthropic", "5h"), ("anthropic", "7d")],
        [("anthropic", "7d")],
        [],
        [("google", None)],
    ]
    live_rules = [
        rule for rule in GROUP["rules"] if rule["uid"] != "o11y-capacity-exhaustion"
    ]
    checks = [
        {
            "expr": "(" + translate(rule)["expr"] + ") * 0 + 1",
            "eval_time": "24h",
            "exp_samples": [smoke_sample(v, w) for v, w in identities],
        }
        for rule, identities in zip(live_rules, expected, strict=True)
    ]
    projection = PANELS[120]["targets"][0]["expr"]
    checks.append(
        {
            "expr": (
                "((" + projection + ") != bool (" + projection + ")) and on "
                "(agent_plan_vendor, agent_plan_window, agent_account) max by "
                "(agent_plan_vendor, agent_plan_window, agent_account) (last_over_time("
                + UTIL_FRESH[:-1]
                + ',agent_plan_window="5h"}[15m]))'
            ),
            "eval_time": "24h",
            "exp_samples": [
                smoke_sample("anthropic", "5h"),
                smoke_sample("openai", "5h"),
            ],
        }
    )
    exhaustion = next(
        rule for rule in GROUP["rules"] if rule["uid"] == "o11y-capacity-exhaustion"
    )
    check_promtool(
        tmp_path,
        {
            "tests": [
                {
                    "name": "smoke populated conditions use separate stale vendor",
                    "interval": "1m",
                    "input_series": smoke_inputs(),
                    "promql_expr_test": checks,
                },
                {
                    "name": "data gates accept 144 weekly and 36 five-hour points",
                    "interval": "5m",
                    "input_series": [
                        series(UTIL, "0+0.006x143"),
                        series(RESET, "604800x144"),
                        series(
                            UTIL,
                            "0.25+0x35",
                            agent_plan_vendor="openai",
                            agent_plan_window="5h",
                        ),
                        series(AGE, "0x143"),
                        series(
                            AGE,
                            "0x35",
                            agent_plan_vendor="openai",
                            agent_plan_window="5h",
                        ),
                    ],
                    "promql_expr_test": [
                        {
                            "expr": "(" + translate(exhaustion)["expr"] + ") * 0 + 1",
                            "eval_time": "11h55m",
                            "exp_samples": [smoke_sample("anthropic", "7d")],
                        },
                        {
                            "expr": (
                                "(" + projection + ") and on (agent_plan_vendor, "
                                "agent_plan_window, agent_account) max by "
                                "(agent_plan_vendor, agent_plan_window, agent_account) "
                                "(last_over_time("
                                + UTIL_FRESH[:-1]
                                + ',agent_plan_window="5h"}[15m]))'
                            ),
                            "eval_time": "2h55m",
                            "exp_samples": [
                                {
                                    "labels": (
                                        '{agent_plan_vendor="openai",'
                                        'agent_plan_window="5h",'
                                        'agent_account="primary"}'
                                    ),
                                    "value": smoke_capacity.OPENAI_USAGE,
                                }
                            ],
                        },
                    ],
                },
            ],
        },
    )


def prefer_fresh_checks(bucket: str, projection: float) -> list[Document]:
    window_labels = (
        '{agent_plan_vendor="openai",agent_plan_window="7d",'
        'agent_account="codex-primary"'
    )
    checks = [
        {
            "expr": target["expr"],
            "eval_time": "6h",
            "exp_samples": [
                {
                    "labels": window_labels
                    + ',capacity_key="openai|7d|codex-primary"}',
                    "value": value,
                }
            ],
        }
        for target, value in zip(
            PANELS[110]["targets"], (0.82, 0.82, 86400, projection), strict=True
        )
    ]
    checks.extend(
        {
            "expr": PANELS[panel]["targets"][0]["expr"],
            "eval_time": "6h",
            "exp_samples": [
                {
                    "labels": window_labels
                    + (
                        f',agent_plan_bucket="{bucket}"'
                        if bucket and panel == 140
                        else ""
                    )
                    + "}",
                    "value": projection if panel == 120 else 0.82,
                }
            ],
        }
        for panel in (120, 140)
    )
    checks.extend(
        {
            "expr": rule["data"][1]["model"]["expr"],
            "eval_time": "6h",
            "exp_samples": [
                {
                    "labels": (
                        '{agent_plan_vendor="openai",agent_account="codex-primary"}'
                    )
                    if rule["uid"].endswith("stale")
                    else window_labels + "}",
                    "value": 0.82,
                }
            ],
        }
        for rule in GROUP["rules"]
    )
    return checks


@pytest.mark.parametrize("bucket", ["", "weekly"])
@pytest.mark.parametrize("same_host", [True, False], ids=["same-host", "other-host"])
def test_capacity_prefer_fresh(tmp_path: Path, bucket: str, same_host: bool) -> None:
    rules = [translate(rule) for rule in GROUP["rules"]]
    tests = []
    for carried in (0.53, 0.95):
        labels = {
            "agent_plan_vendor": "openai",
            "agent_plan_window": "7d",
            "agent_account": "codex-primary",
        }
        if bucket:
            labels["agent_plan_bucket"] = bucket
        inputs = []
        for freshness, source, value, age in (
            ("fresh", "codex_probe", 0.82, 300),
            ("carried", "codex_rollout", carried, 0),
        ):
            for metric, reading in ((UTIL, value), (AGE, age), (RESET, 108000)):
                inputs.append(
                    series(
                        metric,
                        f"{reading}x360",
                        **labels,
                        agent_capacity_source=source,
                        agent_capacity_freshness=freshness,
                        host_name=(
                            "fixture-a"
                            if same_host or freshness == "fresh"
                            else "fixture-b"
                        ),
                    )
                )
        tests.append(
            {
                "name": f"fresh 0.82 alongside newer carried {carried}",
                "interval": "1m",
                "input_series": inputs,
                "promql_expr_test": prefer_fresh_checks(
                    bucket, 0.82 if same_host else carried
                ),
                "alert_rule_test": [
                    assertion(
                        rule,
                        "6h",
                        firing=[
                            {
                                k: v
                                for k, v in labels.items()
                                if k != "agent_plan_bucket"
                            }
                        ]
                        if rule["alert"].endswith("warn")
                        else False,
                    )
                    for rule in rules
                ],
            }
        )
    # The samples stay one minute apart; assertions only check the state at 6h.
    check_promtool(tmp_path, {"evaluation_interval": "5m", "tests": tests}, rules=rules)
