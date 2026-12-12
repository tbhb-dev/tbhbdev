"""Static observability checks."""

import json
from pathlib import Path
from typing import Any

import pytest
import yaml

from tbhbops.o11y import validate as v

ALLOY = """prometheus.scrape "test" {
 sample_limit = 10
 label_limit = 40
 body_size_limit = "16MiB"
}
prometheus.remote_write "mimir" {
 endpoint {
  queue_config {
  }
 }
 wal {
 }
}
otelcol.receiver.otlp "self" {
 http {
 }
}
otelcol.exporter.otlphttp "mimir_self" {
 sending_queue {
  sizer = "items"
  queue_size = 20000
 }
}
"""


def test_alloy_valid() -> None:
    assert v.alloy(ALLOY) == []
    assert v.blocks(ALLOY, "prometheus.scrape") == [
        ("test", "\n".join(ALLOY.splitlines()[1:4]) + "\n")
    ]


@pytest.mark.parametrize("key", ["sample_limit", "label_limit", "body_size_limit"])
def test_each_scrape_limit(key: str) -> None:
    assert v.alloy(ALLOY.replace(key, "removed")) == [
        "a scrape lacks a sample, label or body limit"
    ]
    assert v.alloy(
        ALLOY
        + ALLOY.split("prometheus.remote_write", maxsplit=1)[0].replace(key, "removed")
    ) == ["a scrape lacks a sample, label or body limit"]


@pytest.mark.parametrize(
    ("old", "new", "message"),
    [
        ("prometheus.scrape", "other", "a scrape lacks a sample, label or body limit"),
        (
            "prometheus.remote_write",
            "other",
            "expected one remote write with queue_config and wal",
        ),
        (
            "queue_config",
            "other",
            "expected one remote write with queue_config and wal",
        ),
        ("wal {", "other {", "expected one remote write with queue_config and wal"),
        ('"self"', '"other"', "the self receiver is missing or takes gRPC"),
        ("http {", "grpc {", "the self receiver is missing or takes gRPC"),
        ('"mimir_self"', '"other"', "the self exporter queue is not bounded in items"),
        ('"items"', '"bytes"', "the self exporter queue is not bounded in items"),
        ("queue_size", "other", "the self exporter queue is not bounded in items"),
    ],
)
def test_alloy_failures(old: str, new: str, message: str) -> None:
    assert v.alloy(ALLOY.replace(old, new)) == [message]


def test_two_remote_writes() -> None:
    assert v.alloy(ALLOY + 'prometheus.remote_write "second" {\n}\n') == [
        "expected one remote write with queue_config and wal"
    ]


def base() -> v.Document:
    return {
        "services": {
            "alloy": {
                "environment": {"GOMEMLIMIT": "600MiB"},
                "stop_grace_period": "30s",
            }
        }
    }


def test_compose_anchors_and_long_ports() -> None:
    document = yaml.safe_load("""bounds: &bounds
  environment: {GOMEMLIMIT: 600MiB}
  stop_grace_period: 30s
services:
  alloy:
    <<: *bounds
    ports: ["127.0.0.1:4317:4317"]
""")
    assert (
        v.compose(
            document,
            {
                "services": {
                    "tool": {"ports": [{"host_ip": "127.0.0.1", "target": 3000}]}
                }
            },
        )
        == []
    )


@pytest.mark.parametrize(
    "port",
    [
        4320,
        "4320",
        "4320:4320",
        "${BIND}:4320:4320",
        "[::1]:4320:4320",
        {"target": 4320},
        {"host_ip": "${BIND}", "target": "4320"},
    ],
)
def test_bad_ports(port: object) -> None:
    assert v.compose(base(), {"services": {"tool": {"ports": [port]}}}) == [
        "tool: a port is not bound to 127.0.0.1",
        "tool: the self receiver on 4320 is published",
    ]


