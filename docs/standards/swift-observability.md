---
type: Standard
id: swift-observability
practice: software-development
title: Swift observability standard
description: Set how Swift apps log and propagate traces.
status: active
owner: tools
updated: "2026-12-11"
---

# Swift observability standard

## Purpose

Set how Swift apps log and propagate traces. Stable rule IDs (`swift-observability-NNN`) let reviews and checks cite the same obligation as wording evolves.

## Scope

This standard applies to any first-party Swift app that calls a backend. The [observability standard](observability.md) sets the general rules.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `swift-observability-001` | `must` | Log through `os.Logger`, never `print`. | The system log keeps levels and privacy markers. | Pull request review until the gate merges |
| `swift-observability-011` | `must` | Send a W3C `traceparent` header on each backend request. | The backend joins the app's request to its own trace. | Pull request review |
| `swift-observability-012` | `must` | Log the trace ID when a backend request fails. | A support report can name the trace. | Pull request review |
| `swift-observability-013` | `must` | Export no spans from the device and add no OpenTelemetry Swift SDK. | The app stays small until a decision changes this. | Pull request review |

### Retired IDs (never reused)

None.

## How it's checked

Reviewers check each change against the rules and cite the rule ID in each finding. A rule that names a planned gate uses pull request review until that gate merges.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Swift standard](swift.md)
- [Observability standard](observability.md)
