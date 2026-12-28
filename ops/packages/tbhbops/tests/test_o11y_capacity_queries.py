"""Evaluate capacity dashboard panel and annotation queries with promtool."""

from pathlib import Path

import pytest

from tbhbops.testing.o11y_capacity import (
    AGE,
    GROUP,
    KEYS,
    PANELS,
    RESET,
    UTIL,
    check_promtool,
    series,
)
lazy from tbhbops.o11y.validate import Document


def capacity_target_check(
    case: tuple[str, str, str, float, str],
    target: Document,
) -> Document:
    name, vendor, window, value, time = case
    expr = target["expr"]
    nan = name == "inventory only" or target["refId"] in {"C", "D"}
    labels = (
        f'{{agent_plan_vendor="{vendor}",agent_plan_window="{window}",'
        f'agent_account="primary",capacity_key="{vendor}|{window}|primary"}}'
    )
    return {
        "expr": f"({expr}) != bool ({expr})" if nan else expr,
        "eval_time": time,
        "exp_samples": [{"labels": labels, "value": 1 if nan else value}],
    }


def test_capacity_targets_nan_and_missing_reset(tmp_path: Path) -> None:
    tests = []
    for case in (
        ("inventory only", "anthropic", "other", 0, "20m"),
        ("missing reset", "openai", "5h", 0.25, "1m"),
    ):
        name, vendor, window, value, _ = case
        checks = [
            capacity_target_check(case, target) for target in PANELS[110]["targets"][1:]
        ]
        tests.append(
            {
                "name": name,
                "interval": "1m",
                "input_series": [
                    {
                        "series": UTIL
                        + '{agent_plan_vendor="'
                        + vendor
                        + '",agent_plan_window="'
                        + window
                        + (
                            '",agent_capacity_source="codex_rollout",'
                            'agent_account="primary",agent_capacity_freshness="fresh"}'
                        ),
                        "values": str(value),
                    },
                    {
                        "series": AGE
                        + '{agent_plan_vendor="'
                        + vendor
                        + '",agent_plan_window="'
                        + window
                        + (
                            '",agent_capacity_source="codex_rollout",'
                            'agent_account="primary",agent_capacity_freshness="fresh"}'
                        ),
                        "values": "0",
                    },
                ],
                "promql_expr_test": checks,
            }
        )
    age = PANELS[114]["targets"][0]["expr"]
    tests.append(
        {
            "name": "source observation age retains accounts and shows the freshest host",
            "interval": "1m",
            "input_series": [
                series(AGE, "60 stale"),
                series(AGE, "120 stale", host_name="fixture-b"),
                series(AGE, "30 stale", agent_account="secondary"),
            ],
            "promql_expr_test": [
                {
                    "expr": age,
                    "eval_time": "0m",
                    "exp_samples": [
                        {
                            "labels": (
                                '{agent_plan_vendor="anthropic",agent_account="primary"}'
                            ),
                            "value": 60,
                        },
                        {
                            "labels": (
                                '{agent_plan_vendor="anthropic",agent_account="secondary"}'
                            ),
                            "value": 30,
                        },
                    ],
                },
                {"expr": age, "eval_time": "1m", "exp_samples": []},
            ],
        }
    )
    tests.append(
        {
            "name": "source observation age shows the freshest source per vendor",
            "interval": "1m",
            "input_series": [
                series(
                    AGE,
                    "6129x5",
                    agent_plan_vendor="openai",
                    agent_capacity_source="codex_rollout",
                ),
                series(
                    AGE,
                    "224x5",
                    agent_plan_vendor="openai",
                    agent_capacity_source="codex_probe",
                ),
                series(
                    AGE,
                    "6129x5",
                    agent_plan_vendor="google",
                    agent_capacity_source="agy_statusline",
                ),
                series(
                    AGE,
                    "7000x5",
                    agent_plan_vendor="google",
                    agent_capacity_source="claude_transcript",
                ),
            ],
            "promql_expr_test": [
                {
                    "expr": age,
                    "eval_time": "0m",
                    "exp_samples": [
                        {
                            "labels": (
                                '{agent_plan_vendor="google",agent_account="primary"}'
                            ),
                            "value": 6129,
                        },
                        {
                            "labels": (
                                '{agent_plan_vendor="openai",agent_account="primary"}'
                            ),
                            "value": 224,
                        },
                    ],
                }
            ],
        }
    )
    # All annotation queries are evaluated independently of Grafana's threshold.
    rule = GROUP["rules"][0]
    tests.append(
        {
            "name": "numeric annotations retain vendor window identity",
            "interval": "1m",
            "input_series": [
                series(UTIL, "0.5 stale"),
                series(UTIL, "0.9x60", agent_capacity_freshness="carried"),
                series(RESET, "86400x60", agent_capacity_freshness="carried"),
            ],
            "promql_expr_test": [
                {
                    "expr": node["model"]["expr"],
                    "eval_time": "40m",
                    "exp_samples": [
                        {
                            "labels": (
                                '{agent_plan_vendor="anthropic",agent_plan_window="7d",agent_account="primary"}'
                            ),
                            "value": value,
                        }
                    ],
                }
                for node, value in zip(
                    rule["data"][1:4], (0.9, 86400, 2400), strict=True
                )
            ],
        }
    )
    tests.append(
        {
            "name": "missing reset and fresh history use numeric annotation sentinels",
            "interval": "1m",
            "input_series": [
                series(UTIL, "0.9x60", agent_capacity_freshness="carried")
            ],
            "promql_expr_test": [
                {
                    "expr": node["model"]["expr"],
                    "eval_time": "40m",
                    "exp_samples": [
                        {
                            "labels": (
                                '{agent_plan_vendor="anthropic",agent_plan_window="7d",agent_account="primary"}'
                            ),
                            "value": -1,
                        }
                    ],
                }
                for node in rule["data"][2:4]
            ],
        }
    )
    rule = GROUP["rules"][-1]
    tests.append(
        {
            "name": "stale annotations bind reset to the highest-use bucket",
            "interval": "1m",
            "input_series": [
                series(UTIL, "0.42 stale", agent_plan_bucket="weekly"),
                series(RESET, "86400 stale", agent_plan_bucket="weekly"),
                series(UTIL, "0.90 stale", agent_plan_bucket="sonnet"),
                series(RESET, "43200 stale", agent_plan_bucket="sonnet"),
            ],
            "promql_expr_test": [
                {
                    "expr": node["model"]["expr"],
                    "eval_time": "2h",
                    "exp_samples": [
                        {
                            "labels": (
                                '{agent_plan_vendor="anthropic",agent_account="primary"}'
                            ),
                            "value": value,
                        }
                    ],
                }
                for node, value in zip(
                    rule["data"][1:4], (0.9, 43200, 7200), strict=True
                )
            ],
        }
    )
    tests.append(
        {
            "name": "live table preserves separate accounts",
            "interval": "1m",
            "input_series": [
                series(UTIL, "0.95", agent_account="primary"),
                series(UTIL, "0.25", agent_account="secondary"),
                series(UTIL, "0.20", host_name="fixture-b"),
                series(AGE, "0", agent_account="primary"),
                series(AGE, "0", agent_account="secondary"),
                series(AGE, "0", host_name="fixture-b"),
            ],
            "promql_expr_test": [
                {
                    "expr": PANELS[110]["targets"][1]["expr"],
                    "eval_time": "0m",
                    "exp_samples": [
                        {
                            "labels": (
                                '{agent_plan_vendor="anthropic",agent_plan_window="7d",'
                                'agent_account="primary",capacity_key="anthropic|7d|primary"}'
                            ),
                            "value": 0.95,
                        },
                        {
                            "labels": (
                                '{agent_plan_vendor="anthropic",agent_plan_window="7d",'
                                'agent_account="secondary",'
                                'capacity_key="anthropic|7d|secondary"}'
                            ),
                            "value": 0.25,
                        },
                    ],
                }
            ],
        }
    )
    stale_labels = {
        "agent_plan_vendor": "openai",
        "agent_plan_window": "7d",
        "agent_account": "codex-primary",
    }
    tests.append(
        {
            "name": "live table shows the freshest reading per account and window",
            "interval": "1m",
            "input_series": [
                series(
                    UTIL,
                    "0.11",
                    **stale_labels,
                    agent_capacity_source="codex_rollout",
                    agent_capacity_freshness="carried",
                ),
                series(
                    AGE,
                    "3000",
                    **stale_labels,
                    agent_capacity_source="codex_rollout",
                    agent_capacity_freshness="carried",
                ),
                series(
                    UTIL,
                    "0.52",
                    **stale_labels,
                    host_name="fixture-b",
                    agent_capacity_source="codex_probe",
                ),
                series(
                    AGE,
                    "20",
                    **stale_labels,
                    host_name="fixture-b",
                    agent_capacity_source="codex_probe",
                ),
            ],
            "promql_expr_test": [
                {
                    "expr": PANELS[110]["targets"][1]["expr"],
                    "eval_time": "0m",
                    "exp_samples": [
                        {
                            "labels": (
                                '{agent_plan_vendor="openai",agent_plan_window="7d",'
                                'agent_account="codex-primary",'
                                'capacity_key="openai|7d|codex-primary"}'
                            ),
                            "value": 0.52,
                        }
                    ],
                }
            ],
        }
    )
    tests.extend(winner_tests(stale_labels))
    burn_labels = {"token_type": "total"}
    for identifier, metric in (
        (130, "claude_code_token_usage_tokens_total"),
        (131, "claude_code_cost_usage_USD_total"),
        (132, "codex_turn_token_usage_sum"),
    ):
        tests.append(
            {
                "name": f"burn {identifier} preserves accounts and takes host maximum",
                "interval": "1m",
                "input_series": [
                    series(metric, "0+60x5", **burn_labels),
                    series(metric, "0+120x5", **burn_labels, model="other"),
                    series(metric, "0+300x5", **burn_labels, host_name="fixture-b"),
                    series(metric, "0+120x5", **burn_labels, agent_account="secondary"),
                ],
                "promql_expr_test": [
                    {
                        "expr": PANELS[identifier]["targets"][0]["expr"],
                        "eval_time": "5m",
                        "exp_samples": (
                            [
                                {
                                    "labels": "{}",
                                    "value": 36000 if identifier == 131 else 10,
                                }
                            ]
                            if identifier in {130, 131}
                            else [
                                {"labels": '{agent_account="primary"}', "value": 5},
                                {"labels": '{agent_account="secondary"}', "value": 2},
                            ]
                        ),
                    }
                ],
            }
        )
    check_promtool(tmp_path, {"tests": tests})