@pytest.mark.parametrize(
    "port", ["127.0.0.1:4320:4320/tcp", {"host_ip": "127.0.0.1", "target": 4320}]
)
def test_loopback_self_port(port: object) -> None:
    assert v.compose(base(), {"services": {"tool": {"ports": [port]}}}) == [
        "tool: the self receiver on 4320 is published"
    ]


@pytest.mark.parametrize("target", ["4319-4321", "4320-4321", "4319-4320"])
def test_self_port_in_range(target: str) -> None:
    assert v.compose(
        base(), {"services": {"tool": {"ports": ["127.0.0.1:5000-5002:" + target]}}}
    ) == ["tool: the self receiver on 4320 is published"]


@pytest.mark.parametrize("target", ["4318-4319", "4321-4322"])
def test_ranges_away_from_self(target: str) -> None:
    assert (
        v.compose(
            base(), {"services": {"tool": {"ports": ["127.0.0.1:5000-5001:" + target]}}}
        )
        == []
    )


def test_variable_target_refused() -> None:
    assert v.compose(
        base(), {"services": {"tool": {"ports": ["127.0.0.1:5000:${TARGET:-4320}"]}}}
    ) == ["tool: published targets must be literal ports or ranges"]


@pytest.mark.parametrize("ports", [None, {}, "127.0.0.1:3000:3000", 3000])
def test_ports_must_be_list(ports: object) -> None:
    b = base()
    b["services"]["alloy"]["ports"] = ports
    assert v.compose(b, {}) == ["alloy: ports must be a list"]


@pytest.mark.parametrize(
    ("key", "value"), [("ports", []), ("environment", {}), ("network_mode", "bridge")]
)
def test_overlay_protected(key: str, value: object) -> None:
    assert v.compose(base(), {"services": {"alloy": {key: value}}}) == [
        "overlay changes protected settings for alloy"
    ]
    assert v.compose(base(), {"services": {"alloy": {"command": ["run"]}}}) == []


def test_extends_and_network() -> None:
    assert v.compose(
        base() | {"extends": {}},
        {"services": {"tool": {"extends": {}, "network_mode": "host"}}},
    ) == [
        "extends is not supported",
        "tool: extends is not supported",
        "tool: host networking is not supported",
    ]


@pytest.mark.parametrize("env", [{}, {"GOMEMLIMIT": ""}, [], None])
def test_missing_gomemlimit(env: object) -> None:
    b = base()
    b["services"]["alloy"]["environment"] = env
    assert v.compose(b, {}) == ["alloy: the container lacks GOMEMLIMIT"]


def test_missing_grace() -> None:
    b = base()
    del b["services"]["alloy"]["stop_grace_period"]
    assert v.compose(b, {}) == ["alloy: the container lacks stop_grace_period"]
    assert v.compose({}, {}) == [
        "alloy: the container lacks GOMEMLIMIT",
        "alloy: the container lacks stop_grace_period",
    ]


def test_dashboards() -> None:
    good: v.Document = {
        "uid": "test",
        "title": "Test",
        "panels": [
            {
                "id": 1,
                "title": "Panel",
                "type": "timeseries",
                "datasource": {"uid": "mimir"},
            },
            {"id": 2, "type": "row"},
        ],
    }
    text = json.dumps(good)
    assert v.dashboard(text, {"mimir"}) == []
    assert v.dashboards({"nested/a.json": text, "other/b.json": text}, {"mimir"}) == [
        "uid used by more than one dashboard: test"
    ]
    assert v.dashboards({}, set()) == ["no datasource uid found in datasources.yaml"]
    assert v.dashboards({"bad.json": "{"}, {"mimir"}) == [
        "bad.json: does not parse as JSON"
    ]
    assert v.dashboards({"bad.json": "[]", "missing.json": "{}"}, {"mimir"}) == [
        "bad.json: dashboard must be an object",
        "missing.json: no title",
        "missing.json: no uid",
    ]
    assert v.dashboard("{", set()) == ["does not parse as JSON"]
    assert v.dashboard("[]", set()) == ["dashboard must be an object"]
    assert v.dashboard(json.dumps({"uid": 1, "title": ""}), set()) == [
        "no title",
        "no uid",
    ]
    panel = good["panels"][0]
    panel["datasource"] = "mimir"
    good["panels"].append({"id": 1})
    assert v.dashboard(json.dumps(good), {"mimir"}) == sorted(
        [
            'a datasource given as "mimir" rather than by uid',
            "panel Panel names no datasource uid",
            "panel 1 names no datasource uid",
            "panel id 1 is not unique",
        ]
    )
    panel["datasource"] = {}
    assert "datasource uid None does not exist" in v.dashboard(
        json.dumps(good), {"mimir"}
    )
    fixture = Path(__file__).with_name("invalid_dashboard.json").read_text()
    assert v.dashboard(fixture, {"mimir"}) == [
        "datasource uid not-a-datasource does not exist"
    ]


