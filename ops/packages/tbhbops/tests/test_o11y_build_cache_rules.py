"""Evaluate the build cache's alert rules against synthetic histories with promtool."""

from pathlib import Path

import pytest
import yaml

from tbhbops.testing.o11y_capacity import CONFIG, check_promtool
lazy from tbhbops.o11y.validate import Document

RULES = yaml.safe_load((CONFIG / "provisioning/alerting/rules.yaml").read_text())
GROUP = next(g for g in RULES["groups"] if g["name"] == "build-cache")
JOB = {"job": "prometheus.scrape.build_cache"}
OPERATORS = {"gt": ">", "lt": "<"}
UP = "up"
FREE = "bazel_cache_disk_free_bytes"
RESERVE = "bazel_cache_disk_reserve_bytes"
ERRORS = 'bazel_cache_errors_total{cause="server"}'


def translate(rule: Document) -> Document:
    query, threshold = rule["data"]
    evaluator = threshold["model"]["conditions"][0]["evaluator"]
    limit = f"{OPERATORS[evaluator['type']]} {evaluator['params'][0]}"
    return {
        "alert": rule["uid"],
        "expr": f"({query['model']['expr']}) {limit}",
        "for": rule["for"],
    }


def named(metric: str) -> str:
    labels = f'job="{JOB["job"]}", instance="build-cache-prd"'
    name, brace, rest = metric.partition("{")
    return f"{name}{{{labels}, {rest}" if brace else f"{name}{{{labels}}}"


@pytest.mark.parametrize(
    ("uid", "series", "alerts"),
    [
        # A sample every 30 seconds, and per time whether the rule alerts.
        ("build-cache-down", {UP: "1x120"}, {"10m": False, "50m": False}),
        ("build-cache-down", {UP: "1x40 0x4 1x80"}, {"23m": False, "30m": False}),
        ("build-cache-down", {UP: "1x40 0x80"}, {"23m": False, "27m": True}),
        ("build-cache-down", {UP: "1x40"}, {"20m": False, "29m": True}),
        ("build-cache-down", {}, {"10m": True}),
        (
            "build-cache-disk-low",
            {FREE: "23e12x40 3e12x80", RESERVE: "2e12x120"},
            {"20m": False, "30m": False, "40m": True},
        ),
        ("build-cache-disk-low", {}, {"50m": False}),
        ("build-cache-errors", {ERRORS: "0x120"}, {"50m": False}),
        # A burst.
        ("build-cache-errors", {ERRORS: "0x40 50x80"}, {"27m": True, "50m": False}),
        # A restart begins again at 0.
        ("build-cache-errors", {ERRORS: "10x40 0x80"}, {"27m": False}),
        # An old count comes back after 22 missed scrapes.
        ("build-cache-errors", {ERRORS: "10x40 _x22 10x80"}, {"41m": False}),
    ],
)
def test_the_build_cache_rules(
    uid: str, series: dict[str, str], alerts: dict[str, bool], tmp_path: Path
) -> None:
    test = {
        "interval": "30s",
        "input_series": [
            {"series": named(metric), "values": values}
            for metric, values in series.items()
        ],
        "alert_rule_test": [
            {
                "eval_time": time,
                "alertname": uid,
                "exp_alerts": [{"exp_labels": JOB}] if alert else [],
            }
            for time, alert in alerts.items()
        ],
    }
    rules = [translate(rule) for rule in GROUP["rules"]]
    check_promtool(tmp_path, {"tests": [test]}, rules=rules)