def winner_tests(stale_labels: dict[str, str]) -> list[Document]:
    """Fresh readings win before usage is reduced across reporters."""
    tests: list[Document] = []
    winner_labels = (
        '{agent_plan_vendor="openai",agent_plan_window="7d",'
        'agent_account="codex-primary",capacity_key="openai|7d|codex-primary"}'
    )

    def winner_case(
        name: str,
        inputs: list[Document],
        target: int,
        at: str,
        value: float,
    ) -> Document:
        expr = PANELS[110]["targets"][target]["expr"]
        if target == 2:
            expr = "(" + expr + ") != bool (" + expr + ")"  # NaN marks an unknown reset
        return {
            "name": name,
            "interval": "5m" if target == 3 else "1m",
            "input_series": inputs,
            "promql_expr_test": [
                {
                    "expr": expr,
                    "eval_time": at,
                    "exp_samples": [{"labels": winner_labels, "value": value}],
                }
            ],
        }

    tests.append(
        winner_case(
            "a fresh reading beats a carried one from the same host and source",
            [
                series(
                    UTIL,
                    "0.91",
                    **stale_labels,
                    agent_capacity_source="codex_probe",
                    agent_capacity_freshness="carried",
                ),
                series(
                    AGE,
                    "3000",
                    **stale_labels,
                    agent_capacity_source="codex_probe",
                    agent_capacity_freshness="carried",
                ),
                series(
                    UTIL, "0.2", **stale_labels, agent_capacity_source="codex_probe"
                ),
                series(AGE, "20", **stale_labels, agent_capacity_source="codex_probe"),
            ],
            1,
            "0m",
            0.2,
        )
    )
    tests.append(
        winner_case(
            "fresh reporters reduce by utilization across observation times",
            [
                series(
                    UTIL,
                    "0.11 _",
                    **stale_labels,
                    agent_capacity_source="codex_rollout",
                ),
                series(
                    AGE, "20 _", **stale_labels, agent_capacity_source="codex_rollout"
                ),
                series(
                    UTIL,
                    "_ 0.52",
                    **stale_labels,
                    host_name="fixture-b",
                    agent_capacity_source="codex_probe",
                ),
                series(
                    AGE,
                    "_ 45",
                    **stale_labels,
                    host_name="fixture-b",
                    agent_capacity_source="codex_probe",
                ),
            ],
            1,
            "1m",
            0.52,
        )
    )
    tests.append(
        winner_case(
            "a host that stopped reporting does not win on its last age",
            [
                series(
                    UTIL, "0.9 _x9", **stale_labels, agent_capacity_source="codex_probe"
                ),
                series(
                    AGE, "10 _x9", **stale_labels, agent_capacity_source="codex_probe"
                ),
                series(
                    UTIL,
                    "0.3+0x9",
                    **stale_labels,
                    host_name="fixture-b",
                    agent_capacity_source="codex_rollout",
                ),
                series(
                    AGE,
                    "500+0x9",
                    **stale_labels,
                    host_name="fixture-b",
                    agent_capacity_source="codex_rollout",
                ),
            ],
            1,
            "9m",
            0.3,
        )
    )
    tests.append(
        winner_case(
            "the reset countdown comes from the winning source only",
            [
                series(
                    UTIL,
                    "0.11",
                    **stale_labels,
                    agent_capacity_source="codex_rollout",
                    agent_capacity_freshness="carried",
                ),
                series(
                    AGE,
                    "3000",
                    **stale_labels,
                    agent_capacity_source="codex_rollout",
                    agent_capacity_freshness="carried",
                ),
                series(
                    RESET,
                    "3600",
                    **stale_labels,
                    agent_capacity_source="codex_rollout",
                    agent_capacity_freshness="carried",
                ),
                series(
                    UTIL,
                    "0.52",
                    **stale_labels,
                    host_name="fixture-b",
                    agent_capacity_source="codex_probe",
                ),
                series(
                    AGE,
                    "20",
                    **stale_labels,
                    host_name="fixture-b",
                    agent_capacity_source="codex_probe",
                ),
            ],
            2,
            "0m",
            1,
        )
    )
    tests.append(
        winner_case(
            "the projection slope comes from the winning source only",
            [
                series(
                    UTIL,
                    "0.1+0.001x290",
                    **stale_labels,
                    agent_capacity_source="codex_rollout",
                    agent_capacity_freshness="carried",
                ),
                series(
                    AGE,
                    "3000+0x290",
                    **stale_labels,
                    agent_capacity_source="codex_rollout",
                    agent_capacity_freshness="carried",
                ),
                series(
                    RESET,
                    "90000+0x290",
                    **stale_labels,
                    agent_capacity_source="codex_rollout",
                    agent_capacity_freshness="carried",
                ),
                series(
                    UTIL,
                    "0.2+0x290",
                    **stale_labels,
                    host_name="fixture-b",
                    agent_capacity_source="codex_probe",
                ),
                series(
                    AGE,
                    "20+0x290",
                    **stale_labels,
                    host_name="fixture-b",
                    agent_capacity_source="codex_probe",
                ),
                series(
                    RESET,
                    "90000+0x290",
                    **stale_labels,
                    host_name="fixture-b",
                    agent_capacity_source="codex_probe",
                ),
            ],
            3,
            "24h",
            0.2,
        )
    )
    return tests