def repo_tree() -> Path:
    return next(
        parent / "o11y"
        for parent in Path(__file__).parents
        if (parent / "o11y/compose.yaml").is_file()
    )


def real_inputs() -> tuple[v.Document, str, v.Document, str, str]:
    root = repo_tree()
    provisioning = root / "config/grafana/provisioning"
    return (
        yaml.safe_load((root / "compose.yaml").read_text()),
        (root / "config/alloy/config.alloy").read_text(),
        json.loads(
            (root / "config/grafana/dashboards/general/stack-health.json").read_text()
        ),
        (provisioning / "alerting/alerting.yaml").read_text(),
        (provisioning / "alerting/rules.yaml").read_text(),
    )


def inline_inputs() -> tuple[v.Document, str, v.Document, str, str]:
    names = ("alloy", "grafana", "loki", "mimir", "rustfs", "tempo")
    services: v.Document = {name: {"mem_limit": "768m"} for name in names}
    services["grafana"].update(
        environment={"GF_SMTP_PASSWORD__FILE": "/run/o11y/alert_smtp_password"},
        volumes=[
            f"${{O11Y_DATA_DIR:?}}/secrets/{secret}:/run/o11y/{secret}:ro"
            for secret in ("alert_discord_webhook_url", "alert_smtp_password")
        ],
    )
    text = "".join(
        f'prometheus.scrape "{name}" {{\n'
        f' targets = [{{"job" = "o11y/{name}"}}]\n'
        " sample_limit = 3000\n}\n"
        for name in names
        if name != "rustfs"
    )
    health: v.Document = {
        "panels": [
            {
                "title": "Resident memory against mem_limit",
                "targets": [
                    {
                        "expr": (
                            f'process_resident_memory_bytes{{job="o11y/{name}"}}'
                            " / 805306368"
                        )
                    }
                    for name in names
                ],
            },
            {
                "title": "Scraped samples against sample_limit",
                "targets": [
                    {
                        "expr": (
                            f'scrape_samples_post_metric_relabeling{{job="o11y/{name}"}}'
                            " / 3000"
                        )
                    }
                    for name in names
                    if name != "rustfs"
                ],
            },
        ]
    }
    return (
        {"services": services},
        text,
        health,
        "url: $__file{/run/o11y/alert_discord_webhook_url}",
        'rustfs_system_process_resident_memory_bytes{job="o11y/rustfs"}) / 805306368\n',
    )


def test_real_tree() -> None:
    root = repo_tree()
    b, text, health, alert, rules = real_inputs()
    known = {
        x["uid"]
        for x in yaml.safe_load(
            (
                root / "config/grafana/provisioning/datasources/datasources.yaml"
            ).read_text()
        )["datasources"]
    }
    files = {
        str(p.relative_to(root / "config/grafana/dashboards")): p.read_text()
        for p in (root / "config/grafana/dashboards").rglob("*.json")
    }
    assert v.alloy(text) == []
    assert v.compose(b, yaml.safe_load((root / "compose.tools.yaml").read_text())) == []
    assert v.dashboards(files, known) == []
    assert v.alignment(b, text, health, alert, rules) == []


