"""Capacity dashboard, alert-rule and promtool fixtures shared by the capacity tests."""

import json
import math
import os
import subprocess
from pathlib import Path

import yaml

from tbhbops.o11y.validate import Document

ROOT = next(p for p in Path(__file__).parents if (p / "o11y/compose.yaml").exists())
CONFIG = ROOT / "o11y/config/grafana"
DASHBOARD = json.loads((CONFIG / "dashboards/agents/capacity.json").read_text())
RULES = yaml.safe_load((CONFIG / "provisioning/alerting/rules.yaml").read_text())
GROUP = next(g for g in RULES["groups"] if g["name"] == "agent-capacity")
PANELS = {p["id"]: p for p in DASHBOARD["panels"]}
UTIL = "agent_capacity_window_utilization_ratio"
RESET = "agent_capacity_window_reset_time_seconds"
AGE = "agent_capacity_snapshot_age_seconds"
SOURCE = (
    'agent_capacity_source=~"claude_statusline|claude_transcript|'
    'codex_rollout|codex_probe|agy_statusline"'
)
FRESH = "{" + SOURCE + ',agent_capacity_freshness=~"fresh|carried"}'
UTIL_FRESH = UTIL + FRESH
CAPACITY_KEYS = "agent_plan_vendor, agent_plan_window, agent_account, agent_plan_bucket"


KEYS = {
    "agent_plan_vendor": "anthropic",
    "agent_plan_window": "7d",
    "agent_account": "primary",
}


def check_promtool(
    directory: Path, document: Document, *, rules: list[Document] | None = None
) -> None:
    if rules is not None:
        group = {key: GROUP[key] for key in ("name", "interval")}
        (directory / "rules.yaml").write_text(
            yaml.safe_dump({"groups": [{**group, "rules": rules}]}),
            encoding="utf-8",
        )
        document = {
            "evaluation_interval": group["interval"],
            **document,
            "rule_files": ["rules.yaml"],
        }
    test_file = directory / "tests.yaml"
    test_file.write_text(yaml.safe_dump(document), encoding="utf-8")
    binary = os.environ.get("TBHB_PROMTOOL")
    promtool = Path(os.environ["TEST_SRCDIR"], binary) if binary else "promtool"
    result = subprocess.run(  # nosec B603: pinned promtool, argv only
        [promtool, "test", "rules", test_file],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def translate(rule: Document) -> Document:
    # Grafana metadata and presentation are intentionally omitted; error/no-data
    # behavior is asserted separately because promtool has no equivalent.
    allowed = {
        "uid",
        "title",
        "condition",
        "for",
        "noDataState",
        "execErrState",
        "labels",
        "annotations",
        "data",
        "isPaused",
    }
    assert not set(rule) - allowed, "unsupported capacity rule keys"
    assert not rule.get("isPaused"), "paused capacity rule"
    assert "keep_firing_for" not in rule
    message = "unsupported capacity rule graph"
    nodes = rule["data"]
    if [n["refId"] for n in nodes] != ["A", "U", "R", "S", "C"] or rule[
        "condition"
    ] != "C":
        raise ValueError(message)
    a, *annotations, c = nodes
    assert all(
        n["datasourceUid"] == "mimir"
        and n["model"]["instant"] is True
        and n["model"]["refId"] == n["refId"]
        and n["model"]["expr"].strip()
        for n in annotations
    )
    if not (
        a["refId"] == a["model"]["refId"] == "A"
        and a["datasourceUid"] == "mimir"
        and a["model"]["instant"] is True
        and not a["model"].get("range")
        and isinstance(a["model"]["expr"], str)
        and a["model"]["expr"].strip()
        and c["refId"] == c["model"]["refId"] == "C"
        and c["datasourceUid"] == "__expr__"
        and c["model"]["type"] == "threshold"
        and c["model"]["expression"] == "A"
        and len(c["model"]["conditions"]) == 1
    ):
        raise ValueError(message)
    condition = c["model"]["conditions"][0]
    evaluator = condition["evaluator"]
    operator = {"gte": ">=", "gt": ">"}.get(evaluator["type"])
    params = evaluator["params"]
    if (
        operator is None
        or len(params) != 1
        or type(params[0]) not in {int, float}
        or not math.isfinite(params[0])
        or set(condition) != {"evaluator"}
    ):
        message = "unsupported threshold"
        raise ValueError(message)
    return {
        "alert": rule["uid"],
        "expr": f"({a['model']['expr']}) {operator} {params[0]}",
        "for": rule["for"],
        "labels": rule["labels"],
    }


def series(metric: str, values: str, **labels: str) -> Document:
    labels = {
        **KEYS,
        "host_name": "fixture-a",
        "agent_capacity_source": "claude_statusline",
        "agent_capacity_freshness": "fresh",
        **labels,
    }
    return {
        "series": metric
        + "{"
        + ",".join(f"{k}={json.dumps(v)}" for k, v in labels.items())
        + "}",
        "values": values,
    }


def assertion(rule: Document, time: str, *, firing: bool | list[Document]) -> Document:
    labels = firing if isinstance(firing, list) else [{}] if firing else []
    return {
        "eval_time": time,
        "alertname": rule["alert"],
        "exp_alerts": [
            {"exp_labels": {**KEYS, **rule["labels"], **extra}, "exp_annotations": {}}
            for extra in labels
        ],
    }