def test_capacity_projection_uses_freshest_host(tmp_path: Path) -> None:
    expr = PANELS[120]["targets"][0]["expr"]
    suffix = (
        ', "capacity_key", "|", "agent_plan_vendor", '
        '"agent_plan_window", "agent_account")'
    )
    assert PANELS[110]["targets"][3]["expr"] == "label_join(" + expr + suffix

    def host(
        use: str, age: str, reset: str = "24400x48", **labels: str
    ) -> list[Document]:
        return [
            series(UTIL, use, **labels),
            series(RESET, reset, **labels),
            series(AGE, age, **labels),
        ]

    def case(
        name: str, inputs: list[Document], projections: dict[str, float]
    ) -> Document:
        return {
            "name": name,
            "interval": "5m",
            "input_series": inputs,
            "promql_expr_test": [
                {
                    "expr": f"round({expr}, 0.001)",
                    "eval_time": "4h",
                    "exp_samples": [
                        {
                            "labels": (
                                '{agent_plan_vendor="anthropic",agent_account="primary",'
                                f'agent_plan_window="{window}"}}'
                            ),
                            "value": value,
                        }
                        for window, value in projections.items()
                    ],
                }
            ],
        }

    # Flat use at 0 projects 0. A stale host at 0.9 is not spliced into the
    # fresher host, which rises 0.001 per step: 0.248 + 10000 s of slope.
    flat = case("flat zero", host("0x48", "10x48"), {"7d": 0})
    spliced = case(
        "stale host",
        [
            *host("0.9x48", "5000x48"),
            *host("0.2+0.001x48", "10x48", host_name="fixture-b"),
        ],
        {"7d": 0.281},
    )
    per_window = case(
        "freshest host per window",
        [
            *host("0.6x48", "1x48"),
            *host("0.9x48", "5000x48", agent_plan_window="5h"),
            *host(
                "0.2+0.001x48", "10x48", host_name="fixture-b", agent_plan_window="5h"
            ),
        ],
        {"5h": 0.281, "7d": 0.6},
    )
    # A keeps its full history and its reset time when B starts reporting at 2h.
    carried = case(
        "carried history survives another host's fresh samples",
        [
            *host(
                "0.2+0.001x48",
                "10x48",
                agent_plan_bucket="quota",
                agent_capacity_freshness="carried",
            ),
            *host(
                "_x23 0.9x24",
                "_x23 20x24",
                "_x23 18000x24",
                host_name="fixture-b",
                agent_plan_bucket="quota",
            ),
        ],
        {"7d": 0.281},
    )
    check_promtool(tmp_path, {"tests": [flat, spliced, per_window, carried]})