def test_nats_dashboard_repeats_a_row_for_every_reporting_host() -> None:
    path = repo_tree() / "config/grafana/dashboards/general/nats.json"
    dashboard = json.loads(path.read_text())
    (host,) = dashboard["templating"]["list"]
    assert host["query"] == (
        'label_values(gnatsd_healthz_status{job="nats"}, host_name)'
    )
    assert host["includeAll"] and host["current"]["value"] == "$__all"
    row, *panels = dashboard["panels"]
    assert (row["type"], row["repeat"], row["collapsed"]) == (
        "row",
        host["name"],
        False,
    )
    queries = {panel["title"]: panel["targets"][0]["expr"] for panel in panels}
    metrics = {
        "Health": "gnatsd_healthz_status",
        "Routes": "gnatsd_varz_routes",
        "Memory": "gnatsd_varz_mem",
        "Stream bytes": "jetstream_stream_total_bytes",
        "Meta leader": "jetstream_server_jetstream_disabled",
    }
    assert queries.keys() == metrics.keys()
    for title, metric in metrics.items():
        assert metric + '{job="nats", host_name=~"$host"}' in queries[title]


def test_alert_policy_fans_out_to_gateway_discord_and_email() -> None:
    compose, _, _, alert, _ = real_inputs()
    provisioned = yaml.safe_load(alert)
    points = {
        point["name"]: point["receivers"] for point in provisioned["contactPoints"]
    }
    assert "event-gateway" in points
    (gateway,) = points["event-gateway"]
    assert gateway["type"] == "webhook"
    assert gateway["settings"] == {
        "url": "$GF_ALERT_GATEWAY_URL/webhooks/grafana",
        "httpMethod": "POST",
        "hmacConfig": {
            "secret": "$GF_ALERT_GATEWAY_SECRET",
            "header": "X-Grafana-Alerting-Signature",
        },
    }
    (policy,) = provisioned["policies"]
    assert policy["routes"] == [
        {"receiver": "event-gateway", "continue": True},
        {"receiver": "o11y"},
    ]
    assert {receiver["type"] for receiver in points["o11y"]} == {"discord", "email"}

    grafana = compose["services"]["grafana"]
    for variable in ("URL", "SECRET"):
        name = f"alert_gateway_{variable.lower()}"
        path = f"/run/o11y/{name}"
        assert grafana["environment"][f"GF_ALERT_GATEWAY_{variable}__FILE"] == path
        assert f"${{O11Y_DATA_DIR:?}}/secrets/{name}:{path}:ro" in grafana["volumes"]


@pytest.fixture(name="metrics_queries_rule")
def load_metrics_queries_rule() -> v.Document:
    path = repo_tree() / "config/grafana/provisioning/alerting/rules.yaml"
    rules = yaml.safe_load(path.read_text())
    return next(
        rule
        for group in rules["groups"]
        for rule in group["rules"]
        if rule["uid"] == "o11y-metrics-queries-failing"
    )


@pytest.mark.parametrize(
    "state", ["execErrState", "noDataState"], ids=["query-error", "no-data"]
)
def test_metrics_queries_failing_alerts_after_ten_minutes(
    metrics_queries_rule: v.Document, state: str
) -> None:
    assert metrics_queries_rule["for"] == "10m"
    assert metrics_queries_rule[state] == "Alerting"


def test_metrics_queries_failing_probe_and_routing(
    metrics_queries_rule: v.Document,
) -> None:
    query, condition = metrics_queries_rule["data"]
    assert query["datasourceUid"] == "mimir"
    assert query["model"]["instant"] is True
    assert query["model"]["expr"] == 'count(up{namespace="o11y"} offset 26h)'
    assert condition["refId"] == metrics_queries_rule["condition"]
    assert condition["model"]["expression"] == query["refId"]
    assert condition["model"]["conditions"] == [
        {"evaluator": {"type": "lt", "params": [1]}}
    ]
    path = repo_tree() / "config/grafana/provisioning/alerting/alerting.yaml"
    routing = yaml.safe_load(path.read_text())
    assert routing["policies"][0]["receiver"] == "o11y"
    assert any(
        point["name"] == "o11y" and point["receivers"]
        for point in routing["contactPoints"]
    )


