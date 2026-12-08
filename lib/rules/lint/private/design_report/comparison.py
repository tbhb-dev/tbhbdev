# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

from html import escape
from pathlib import PurePosixPath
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


def package_table(
    modules: dict[str, ModuleMetrics], layers: list[tuple[str, str]]
) -> str:
    rows = [
        (
            "| Package | Layer | Instability | Abstractness "
            "| Distance from the main sequence |"
        ),
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for name, metrics in sorted(modules.items()):
        package = PurePosixPath(*name.split("."))
        matches = [
            label(layer) for pattern, layer in layers if package.full_match(pattern)
        ]
        layer_names = ", ".join(dict.fromkeys(matches)) or "—"
        values = [
            f"{metrics[key]:g}" if key in metrics else "—"
            for key in ("instability", "abstractness", "distance")
        ]
        rows.append("| " + " | ".join([label(name), layer_names, *values]) + " |")
    return "\n".join(rows)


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


def layers_table(head: Report) -> str:
    rows = [
        "| Package | Layer | Instability | Abstractness | Distance |",
        "| --- | --- | ---: | ---: | ---: |",
    ]
    for name, layer in sorted(head.get("layers", {}).items()):
        metrics = head["modules"][name]
        keys = ("instability", "abstractness", "distance")
        figures = " | ".join(f"{metrics[key]:.2f}" for key in keys)
        rows.append(f"| {label(name)} | {label(layer)} | {figures} |")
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
        if (limits := module_limits(after[name]))
    ]
    if offenders:
        result.extend(("", "## New modules over limits", "", *offenders))
    if head.get("layers"):
        result.extend(("", "## Go packages by layer", "", layers_table(head)))
    return "\n".join(result) + "\n"
