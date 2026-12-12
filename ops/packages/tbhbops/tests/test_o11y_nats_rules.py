"""Evaluate the NATS alert rules against synthetic histories with promtool."""

from pathlib import Path

import yaml

from tbhbops.testing.o11y_capacity import CONFIG, check_promtool
lazy from tbhbops.o11y.validate import Document

RULES = yaml.safe_load((CONFIG / "provisioning/alerting/rules.yaml").read_text())
GROUP = next(g for g in RULES["groups"] if g["name"] == "nats")
HEALTH = "gnatsd_healthz_status"
JETSTREAM = "jetstream_server_jetstream_disabled"
OPERATORS = {"gt": ">", "lt": "<"}


def translate(uid: str) -> Document:
    rule = next(r for r in GROUP["rules"] if r["uid"] == uid)
    query, threshold = rule["data"]
    evaluator = threshold["model"]["conditions"][0]["evaluator"]
    operator = OPERATORS[evaluator["type"]]
    return {
        "alert": uid,
        "expr": f"({query['model']['expr']}) {operator} {evaluator['params'][0]}",
        "for": rule["for"],
        "labels": rule["labels"],
    }


def series(metric: str, values: str, **labels: str) -> Document:
    body = ",".join(
        f'{key}="{value}"' for key, value in {"job": "nats", **labels}.items()
    )
    return {"series": f"{metric}{{{body}}}", "values": values}


def voter(host: str, values: str, leader: str = "") -> Document:
    labels = {"host_name": host, "cluster": "c1"}
    if leader:
        labels["meta_leader"] = leader
    return series(JETSTREAM, values, **labels)


def expect(uid: str, time: str, hosts: list[str] | None) -> Document:
    """Expect no alert for None and one alert per host; [""] means no labels."""
    labels = [{} if not h else {"host_name": h} for h in hosts or []]
    return {
        "eval_time": time,
        "alertname": uid,
        "exp_alerts": [
            {"exp_labels": label, "exp_annotations": {}} for label in labels
        ],
    }


def run(tmp_path: Path, tests: list[Document]) -> None:
    rules = [translate("nats-node-down"), translate("nats-quorum-lost")]
    check_promtool(tmp_path, {"tests": tests}, rules=rules)


def test_one_silent_host_pages_by_name_after_five_minutes(tmp_path: Path) -> None:
    run(
        tmp_path,
        [
            {
                "name": "nats-b stops reporting while its peers stay healthy",
                "interval": "30s",
                "input_series": [
                    series(HEALTH, "0x80", host_name="nats-a"),
                    series(HEALTH, "0x20 _x60", host_name="nats-b"),
                    series(HEALTH, "0x80", host_name="nats-c"),
                ],
                "alert_rule_test": [
                    expect("nats-node-down", "8m", None),
                    expect("nats-node-down", "13m", None),
                    expect("nats-node-down", "20m", ["nats-b"]),
                ],
            },
            {
                "name": "a failing health check pages that host only",
                "interval": "30s",
                "input_series": [
                    series(HEALTH, "0x80", host_name="nats-a"),
                    series(HEALTH, "0x80", host_name="nats-b"),
                    series(HEALTH, "0x10 1x70", host_name="nats-c"),
                ],
                "alert_rule_test": [expect("nats-node-down", "20m", ["nats-c"])],
            },
        ],
    )


def test_quorum_follows_the_meta_leader_not_the_health_checks(tmp_path: Path) -> None:
    healthy = [series(HEALTH, "0x80", host_name=h) for h in ("a", "b", "c")]
    run(
        tmp_path,
        [
            {
                "name": "two voters keep a leader while the third catches up",
                "interval": "30s",
                "input_series": [
                    *healthy,
                    voter("a", "0x80", leader="a"),
                    voter("b", "0x80", leader="a"),
                    voter("c", "0x80"),
                ],
                "alert_rule_test": [expect("nats-quorum-lost", "20m", None)],
            },
            {
                "name": "no leader pages although every health check passes",
                "interval": "30s",
                "input_series": [
                    *healthy,
                    voter("a", "0x80"),
                    voter("b", "0x80"),
                    voter("c", "0x80"),
                ],
                "alert_rule_test": [
                    expect("nats-quorum-lost", "4m", None),
                    expect("nats-quorum-lost", "10m", [""]),
                ],
            },
            {
                "name": "a lost leader pages after five minutes",
                "interval": "30s",
                "input_series": [
                    *healthy,
                    voter("a", "0x20 _x60", leader="a"),
                    voter("b", "0x20 _x60", leader="a"),
                    voter("c", "0x20 _x60", leader="a"),
                ],
                "alert_rule_test": [
                    expect("nats-quorum-lost", "8m", None),
                    expect("nats-quorum-lost", "20m", [""]),
                ],
            },
            {
                "name": "samples of 90 seconds or more do not count",
                "interval": "30s",
                "input_series": [
                    voter("a", "0x80", leader="a"),
                    voter("b", "0x20 _x60", leader="a"),
                    voter("c", "0x20 _x60", leader="a"),
                ],
                "alert_rule_test": [expect("nats-quorum-lost", "20m", [""])],
            },
            {
                "name": "a standalone server is not a voter",
                "interval": "30s",
                "input_series": [
                    voter("a", "0x80", leader="a"),
                    series(JETSTREAM, "0x80", host_name="solo", meta_leader="solo"),
                ],
                "alert_rule_test": [expect("nats-quorum-lost", "20m", [""])],
            },
        ],
    )