def test_temporal_dev_down_alert_rule() -> None:
    rules = yaml.safe_load(
        (repo_tree() / "config/grafana/provisioning/alerting/rules.yaml").read_text()
    )
    by_uid = [rule["uid"] for group in rules["groups"] for rule in group["rules"]]
    assert len(by_uid) == len(set(by_uid))
    group = next(g for g in rules["groups"] if g["name"] == "temporal")
    rule = group["rules"][0]
    assert rule["uid"] == "temporal-dev-down"
    assert (rule["for"], rule["noDataState"], rule["labels"]) == ("5m", "Alerting", {})
    query, threshold = rule["data"]
    assert query["datasourceUid"] == "mimir"
    assert 'up{job="temporal-dev"}' in query["model"]["expr"]
    assert "< 90" in query["model"]["expr"]
    assert threshold["model"]["conditions"] == [
        {"evaluator": {"type": "lt", "params": [1]}}
    ]


def temporal_rule(uid: str) -> dict[str, Any]:
    rules = yaml.safe_load(
        (repo_tree() / "config/grafana/provisioning/alerting/rules.yaml").read_text()
    )
    group = next(g for g in rules["groups"] if g["name"] == "temporal")
    return next(rule for rule in group["rules"] if rule["uid"] == uid)


def test_temporal_server_down_rule_watches_the_alloy_scrape() -> None:
    rule = temporal_rule("temporal-server-down")
    query, threshold = rule["data"]
    assert (rule["for"], rule["noDataState"]) == ("5m", "Alerting")
    assert 'up{job="prometheus.scrape.temporal"}' in query["model"]["expr"]
    assert threshold["model"]["conditions"] == [
        {"evaluator": {"type": "lt", "params": [1]}}
    ]


def test_temporal_persistence_latency_rule_uses_p95_over_one_second() -> None:
    rule = temporal_rule("temporal-persistence-latency-high")
    query, threshold = rule["data"]
    expr = " ".join(query["model"]["expr"].split())
    assert rule["for"] == "10m"
    assert "histogram_quantile(0.95" in expr
    assert "persistence_latency_bucket" in expr
    assert threshold["model"]["conditions"] == [
        {"evaluator": {"type": "gt", "params": [1]}}
    ]


def test_temporal_task_backlog_rule_needs_growth_and_no_pollers() -> None:
    rule = temporal_rule("temporal-task-backlog-growing")
    query, threshold = rule["data"]
    expr = " ".join(query["model"]["expr"].split())
    assert rule["for"] == "15m"
    assert "delta(approximate_backlog_count" in expr
    assert "unless" in expr
    for counter in ("poll_success_total", "poll_timeouts_total"):
        selector = f'increase({counter}{{job="prometheus.scrape.temporal"}}[15m]) > 0'
        assert f"unless sum by (taskqueue) ({selector})" in expr
    assert threshold["model"]["conditions"] == [
        {"evaluator": {"type": "gt", "params": [0]}}
    ]


def nats_rule(uid: str) -> dict[str, Any]:
    rules = yaml.safe_load(
        (repo_tree() / "config/grafana/provisioning/alerting/rules.yaml").read_text()
    )
    group = next(g for g in rules["groups"] if g["name"] == "nats")
    return next(rule for rule in group["rules"] if rule["uid"] == uid)


