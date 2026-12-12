"""Check the alert for CI runs that fall back to every test."""

from tbhbops_cli.testing.metrics_fixture import RULES


def _rule() -> dict:
    rules = [
        rule
        for group in RULES["groups"]
        for rule in group["rules"]
        if rule["uid"] == "ci-target-selection-fallback"
    ]
    assert len(rules) == 1
    return rules[0]


def _threshold(rule: dict) -> float:
    [condition] = [e for e in rule["data"] if e["refId"] == rule["condition"]]
    [check] = condition["model"]["conditions"]
    assert check["evaluator"]["type"] == "gt"
    [limit] = check["evaluator"]["params"]
    return limit


def test_fallback_rule_reads_the_selection_counter_over_24_hours() -> None:
    rule = _rule()
    [query] = [entry for entry in rule["data"] if entry["datasourceUid"] == "mimir"]
    expr = query["model"]["expr"]
    assert 'increase(ci_target_selection_total{mode="fallback"}[24h])' in expr
    assert "increase(ci_target_selection_total[24h])" in expr
    assert query["relativeTimeRange"] == {"from": 86400, "to": 0}
    assert query["model"]["instant"] is True


def test_fallback_rule_fires_on_a_seeded_ratio_of_20_percent() -> None:
    limit = _threshold(_rule())
    seeded = {"fallback": 20, "selected": 80}
    assert seeded["fallback"] / sum(seeded.values()) > limit
    assert 5 / 100 <= limit


def test_fallback_rule_stays_quiet_without_runs_and_sits_in_ci_group() -> None:
    rule = _rule()
    assert rule["noDataState"] == "OK"
    assert rule["execErrState"] == "KeepLast"
    [group] = [g for g in RULES["groups"] if rule in g["rules"]]
    assert group["folder"] == "o11y"
