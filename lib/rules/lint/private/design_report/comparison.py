# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

from html import escape
from typing import TYPE_CHECKING

from graph import LINE_LIMIT

if TYPE_CHECKING:
    from graph import ModuleMetrics
    from metrics import Report


def totals_table(base: dict[str, int], head: dict[str, int]) -> str:
    rows = ["| Metric | Base | Head | Difference |", "| --- | ---: | ---: | ---: |"]
    for metric in sorted(base.keys() | head.keys()):
        old, new = base.get(metric, 0), head.get(metric, 0)
        rows.append(f"| {metric.replace('_', ' ')} | {old} | {new} | {new - old:+d} |")
    return "\n".join(rows)


def label(name: str) -> str:
    safe = escape(name).replace("`", "&#96;").replace("|", "&#124;").replace("\n", " ")
    return f"<code>{safe}</code>"


def module_limits(metrics: ModuleMetrics) -> list[str]:
    limits = []
    if metrics["lines"] > LINE_LIMIT:
        limits.append(f"{metrics['lines']} lines (limit {LINE_LIMIT})")
    if statements := metrics.get("initializer_statements"):
        limits.append(f"{statements} initializer statements")
    return limits


def changed_row(name: str, old: ModuleMetrics, new: ModuleMetrics) -> str:
    status = " (new)" if not old else " (removed)" if not new else ""
    changes = [
        f"{key.replace('_', ' ')} {old.get(key, 0):g} → {new.get(key, 0):g}"
        for key in sorted(old.keys() | new)
        if old.get(key, 0) != new.get(key, 0)
    ]
    detail = f" — {', '.join(changes)}" if changes else ""
    return f"- {label(name)}{status}{detail}"


def layers_table(report: Report) -> str:
    rows = [
        (
            "| Package | Layer | Instability | Abstractness "
            "| Distance from the main sequence |"
        ),
        "| --- | --- | ---: | ---: | ---: |",
    ]
    layers = report.get("layers", {})
    for name, metrics in sorted(report["modules"].items()):
        layer = label(layers[name]) if name in layers else "—"
        values = [
            f"{metrics[key]:.2f}" if key in metrics else "—"
            for key in ("instability", "abstractness", "distance")
        ]
        rows.append("| " + " | ".join([label(name), layer, *values]) + " |")
    return "\n".join(rows)


def difference(base: Report, head: Report, title: str = "CLI design report") -> str:
    result = [f"# {title}", "", totals_table(base["totals"], head["totals"])]
    if chain := head.get("chain"):
        heading = f"## Longest command import path (depth {len(chain) - 1})"
        path = " → ".join(label(name) for name in chain)
        result.extend(("", heading, "", path))
    before, after = base["modules"], head["modules"]
    rows = [
        changed_row(name, before.get(name, {}), after.get(name, {}))
        for name in sorted(before.keys() | after)
        if before.get(name) != after.get(name)
    ]
    if rows:
        result.extend(("", "## Changed modules", "", *rows))
    offenders = [
        f"- {label(name)} — {', '.join(limits)}"
        for name in sorted(after.keys() - before)
        if "test_files" in after[name] and (limits := module_limits(after[name]))
    ]
    if offenders:
        result.extend(("", "## New modules over limits", "", *offenders))
    if title == "Go design report" or "layers" in base or "layers" in head:
        result.extend(("", "## Go packages by layer", "", "### Base", ""))
        result.extend((layers_table(base), "", "### Head", "", layers_table(head)))
    return "\n".join(result) + "\n"