def test_nats_rules_report_a_down_server_and_lost_quorum() -> None:
    down = nats_rule("nats-node-down")
    quorum = nats_rule("nats-quorum-lost")
    for rule, comparison, metric in (
        (down, "gt", "gnatsd_healthz_status"),
        (quorum, "lt", "jetstream_server_jetstream_disabled"),
    ):
        query, threshold = rule["data"]
        expr = " ".join(query["model"]["expr"].split())
        assert (rule["for"], rule["noDataState"]) == ("5m", "Alerting")
        assert f'{metric}{{job="nats"' in expr
        assert "time() - timestamp(" in expr
        assert "< 90" in expr
        assert query["datasourceUid"] == "mimir"
        assert threshold["model"]["conditions"][0]["evaluator"]["type"] == comparison
    assert down["data"][1]["model"]["conditions"][0]["evaluator"]["params"] == [0]
    down_expr = " ".join(down["data"][0]["model"]["expr"].split())
    assert 'last_over_time(gnatsd_healthz_status{job="nats"}[2d])' in down_expr
    assert "unless on (host_name)" in down_expr
    quorum_query, quorum_threshold = quorum["data"]
    assert 'cluster!=""' in " ".join(quorum_query["model"]["expr"].split())
    assert 'meta_leader!=""' in " ".join(quorum_query["model"]["expr"].split())
    assert quorum_threshold["model"]["conditions"][0]["evaluator"]["params"] == [2]
    assert 'gnatsd_healthz_status{job="nats"}' not in " ".join(
        quorum_query["model"]["expr"].split()
    )


def test_removed_gateway_alert_is_deleted_from_provisioned_groups() -> None:
    *_, rules = real_inputs()
    document = yaml.safe_load(rules)
    assert document["deleteRules"] == [
        {"orgId": 1, "uid": "event-gateway-store-unavailable"}
    ]
    assert "event-gateway-store-unavailable" not in {
        rule["uid"] for group in document["groups"] for rule in group["rules"]
    }
    assert all(group["name"] != "event-gateway" for group in document["groups"])


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("768m", 805306368),
        ("1g", 1073741824),
        ("2g", 2147483648),
        ("garbage", 0),
        ("", 0),
    ],
)
def test_memory(value: str, expected: int) -> None:
    assert v.memory_bytes(value) == expected


@pytest.mark.parametrize(
    "change",
    [
        "memory",
        "memory-count",
        "mem-limit",
        "sample",
        "sample-count",
        "sample-block",
        "sample-job",
        "alert",
        "discord-mount",
        "smtp-mount",
        "smtp-env",
        "rule",
        "rustfs-limit",
    ],
)
def test_alignment_failures(change: str) -> None:
    b, text, health, alert, rules = inline_inputs()
    memory = next(
        p for p in health["panels"] if p["title"] == "Resident memory against mem_limit"
    )
    sample = next(
        p
        for p in health["panels"]
        if p["title"] == "Scraped samples against sample_limit"
    )
    if change == "memory":
        memory["targets"][0]["expr"] = "bad"
    if change == "memory-count":
        memory["targets"].pop()
    if change == "mem-limit":
        b["services"]["alloy"]["mem_limit"] = "bad"
    if change == "sample":
        sample["targets"][0]["expr"] = "bad"
    if change == "sample-count":
        sample["targets"].pop()
    if change == "sample-block":
        text = text.replace("sample_limit", "removed")
    if change == "sample-job":
        text = text.replace('"job" =', '"removed" =')
    alert, rules = change_alerts(change, b, alert, rules)
    assert v.alignment(b, text, health, alert, rules)
    assert v.alignment({}, "", {}, "", "") == [
        "memory panel divisors do not match six service mem_limit values",
        "sample panel divisors do not match five scrape sample_limit values",
        "alerting does not read the Discord webhook file",
        "grafana does not mount alert_discord_webhook_url read-only",
        "grafana does not mount alert_smtp_password read-only",
        "grafana does not set GF_SMTP_PASSWORD__FILE",
        "RustFS memory rule divisor does not match mem_limit",
    ]


def change_alerts(
    change: str, b: v.Document, alert: str, rules: str
) -> tuple[str, str]:
    if change == "alert":
        alert = ""
    if change in ("discord-mount", "smtp-mount"):
        secret = (
            "alert_discord_webhook_url"
            if change == "discord-mount"
            else "alert_smtp_password"
        )
        b["services"]["grafana"]["volumes"] = [
            x for x in b["services"]["grafana"]["volumes"] if secret not in x
        ]
    if change == "smtp-env":
        b["services"]["grafana"]["environment"].pop("GF_SMTP_PASSWORD__FILE")
    if change == "rule":
        rules = ""
    if change == "rustfs-limit":
        b["services"]["rustfs"]["mem_limit"] = "bad"
    return alert, rules


