"""Evaluate capacity alert rules against synthetic histories with promtool."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
lazy from collections.abc import Callable

from tbhbops.testing.o11y_capacity import (
    GROUP,
    RESET,
    UTIL,
    assertion,
    check_promtool,
    series,
    translate,
)
lazy from tbhbops.o11y.validate import Document


def test_capacity_empty_query_recovers_firing_alerts(tmp_path: Path) -> None:
    rules = {r["uid"]: translate(r) for r in GROUP["rules"]}
    exhaustion = rules["o11y-capacity-exhaustion"]
    stale = rules["o11y-capacity-stale"]
    check_promtool(
        tmp_path,
        {
            "tests": [
                {
                    "name": "firing exhaustion clears when query returns nothing",
                    "interval": "5m",
                    "input_series": [
                        series(UTIL, "0+0.003x150 stale"),
                        series(RESET, "604800x150 stale"),
                    ],
                    "alert_rule_test": [
                        assertion(exhaustion, t, firing=t == "12h30m")
                        for t in ("12h30m", "12h45m", "13h")
                    ],
                },
            ],
        },
        rules=list(rules.values()),
    )
    check_promtool(
        tmp_path,
        {
            "evaluation_interval": "1h",
            "tests": [
                {
                    "name": "firing stale clears when query returns nothing",
                    "interval": "1h",
                    "input_series": [series(UTIL, "0.9 stale")],
                    "alert_rule_test": [
                        assertion(stale, t, firing=t in ("2h", "167h"))
                        for t in ("2h", "167h", "168h", "169h")
                    ],
                },
            ],
        },
        rules=list(rules.values()),
    )


def test_capacity_rules(tmp_path: Path) -> None:
    """Promtool's alert: is the uid; Grafana's alertname is the title."""
    assert [GROUP[k] for k in ("orgId", "folder", "interval")] == [1, "o11y", "1m"]
    for rule in GROUP["rules"]:
        lookback = {
            "o11y-capacity-exhaustion": 21600,
            "o11y-capacity-stale": 604800,
        }.get(rule["uid"], 900)
        assert rule["data"][0]["relativeTimeRange"] == {"from": lookback, "to": 0}
        assert rule["noDataState"] == "OK"
    rules = [translate(r) for r in GROUP["rules"]]
    assert sorted(r["alert"] for r in rules) == [
        "o11y-capacity-" + k for k in ("exhaustion", "shed", "stale", "stop", "warn")
    ]
    named = {r["alert"].removeprefix("o11y-capacity-"): r for r in rules}
    tests_by_interval: dict[str, list[Document]] = {}

    def case(
        name: str,
        inputs: list[Document],
        checks: list[Document],
        sample_interval: str = "1m",
        *,
        evaluation_interval: str = "1m",
    ) -> None:
        tests_by_interval.setdefault(evaluation_interval, []).append(
            {
                "name": name,
                "interval": sample_interval,
                "input_series": inputs,
                "alert_rule_test": checks,
            }
        )

    capacity_rule_cases(rules, named, case)
    case(
        "no capacity series at all, nothing fires",
        [],
        [
            assertion(rule, time, firing=False)
            for time in ("0m", "2m", "10m", "30m", "35m", "40m", "2h")
            for rule in rules
        ],
    )
    case(
        "no capacity series for seven days, nothing fires",
        [],
        [assertion(rule, "7d", firing=False) for rule in rules],
        "1h",
        evaluation_interval="1h",
    )
    case(
        "stopped collector keeps alerting past the six hours that the exporter carries it",
        [series(UTIL, "0.42 stale")],
        [
            assertion(named["stale"], t, firing=False)
            for t in ("0m", "29m", "30m", "34m")
        ]
        + [
            assertion(named["stale"], f"{minute}m", firing=True)
            for minute in range(35, 121)
        ]
        + [
            assertion(named["stale"], "5h59m", firing=True),
            assertion(named["stale"], "6h", firing=True),
            assertion(named["stale"], "6h1m", firing=True),
        ],
    )
    case(
        "stopped collector keeps alerting for seven days, then the history ends",
        [series(UTIL, "0.42 stale")],
        [
            assertion(named["stale"], t, firing=t in ("2h", "12h", "167h"))
            for t in ("2h", "12h", "167h", "168h")
        ],
        "1h",
        evaluation_interval="1h",
    )
    case(
        "accounts for the same vendor keep stop and stale identities separate",
        [
            series(
                UTIL,
                "0.95x45",
                agent_account="primary",
                agent_capacity_freshness="carried",
            ),
            series(UTIL, "0.25x45", agent_account="secondary"),
            series(
                UTIL,
                "0.20x45",
                host_name="fixture-b",
                agent_account="primary",
                agent_capacity_freshness="carried",
            ),
        ],
        [
            assertion(named["stop"], "2m", firing=[{"agent_account": "primary"}]),
            assertion(named["stale"], "40m", firing=[{"agent_account": "primary"}]),
        ],
    )
    assert sum(len(tests) for tests in tests_by_interval.values()) == 40
    batches = [
        (interval, tests[i::4])
        for interval, tests in tests_by_interval.items()
        for i in range(min(4, len(tests)))
    ]

    def run_batch(index_and_batch: tuple[int, tuple[str, list[Document]]]) -> None:
        index, (interval, batch) = index_and_batch
        directory = tmp_path / f"batch_{index}"
        directory.mkdir()
        check_promtool(
            directory, {"evaluation_interval": interval, "tests": batch}, rules=rules
        )

    with ThreadPoolExecutor(max_workers=4) as executor:
        list(executor.map(run_batch, enumerate(batches)))


def tier_edge_cases(tiers: list[Document], case: Callable[..., None]) -> None:
    for rule, edge, severity in zip(
        tiers, (0.70, 0.85, 0.90), ("info", "warning", "critical"), strict=True
    ):
        duration = "2m" if severity == "critical" else "10m"
        pending = "1m" if severity == "critical" else "9m"
        assert rule["for"] == duration
        assert rule["labels"] == {
            "service": "agent-capacity",
            "severity": severity,
            "env": "prd",
        }
        assert rule["expr"].endswith(">= " + str(edge))
        for value in (edge - 0.001, edge, edge + 0.001, 1.0):
            case(
                f"{rule['alert']} edge {value}",
                [series(UTIL, f"{value}+0x15")],
                [
                    assertion(rule, pending, firing=False),
                    assertion(rule, duration, firing=value >= edge),
                    assertion(rule, "11m", firing=value >= edge),
                ],
            )


def exhaustion_slope_cases(exhaustion: Document, case: Callable[..., None]) -> None:
    for direction, values in (
        (-1, "0.9-0.003x288"),
        (0, "0.25+0x288"),
        (1, "0+0.003x288"),
    ):
        case(
            f"slope {direction}",
            [series(UTIL, values), series(RESET, "604800+0x288")],
            [assertion(exhaustion, "24h", firing=direction == 1)],
            "5m",
            evaluation_interval="5m",
        )
    for delta in (-3600, -1, 3600):
        case(
            f"12h margin {delta}",
            [
                series(UTIL, "0+0.001x288"),
                series(RESET, f"{343200 + delta}+0x288"),
            ],
            [assertion(exhaustion, "24h", firing=delta > 0)],
            "5m",
            evaluation_interval="5m",
        )


def capacity_rule_cases(
    rules: list[Document], named: Document, case: Callable[..., None]
) -> None:
    tiers = [named[k] for k in ("warn", "shed", "stop")]
    tier_edge_cases(tiers, case)
    stale, exhaustion = named["stale"], named["exhaustion"]
    assert (stale["for"], stale["labels"]) == (
        "5m",
        {
            "service": "agent-capacity",
            "severity": "warning",
            "env": "prd",
            "agent_plan_window": "other",
        },
    )
    assert (exhaustion["for"], exhaustion["labels"]) == (
        "30m",
        {"service": "agent-capacity", "severity": "high", "env": "prd"},
    )
    case(
        "no capacity series",
        [],
        [assertion(r, "24h", firing=False) for r in rules],
        "5m",
        evaluation_interval="5m",
    )
    case(
        "fresh usage suppresses carried usage across hosts",
        [
            series(UTIL, "0.7+0x15"),
            series(
                UTIL,
                "0.9+0x15",
                host_name="fixture-b",
                agent_capacity_source="codex_rollout",
                agent_capacity_freshness="carried",
            ),
        ],
        [
            assertion(r, t, firing=t == "10m" and r is tiers[0])
            for r in tiers
            for t in ("9m", "10m")
        ],
    )
    case(
        "source changes during pending period",
        [
            series(UTIL, "0.9+0x4 stale"),
            series(
                UTIL,
                "_ _ _ _ _ 0.9+0x10",
                agent_capacity_source="agy_statusline",
                agent_capacity_freshness="carried",
            ),
        ],
        [
            assertion(r, t, firing=t == "10m" or r is tiers[2])
            for r in tiers
            for t in ("9m", "10m")
        ],
    )
    case(
        "last fresh zero becomes stale while carried samples continue",
        [
            series(UTIL, "0 stale"),
            series(UTIL, "0x45", agent_capacity_freshness="carried"),
        ],
        [
            assertion(stale, t, firing=t in ("35m", "36m"))
            for t in ("29m", "30m", "34m", "35m", "36m")
        ],
    )
    exhaustion_slope_cases(exhaustion, case)
    source_pin_cases(tiers, stale, case)
    case(
        "missing reset",
        [series(UTIL, "0+0.003472222222222222x80")],
        [assertion(exhaustion, "6h", firing=False)],
        "5m",
        evaluation_interval="5m",
    )
    case(
        "model weekly window excluded",
        [
            series(UTIL, "0+0.003472222222222222x80", agent_plan_window="7d_opus"),
            series(RESET, "133200+0x80", agent_plan_window="7d_opus"),
        ],
        [assertion(exhaustion, "6h", firing=False)],
        "5m",
        evaluation_interval="5m",
    )
    # Keep one-minute evaluation for the exact pending-to-firing transition.
    case(
        "exhaustion pending boundary",
        [series(UTIL, "0+0.003x288"), series(RESET, "604800+0x288")],
        [
            assertion(exhaustion, t, firing=t != "12h24m")
            for t in ("12h24m", "12h25m", "12h26m")
        ],
        "5m",
    )
    capacity_mixed_cases(named, tiers, case)
    case(
        "fresh sample on another window suppresses vendor stale",
        [
            series(UTIL, "0.91x45", agent_capacity_freshness="carried"),
            series(UTIL, "0.20x45", agent_plan_window="5h"),
        ],
        [assertion(stale, "40m", firing=False)],
    )
    case(
        "fresh sample from another host suppresses vendor stale",
        [
            series(UTIL, "0.91x45", agent_capacity_freshness="carried"),
            series(UTIL, "0.20x45", host_name="fixture-b"),
        ],
        [assertion(stale, "40m", firing=False)],
    )
    case(
        "unsupported freshness cannot fire any threshold or stale rule",
        [series(UTIL, "1x45", agent_capacity_freshness="unknown")],
        [assertion(r, "40m", firing=False) for r in [*tiers, stale]],
    )
    case(
        "fresh reading recovers a stale vendor",
        [
            series(UTIL, "0.42 stale _x34 0.42x10"),
            series(UTIL, "0.42x50", agent_capacity_freshness="carried"),
        ],
        [assertion(stale, t, firing=t == "35m") for t in ("34m", "35m", "36m", "40m")],
    )


def source_pin_cases(
    tiers: list[Document], stale: Document, case: Callable[..., None]
) -> None:
    case(
        "series from another exporter are excluded",
        [
            series(UTIL, "0.95x45", agent_capacity_source="statusline"),
            series(UTIL, "0.95x45", agent_capacity_source="manual"),
            series(UTIL, "0.20x45"),
        ],
        [
            assertion(r, t, firing=False)
            for r in [*tiers, stale]
            for t in ("10m", "40m")
        ],
    )
    case(
        "third-party buckets are ordinary windows",
        [
            series(UTIL, "0.72x20", agent_plan_window="3p_5h"),
            series(UTIL, "0.86x20", agent_plan_window="3p_7d"),
        ],
        [
            assertion(
                tiers[0],
                "10m",
                firing=[{"agent_plan_window": "3p_5h"}, {"agent_plan_window": "3p_7d"}],
            ),
            assertion(tiers[1], "10m", firing=[{"agent_plan_window": "3p_7d"}]),
        ],
    )


def capacity_mixed_cases(
    named: Document, tiers: list[Document], case: Callable[..., None]
) -> None:
    stale, exhaustion = named["stale"], named["exhaustion"]
    identities = [
        {"agent_plan_vendor": v, "agent_plan_window": w}
        for v, w in (("anthropic", "5h"), ("openai", "5h"), ("anthropic", "7d_opus"))
    ]
    case(
        "threshold tiers isolate coexisting windows and multi-host max",
        [
            series(UTIL, "0.50x20", agent_plan_vendor="google", agent_plan_window="5h"),
            series(UTIL, "0.72x20", **identities[0]),
            series(UTIL, "0.86x20", **identities[1]),
            series(UTIL, "0.92x20", **identities[2]),
            series(UTIL, "0.88x20", host_name="fixture-b", **identities[2]),
        ],
        [assertion(r, "1m", firing=False) for r in tiers]
        + [assertion(tiers[2], "2m", firing=[identities[2]])]
        + [assertion(r, "10m", firing=identities[i:]) for i, r in enumerate(tiers)],
    )
    inputs = []
    for vendor, window, account, usage, reset in (
        ("anthropic", "7d", "primary", "0.10+0.002x288", "604800x288"),
        ("openai", "7d", "primary", "0.50x288", "604800x288"),
        ("google", "7d", "primary", "0.90-0.002x288", "604800x288"),
        ("anthropic", "7d", "secondary", "0.20+0.0002x288", "100000x288"),
        ("anthropic", "5h", "primary", "0.10+0.002x288", "604800x288"),
    ):
        inputs.extend(
            [
                series(
                    UTIL,
                    usage,
                    agent_plan_vendor=vendor,
                    agent_plan_window=window,
                    agent_account=account,
                ),
                series(
                    RESET,
                    reset,
                    agent_plan_vendor=vendor,
                    agent_plan_window=window,
                    agent_account=account,
                ),
            ]
        )
    case(
        "five-hour window and non-exhausting seven-day slopes "
        "excluded alongside firing weekly window",
        inputs,
        [
            assertion(exhaustion, "10h", firing=False),
            assertion(exhaustion, "24h", firing=True),
        ],
        "5m",
        evaluation_interval="5m",
    )
    case(
        "stale vendors with carried emissions and a stopped collector",
        [
            series(UTIL, "0.42 stale"),
            series(UTIL, "0.42x50", agent_capacity_freshness="carried"),
            series(UTIL, "0.42 stale", agent_plan_vendor="openai"),
            series(UTIL, "0.42x50", agent_plan_vendor="google"),
        ],
        [
            assertion(
                stale,
                t,
                firing=[{}, {"agent_plan_vendor": "openai"}] if t == "35m" else [],
            )
            for t in ("29m", "34m", "35m")
        ],
    )

    case(
        "two hosts remain below every tier despite their sum",
        [series(UTIL, "0.50x20"), series(UTIL, "0.50x20", host_name="fixture-b")],
        [assertion(r, t, firing=False) for r in tiers for t in ("10m", "20m")],
    )