def capacity_reset_path(rule: Document, freshness: str, *, reset: bool) -> Document:
    stale: bool = rule["uid"] == "o11y-capacity-stale"
    labels = {k: v for k, v in KEYS.items() if not stale or k != "agent_plan_window"}
    rendered = "{" + ",".join(f'{k}="{v}"' for k, v in labels.items()) + "}"
    edge = "7d" if stale else "15m"
    before = "6d23h59m59s" if stale else "14m59s"
    inputs = [series(UTIL, "0.9 stale", agent_capacity_freshness=freshness)]
    if reset:
        inputs.append(series(RESET, "3600 stale", agent_capacity_freshness=freshness))
    return {
        "name": f"{rule['uid']} {freshness} reset={reset} expires at {edge}",
        "interval": "1m",
        "input_series": inputs,
        "promql_expr_test": [
            {
                "expr": rule["data"][2]["model"]["expr"],
                "eval_time": time,
                "exp_samples": (
                    [{"labels": rendered, "value": 3600 if reset else -1}]
                    if time != edge
                    else []
                ),
            }
            for time in ("0m", before, edge)
        ],
    }


def test_capacity_reset_paths(tmp_path: Path) -> None:
    check_promtool(
        tmp_path,
        {
            "tests": [
                capacity_reset_path(rule, freshness, reset=reset)
                for rule in GROUP["rules"]
                for freshness in ("fresh", "carried")
                for reset in (True, False)
            ]
        },
    )