def test_dashboard_continues_after_parse_error() -> None:
    text = '{"uid":"duplicate","title":"Title"}'
    assert v.dashboards({"invalid": "{", "one": text, "two": text}, {"mimir"}) == [
        "invalid: does not parse as JSON",
        "uid used by more than one dashboard: duplicate",
    ]


def test_alignment_missing_queries_and_zero_limits() -> None:
    b, text, health, alert, rules = inline_inputs()
    memory = next(
        p for p in health["panels"] if p["title"] == "Resident memory against mem_limit"
    )
    memory["targets"][0].pop("expr")
    assert v.alignment(b, text, health, alert, rules) == [
        "memory panel divisors do not match six service mem_limit values"
    ]
    memory.pop("targets")
    assert v.alignment(b, text, health, alert, rules) == [
        "memory panel divisors do not match six service mem_limit values"
    ]
    for name in ("alloy", "grafana", "loki", "mimir", "rustfs", "tempo"):
        b["services"][name]["mem_limit"] = "0m"
    memory["targets"] = [
        {"expr": f'process_resident_memory_bytes{{job="o11y/{name}"}} / 0'}
        for name in ("alloy", "grafana", "loki", "mimir", "rustfs", "tempo")
    ]
    assert v.alignment(b, text, health, alert, rules) == [
        "memory panel divisors do not match six service mem_limit values",
        "RustFS memory rule divisor does not match mem_limit",
    ]


@pytest.mark.parametrize("filename", ["compose.yaml", "compose.tools.yaml"])
@pytest.mark.parametrize("include", [[], ["other.yaml"], None])
def test_compose_include_refused(filename: str, include: object) -> None:
    documents = {"compose.yaml": base(), "compose.tools.yaml": {}}
    documents[filename]["include"] = include
    assert v.compose(documents["compose.yaml"], documents["compose.tools.yaml"]) == [
        f"{filename}: include is not supported"
    ]


def test_agents_overview_has_trace_searches_per_service() -> None:
    dashboard = json.loads(
        (repo_tree() / "config/grafana/dashboards/agents/overview.json").read_text()
    )
    panels = dashboard["panels"]
    assert len({panel["id"] for panel in panels}) == len(panels)
    traces = [p for p in panels if p["datasource"]["uid"] == "tempo"]
    queries = {
        p["title"]: (p["targets"][0]["query"], p["targets"][0]["limit"], p["gridPos"])
        for p in traces
    }
    assert sorted(queries) == [
        "Recent Antigravity steps",
        "Recent Antigravity traces",
        "Recent Claude Code traces",
        "Recent Codex traces",
    ]
    for title in ("Recent Antigravity traces", "Recent Antigravity steps"):
        agy, agy_limit, _ = queries[title]
        assert (
            agy == '{ resource.service.name = "antigravity" } with (most_recent=true)'
        )
        assert agy_limit == 20
    claude, claude_limit, claude_pos = queries["Recent Claude Code traces"]
    codex, codex_limit, codex_pos = queries["Recent Codex traces"]
    assert 'resource.service.name="claude-code"' in claude
    assert 'resource.service.name="codex_exec"' in codex
    assert claude_limit == codex_limit == 20
    assert (claude_pos["x"], claude_pos["w"]) == (0, 12)
    assert (codex_pos["x"], codex_pos["w"]) == (12, 12)
    assert claude_pos["y"] == codex_pos["y"]


def test_alloy_drops_session_ids_from_metric_datapoints() -> None:
    config = (repo_tree() / "config/alloy/config.alloy").read_text()
    transform = config.split('otelcol.processor.transform "resource" {')[1].split(
        "log_statements"
    )[0]
    assert 'delete_key(attributes, "session.id")' in transform
    assert 'delete_key(attributes, "session_id")' in transform
