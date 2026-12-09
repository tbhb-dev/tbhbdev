"""Check the alert for runs that end at their time limit."""

from tbhbops_cli.testing.metrics_fixture import RULES


def _rule() -> dict:
    rules = [
        rule
        for group in RULES["groups"]
        for rule in group["rules"]
        if rule["uid"] == "run-time-limit-end"
    ]
    assert len(rules) == 1
    return rules[0]


def test_time_limit_rule_counts_exit_124_end_lines_in_an_hour() -> None:
    rule = _rule()
    [query] = [entry for entry in rule["data"] if entry["datasourceUid"] == "loki"]
    expr = query["model"]["expr"]
    assert 'tbhb_record="end"' in expr
    assert 'process_exit_code="124"' in expr
    assert "[1h]" in expr
    assert "by (tbhb_run_id)" in expr
    assert query["relativeTimeRange"] == {"from": 3600, "to": 0}
    [condition] = [e for e in rule["data"] if e["refId"] == rule["condition"]]
    assert condition["model"]["conditions"][0]["evaluator"] == {
        "type": "gt",
        "params": [0],
    }
    assert rule["for"] == "0s"


def test_time_limit_rule_does_not_page_on_no_data_or_query_error() -> None:
    rule = _rule()
    assert rule["noDataState"] == "OK"
    assert rule["execErrState"] == "OK"


def test_time_limit_rule_sits_in_the_o11y_folder() -> None:
    [group] = [
        group
        for group in RULES["groups"]
        if any(rule["uid"] == "run-time-limit-end" for rule in group["rules"])
    ]
    assert group["folder"] == "o11y"