def test_capacity_leading_null_history(tmp_path: Path) -> None:
    check_promtool(
        tmp_path,
        {
            "tests": [
                {
                    "name": "history starts empty then returns numeric utilization",
                    "interval": "1m",
                    "input_series": [series(UTIL, "_ 0.25 0.30")],
                    "promql_expr_test": [
                        {
                            "expr": PANELS[140]["targets"][0]["expr"],
                            "eval_time": time,
                            "exp_samples": (
                                [
                                    {
                                        "labels": '{agent_plan_vendor="anthropic",'
                                        'agent_account="primary",agent_plan_window="7d"}',
                                        "value": value,
                                    }
                                ]
                                if value is not None
                                else []
                            ),
                        }
                        for time, value in (("0m", None), ("1m", 0.25), ("2m", 0.30))
                    ],
                }
            ]
        },
    )


@pytest.mark.parametrize(
    ("name", "source", "bucket", "weekly_use", "expected"),
    [
        ("without-bucket", "claude_statusline", "", "0.2", 3600),
        ("agy-bucketed", "agy_statusline", "quota", "0.2", 3600),
        ("tied-windows", "claude_statusline", "", "0.9", 604800),
    ],
)
def test_capacity_stale_reset_window(
    tmp_path: Path, name: str, source: str, bucket: str, weekly_use: str, expected: int
) -> None:
    rule = GROUP["rules"][-1]
    inputs = []
    for window, usage, reset in (("5h", "0.9", "3600"), ("7d", weekly_use, "604800")):
        labels = {"agent_plan_window": window, "agent_capacity_source": source}
        if bucket:
            labels["agent_plan_bucket"] = bucket
        inputs.extend(
            [
                series(UTIL, usage + " stale", **labels),
                series(RESET, reset + " stale", **labels),
            ]
        )
    check_promtool(
        tmp_path,
        {
            "tests": [
                {
                    "name": f"stale reset selects binding window {name}",
                    "interval": "1m",
                    "input_series": inputs,
                    "promql_expr_test": [
                        {
                            "expr": rule["data"][2]["model"]["expr"],
                            "eval_time": time,
                            "exp_samples": [
                                {
                                    "labels": (
                                        '{agent_plan_vendor="anthropic",'
                                        'agent_account="primary"}'
                                    ),
                                    "value": expected,
                                }
                            ],
                        }
                        for time in ("0m", "2h", "5h59m")
                    ],
                }
            ]
        },
    )
